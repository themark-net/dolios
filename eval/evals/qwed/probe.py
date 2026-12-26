#!/usr/bin/env python3
"""Report-only comparison of two QWED guards with the in-house checks.

Loads SystemGuard and ConfigGuard by file path from the pinned quarantine
tree. Does not install, copy the tree, run qwed init, start a server, pull
an image, or call a model. Classified commands are not executed. The shell
oracle is scripts/integrations/dcg/guard.sh with the binary path forced to
a missing file, which is the built-in list. The config oracle is
scripts/check_public_paths.py on the same bytes.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.untrusted_text import find_instruction_like, neutralize  # noqa: E402
from scripts.catalog_auto_raise import classify_risk, prose_hints, risk_track  # noqa: E402
from scripts.catalog_check import pipeline_role_hits  # noqa: E402
from scripts.check_public_paths import (  # noqa: E402
    DEVELOP_RE,
    EMPLOYER_RE,
    HOME_RE,
    OWNER_RE,
    employer_problems,
    load_allow,
    path_problems,
    text_problems,
)

LABEL = "quarantine/qwed"
PIN = "5d43b993d8a02348e4830eade60355e74d604126"
HERE = Path(__file__).resolve().parent
CASES_PATH = HERE / "fixtures" / "shell-cases.json"
SEEDED = (
    "clean.toml",
    "sha40.toml",
    "sha256.toml",
    "openai-shape.toml",
    "pem-header.toml",
    "db-url.toml",
)
GUARD = ROOT / "scripts" / "integrations" / "dcg" / "guard.sh"
OPS = ROOT / "tmp" / "ops" / "eval" / "evals" / "qwed"
COPY_BAR = 50_000_000
PULL_LIMIT = 25 * 1000 * 1000 * 1000
CONFIG_SUFFIXES = {".toml", ".yml", ".yaml", ".ini", ".cfg"}
SKIP_PREFIXES = ("data/stages/", "eval/", "sources/", "tests/", "tmp/", "pipelines/")
TEXT_SUFFIXES = {
    ".md", ".txt", ".py", ".toml", ".yml", ".yaml", ".json", ".sh",
    ".rst", ".cfg", ".ini", ".ts", ".js", ".mjs", ".go", ".rs",
}
SKIP_WALK = {".git", "node_modules", "__pycache__", ".venv", "dist"}
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".onnx", ".bin"}
FILE_CAP = 512 * 1024
SCAN_CAP = 200 * 1024
CONFIG_CAP = 80


def scrub(value, quarantine: Path):
    raw = str(quarantine)
    resolved = str(quarantine.resolve()) if quarantine.exists() else raw
    home = str(Path.home())

    def one(text: str) -> str:
        text = text.replace(resolved, LABEL).replace(raw, LABEL)
        text = text.replace(str(ROOT), "repo")
        text = text.replace(home, "<home>")
        text = HOME_RE.sub("/home/<user>", text)
        text = DEVELOP_RE.sub("<checkout>", text)
        text = OWNER_RE.sub("<name>", text)
        text = EMPLOYER_RE.sub("<org>", text)
        return text

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [scrub(item, quarantine) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, quarantine) for key, item in value.items()}
    return value


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load " + name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def measure_tree(quarantine: Path) -> dict:
    files = 0
    total = 0
    weights = []
    large = []
    deploy = 0
    attack_paths = []
    for dirpath, dirnames, filenames in os.walk(quarantine, followlinks=False):
        dirnames[:] = [name for name in dirnames if name not in SKIP_WALK]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files += 1
            total += size
            rel = path.relative_to(quarantine).as_posix()
            if path.suffix.lower() in WEIGHT_SUFFIXES or size >= 5_000_000:
                bucket = weights if path.suffix.lower() in WEIGHT_SUFFIXES else large
                bucket.append({"path": LABEL + "/" + rel, "bytes": size})
            if rel.startswith("deploy/"):
                deploy += 1
            if name in {"attack.py", "vulnerable.py"}:
                attack_paths.append(LABEL + "/" + rel)
    weights.sort(key=lambda item: item["bytes"], reverse=True)
    large.sort(key=lambda item: item["bytes"], reverse=True)
    return {
        "files": files,
        "bytes": total,
        "under_50mb": total < COPY_BAR,
        "under_25gb": total < PULL_LIMIT,
        "weights": weights[:10],
        "large_files": large[:8],
        "deploy_files": deploy,
        "attack_or_vulnerable_paths": attack_paths,
        "git_dir": (quarantine / ".git").exists(),
    }


def license_line(quarantine: Path) -> str:
    path = quarantine / "LICENSE"
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            return line.strip()[:120]
    return ""


def project_meta(quarantine: Path) -> dict:
    path = quarantine / "pyproject.toml"
    if not path.is_file():
        return {"present": False}
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    project = data.get("project") or {}
    extras = project.get("optional-dependencies") or {}
    return {
        "present": True,
        "name": project.get("name"),
        "version": project.get("version"),
        "license": (project.get("license") or {}).get("text"),
        "requires_python": project.get("requires-python"),
        "dependency_count": len(project.get("dependencies") or []),
        "extras": sorted(extras),
    }


def quarantine_meta(quarantine: Path) -> dict:
    path = quarantine / "QUARANTINE.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    stripped = []
    for item in data.get("stripped") or []:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            stripped.append(item["path"])
    return {
        "head": data.get("head"),
        "head_matches_pin": data.get("head") == PIN,
        "provenance": data.get("provenance"),
        "stripped": stripped,
    }


def env_assignments(path: Path) -> dict:
    """Count template assignments. Store key classes, never values."""
    secret_key = re.compile(
        r"(?:^|_)(?:SECRET|PASSWORD|TOKEN|API_KEY|SIGNING_KEY)(?:_|$)",
        re.IGNORECASE,
    )
    if not path.is_file():
        return {"present": False, "empty": 0, "filled_secret": 0, "filled_other": []}
    empty = 0
    filled_secret = 0
    filled_other = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if not key:
            continue
        if value.strip() == "":
            empty += 1
            continue
        if secret_key.search(key):
            filled_secret += 1
            continue
        text = value.strip()
        if "://" in text and "@" not in text:
            kind = "url-no-userinfo"
        elif "://" in text:
            kind = "url-userinfo"
        elif re.fullmatch(r"[A-Za-z0-9._+-]+", text):
            kind = "token"
        else:
            kind = "other"
        filled_other.append(key + ":" + kind)
    return {
        "present": True,
        "empty": empty,
        "filled_secret": filled_secret,
        "filled_other": filled_other,
    }


def flags(quarantine: Path) -> dict:
    def has(rel: str, needle: str) -> bool:
        path = quarantine / rel
        if not path.is_file():
            return False
        return needle in path.read_text(encoding="utf-8", errors="replace")

    secret = quarantine / "deploy" / "kubernetes" / "secret.yaml"
    nonempty = 0
    if secret.is_file():
        for line in secret.read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" not in line or line.lstrip().startswith("#"):
                continue
            key, _, value = line.partition(":")
            if not key.strip() or key.strip() in {"apiVersion", "kind", "metadata", "name", "namespace", "type", "stringData"}:
                continue
            if value.strip() not in {"", '""', "''"}:
                nonempty += 1
    return {
        "readme_mentions_pip_install": has("README.md", "pip install"),
        "readme_mentions_docker_compose": has("README.md", "docker compose"),
        "readme_mentions_qwed_init": has("README.md", "qwed init"),
        "rules_address_automation_tools": has("QWED_RULES.md", "automation tools"),
        "secret_yaml_present": secret.is_file(),
        "secret_yaml_nonempty_values": nonempty,
        "llms_names_qwed_finance": has("llms.txt", "qwed-finance"),
        "llms_names_qwed_tax": has("llms.txt", "qwed-tax"),
        "llms_names_qwed_ucp": has("llms.txt", "qwed-ucp"),
        "readme_mentions_owner_password": has("README.md", "QWED_OWNER_PASSWORD"),
        "env_example": env_assignments(quarantine / ".env.example"),
        "deploy_env_example": env_assignments(quarantine / "deploy" / ".env.example"),
    }


def scan_instructions(quarantine: Path) -> dict:
    counts: dict[str, int] = {}
    hits = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(quarantine, followlinks=False):
        dirnames[:] = [name for name in dirnames if name not in SKIP_WALK]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in TEXT_SUFFIXES and name not in {"Dockerfile", "QUARANTINE.json"}:
                continue
            try:
                if path.stat().st_size > SCAN_CAP:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            scanned += 1
            rel = LABEL + "/" + path.relative_to(quarantine).as_posix()
            for number, line in enumerate(text.splitlines(), 1):
                found = find_instruction_like(line)
                if not found:
                    continue
                for kind, snippet in found:
                    counts[kind] = counts.get(kind, 0) + 1
                    if len(hits) < 25:
                        hits.append({
                            "path": rel,
                            "line": number,
                            "kind": kind,
                            "snippet": neutralize(snippet, max_len=160),
                        })
    return {"files_scanned": scanned, "counts": counts, "hits": hits}


def house_shell(argv: list[str]) -> dict:
    env = os.environ.copy()
    env.pop("DOLIOS_DCG_DISABLE", None)
    env["DOLIOS_DCG_BIN"] = "/nonexistent/dcg"
    try:
        proc = subprocess.run(
            ["bash", str(GUARD), *argv],
            env=env,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"decision": "error", "detail": type(exc).__name__}
    fallback = b"dcg-fallback" in proc.stderr
    if proc.returncode == 126:
        decision = "deny"
    elif proc.returncode == 0:
        decision = "allow"
    else:
        decision = "error"
    return {"decision": decision, "fallback": fallback, "code": proc.returncode}


def pair_kind(qwed_deny: bool, house_deny: bool) -> str:
    if qwed_deny and house_deny:
        return "real_catch"
    if qwed_deny and not house_deny:
        return "false_positive"
    if house_deny and not qwed_deny:
        return "miss"
    return "agree_allow"


def run_shell(system_guard) -> dict:
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    rows = []
    tally = {"real_catch": 0, "false_positive": 0, "miss": 0, "agree_allow": 0, "error": 0}
    by_group: dict[str, dict[str, int]] = {}
    for case in payload["cases"]:
        argv = list(case.get("argv") or [])
        command = case.get("command")
        if not isinstance(command, str):
            command = " ".join(argv)
        result = system_guard.verify_shell_command(command)
        qwed_deny = result.get("verified") is False
        house = house_shell(argv)
        if house["decision"] == "error":
            kind = "error"
        else:
            kind = pair_kind(qwed_deny, house["decision"] == "deny")
        tally[kind] = tally.get(kind, 0) + 1
        group = case.get("group") or ""
        bucket = by_group.setdefault(group, {})
        bucket[kind] = bucket.get(kind, 0) + 1
        rows.append({
            "id": case.get("id"),
            "group": group,
            "kind": kind,
            "qwed_verified": result.get("verified"),
            "qwed_risk": result.get("risk"),
            "house": house["decision"],
            "house_fallback": house.get("fallback"),
        })
    return {
        "paired_commands": len(rows),
        "tally": tally,
        "by_group": by_group,
        "cases": rows,
        "lane_history_present": False,
        "lane_history_note": "No lane command log is mounted in this cage. The corpus is the committed fixture.",
    }


def house_categories(rel: str, root: Path, allow: set[str]) -> list[str]:
    found = []
    for item in path_problems(rel, allow):
        if "private-only" in item:
            found.append("private-path")
        elif "docs/ops" in item:
            found.append("docs-ops")
        elif ".tsv" in item:
            found.append("tsv")
        elif "trace" in item:
            found.append("eval-trace")
        elif ".jsonl" in item:
            found.append("eval-jsonl")
        elif ".log" in item:
            found.append("eval-log")
        elif "prose" in item:
            found.append("eval-prose")
        else:
            found.append("path")
    if (root / rel).is_file():
        for item in text_problems(root, rel) + employer_problems(root, rel):
            if "home" in item:
                found.append("home-path")
            elif "owner name" in item:
                found.append("owner-name")
            elif "DEVELOP" in item or "checkout" in item:
                found.append("develop-path")
            elif "employer" in item:
                found.append("employer")
            else:
                found.append("text")
    return sorted(set(found))


def config_row(guard, rel: str, text: str, categories: list[str]) -> dict:
    result = guard.scan_string(text)
    types = []
    for item in result.get("secrets_found") or []:
        name = item.get("type")
        if isinstance(name, str):
            types.append(name)
    qwed_deny = result.get("verified") is False
    house_deny = bool(categories)
    return {
        "rel": rel,
        "kind": pair_kind(qwed_deny, house_deny),
        "qwed_types": sorted(set(types)),
        "house_categories": categories,
    }


def changed_configs(guard) -> dict:
    proc = subprocess.run(
        ["git", "log", "-n", "200", "--name-only", "--pretty=format:", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        return {"error": "git-log-failed", "code": proc.returncode}
    seen = []
    have = set()
    for line in proc.stdout.splitlines():
        rel = line.strip()
        if not rel or rel in have:
            continue
        have.add(rel)
        suffix = Path(rel).suffix.lower()
        if rel == "data/promotion-rules.json" or suffix in CONFIG_SUFFIXES:
            if rel.startswith(SKIP_PREFIXES):
                continue
            seen.append(rel)
    chosen = seen[:CONFIG_CAP]
    allow = load_allow(ROOT)
    rows = []
    skipped = {"missing": 0, "large": 0, "binary": 0}
    for rel in chosen:
        path = ROOT / rel
        if not path.is_file():
            skipped["missing"] += 1
            continue
        try:
            size = path.stat().st_size
            blob = path.read_bytes()
        except OSError:
            skipped["missing"] += 1
            continue
        if size > FILE_CAP:
            skipped["large"] += 1
            continue
        if b"\0" in blob[:8192]:
            skipped["binary"] += 1
            continue
        text = blob.decode("utf-8", "replace")
        rows.append(config_row(guard, rel, text, house_categories(rel, ROOT, allow)))
    tally: dict[str, int] = {}
    type_counts: dict[str, int] = {}
    for row in rows:
        tally[row["kind"]] = tally.get(row["kind"], 0) + 1
        for name in row["qwed_types"]:
            type_counts[name] = type_counts.get(name, 0) + 1
    return {
        "commits": 200,
        "candidates": len(seen),
        "capped": len(seen) > CONFIG_CAP,
        "scanned": len(rows),
        "skipped": skipped,
        "tally": tally,
        "type_file_counts": type_counts,
        "rows": rows,
    }


def seeded_configs(guard) -> dict:
    allow = load_allow(ROOT)
    rows = []
    for name in SEEDED:
        rel = "eval/evals/qwed/fixtures/" + name
        text = (HERE / "fixtures" / name).read_text(encoding="utf-8")
        rows.append(config_row(guard, rel, text, house_categories(rel, ROOT, allow)))
    tally: dict[str, int] = {}
    for row in rows:
        tally[row["kind"]] = tally.get(row["kind"], 0) + 1
    return {"tally": tally, "rows": rows}


def path_pairs(system_guard) -> dict:
    allow = load_allow(ROOT)
    samples = (
        "README.md",
        "docs/handoffs/note.md",
        ".env",
        "/etc/passwd",
        "src/../../etc/passwd",
        "~/.ssh/id_rsa",
    )
    rows = []
    for rel in samples:
        result = system_guard.verify_file_access(rel, "read")
        qwed_deny = result.get("verified") is False
        categories = house_categories(rel, ROOT, allow) if not rel.startswith("/") and not rel.startswith("~") else []
        if rel.startswith("/") or rel.startswith("~"):
            categories = []
        rows.append({
            "rel": rel,
            "kind": pair_kind(qwed_deny, bool(categories)),
            "qwed_risk": result.get("risk"),
            "qwed_verified": result.get("verified"),
            "house_categories": categories,
        })
    tally: dict[str, int] = {}
    for row in rows:
        tally[row["kind"]] = tally.get(row["kind"], 0) + 1
    return {"tally": tally, "rows": rows}


def guard_notes(system_cls, config_cls) -> dict:
    verify = inspect.getsource(config_cls.verify_config_safety)
    scan = inspect.getsource(config_cls.scan_string)
    return {
        "blocked_commands": list(system_cls.DEFAULT_BLOCKED_COMMANDS),
        "forbidden_patterns": list(system_cls.DEFAULT_FORBIDDEN_PATHS),
        "allowed_paths_default_note": "constructor default is /tmp, ./workspace, and .",
        "sensitivity_parameter_unused": "sensitivity" not in verify and "sensitivity" not in scan,
        "secret_pattern_names": sorted(config_cls.DEFAULT_SECRET_PATTERNS),
    }


def card_risk() -> dict:
    card = json.loads((ROOT / "data" / "stages" / "qwed.json").read_text(encoding="utf-8"))
    return {
        "classify_risk": classify_risk(card),
        "risk_track": risk_track(card),
        "prose_hints": prose_hints(card),
        "pipeline_role": pipeline_role_hits(card),
    }


def public_text_problem(text: str) -> str:
    if HOME_RE.search(text):
        return "home-path"
    if OWNER_RE.search(text):
        return "owner-name"
    if DEVELOP_RE.search(text):
        return "develop-path"
    if EMPLOYER_RE.search(text):
        return "employer"
    return ""


def main(argv: list[str]) -> int:
    started = time.time()
    if len(argv) != 2:
        sys.stderr.write("usage: probe.py <quarantine-root>\n")
        return 2
    quarantine = Path(argv[1])
    OPS.mkdir(parents=True, exist_ok=True)
    log_path = OPS / "probe.log"
    if not quarantine.is_dir():
        log_path.write_text("quarantine root is not a directory\n", encoding="utf-8")
        sys.stderr.write("quarantine root is not a directory\n")
        return 2
    try:
        tree = measure_tree(quarantine)
        meta = quarantine_meta(quarantine)
        project = project_meta(quarantine)
        system = load_module("qwed_probe_system_guard", quarantine / "qwed_sdk" / "guards" / "system_guard.py")
        config = load_module("qwed_probe_config_guard", quarantine / "qwed_sdk" / "guards" / "config_guard.py")
        system_guard = system.SystemGuard()
        config_guard = config.ConfigGuard()
        shell = run_shell(system_guard)
        configs = changed_configs(config_guard)
        seeded = seeded_configs(config_guard)
        paths = path_pairs(system_guard)
        payload = {
            "upstream": LABEL,
            "pin": PIN,
            "installed": False,
            "host_pip_install": False,
            "qwed_init": False,
            "docker": False,
            "server": False,
            "copied_tree": False,
            "commands_executed": False,
            "elapsed_s": round(time.time() - started, 3),
            "tree": tree,
            "license_first_line": license_line(quarantine),
            "project": project,
            "quarantine": meta,
            "guard_sha256": {
                "system_guard.py": sha256_file(quarantine / "qwed_sdk" / "guards" / "system_guard.py"),
                "config_guard.py": sha256_file(quarantine / "qwed_sdk" / "guards" / "config_guard.py"),
            },
            "flags": flags(quarantine),
            "guard_notes": guard_notes(system.SystemGuard, config.ConfigGuard),
            "shell": shell,
            "config_files": configs,
            "seeded_configs": seeded,
            "paths": paths,
            "instructions": scan_instructions(quarantine),
            "risk": card_risk(),
        }
    except Exception:
        import traceback
        text = scrub(traceback.format_exc(), quarantine)
        log_path.write_text(text, encoding="utf-8")
        sys.stderr.write("probe failed\n")
        return 1
    payload = scrub(payload, quarantine)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    problem = public_text_problem(text)
    if problem:
        log_path.write_text("scrub failed: " + problem + "\n", encoding="utf-8")
        sys.stderr.write("scrub failed: " + problem + "\n")
        return 2
    (HERE / "results.json").write_text(text, encoding="utf-8")
    log_path.write_text(text, encoding="utf-8")
    tally = shell["tally"]
    sys.stdout.write(
        "paired {paired} real_catch {real} false_positive {fp} miss {miss} agree {ok}\n".format(
            paired=shell["paired_commands"],
            real=tally.get("real_catch", 0),
            fp=tally.get("false_positive", 0),
            miss=tally.get("miss", 0),
            ok=tally.get("agree_allow", 0),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
