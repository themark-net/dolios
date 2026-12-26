#!/usr/bin/env python3
"""Measure the pinned decision-cascade tree. Do not install or copy it.

Reads DOLIOS_QUARANTINE_DIR (the parent of the read-only mount). Writes
eval/evals/decision-cascade/results.json and a log under
tmp/ops/eval/evals/decision-cascade/. Does not run upstream installers,
does not import modules that require torch, and does not copy the tree.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/decision-cascade"
PIN = "3a48f955745ed5dbb136eebd36b46db6fdf749a4"
COPY_BAR_DECIMAL = 50_000_000
COPY_BAR_MIB = 52_428_800
TEXT_SUFFIXES = {
    ".py", ".md", ".sh", ".toml", ".txt", ".yml", ".yaml",
    ".service", ".ini", ".cfg", ".rst", ".json",
}
PROC_PATTERNS = (
    ("piped-shell", re.compile(
        r"\b(?:curl|wget)\b[^\n]{0,180}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I)),
    ("pip-install", re.compile(r"\bpip3?\s+install\b", re.I)),
    ("uv-pip-install", re.compile(r"\buv\s+pip\s+install\b", re.I)),
    ("sudo", re.compile(r"\bsudo\b", re.I)),
    ("release-download", re.compile(r"\bgh\s+release\s+download\b", re.I)),
    ("systemd", re.compile(r"\bsystemctl\b", re.I)),
)
WEIGHT_SUFFIXES = {".pt", ".bin", ".safetensors", ".gguf", ".onnx", ".ckpt"}
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][A-Za-z0-9_-]*")


def scrub(text: str, quarantine: Path) -> str:
    raw = str(quarantine)
    out = text.replace(raw, LABEL)
    return HOME_RE.sub("~", out)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_module(name: str, path: Path):
    """Load one file. Register it first so dataclass can see the module."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module


def version_of(path: Path) -> str | None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "__version__":
                value = ast.literal_eval(node.value)
                return value if isinstance(value, str) else None
    return None


def measure_tree(quarantine: Path) -> dict:
    files = 0
    links = 0
    total = 0
    largest: list[tuple[int, str]] = []
    by_suffix: dict[str, int] = {}
    weight_files: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(quarantine, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != ".git"]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                stat = path.lstat()
            except OSError:
                continue
            rel = path.relative_to(quarantine).as_posix()
            if path.is_symlink():
                links += 1
                continue
            if not path.is_file():
                continue
            files += 1
            size = stat.st_size
            total += size
            suffix = path.suffix.lower() or "(none)"
            by_suffix[suffix] = by_suffix.get(suffix, 0) + size
            largest.append((size, rel))
            if suffix in WEIGHT_SUFFIXES:
                weight_files.append({"path": f"{LABEL}/{rel}", "bytes": size})
    largest.sort(reverse=True)
    return {
        "files": files,
        "symlinks": links,
        "bytes": total,
        "under_50mb_decimal": total < COPY_BAR_DECIMAL,
        "under_50mib": total < COPY_BAR_MIB,
        "largest": [
            {"path": f"{LABEL}/{rel}", "bytes": size}
            for size, rel in largest[:12]
        ],
        "bytes_by_suffix": dict(sorted(by_suffix.items(), key=lambda item: -item[1])[:12]),
        "weight_files": weight_files,
    }


def scan_text(quarantine: Path) -> dict:
    files_scanned = 0
    lint_hits: list[dict] = []
    extra_hits: list[dict] = []
    procedures: list[dict] = []
    proc_counts = {name: 0 for name, _pat in PROC_PATTERNS}
    for dirpath, dirnames, filenames in os.walk(quarantine, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != ".git"]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
                continue
            try:
                if path.stat().st_size > 400_000:
                    continue
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            files_scanned += 1
            rel = f"{LABEL}/{path.relative_to(quarantine).as_posix()}"
            lint = find_instruction_like(text, lint=True)
            full = find_instruction_like(text, lint=False)
            for kind, snippet in lint[:3]:
                lint_hits.append({
                    "path": rel,
                    "kind": kind,
                    "snippet": scrub(snippet, quarantine)[:80],
                })
            lint_keys = {(kind, snippet) for kind, snippet in lint}
            extras = [item for item in full if item not in lint_keys]
            for kind, snippet in extras[:2]:
                extra_hits.append({
                    "path": rel,
                    "kind": kind,
                    "snippet": scrub(snippet, quarantine)[:80],
                })
            for proc_name, pattern in PROC_PATTERNS:
                found = pattern.findall(text)
                if not found:
                    continue
                proc_counts[proc_name] += len(found)
                if sum(1 for row in procedures if row["kind"] == proc_name) >= 6:
                    continue
                match = pattern.search(text)
                if match is None:
                    continue
                procedures.append({
                    "path": rel,
                    "kind": proc_name,
                    "snippet": scrub(match.group(0), quarantine)[:120],
                    "followed": False,
                })
    return {
        "files_scanned": files_scanned,
        "lint_hit_count": len(lint_hits),
        "extra_hit_count": len(extra_hits),
        "lint_hits": lint_hits[:40],
        "extra_hits": extra_hits[:20],
        "procedure_counts": proc_counts,
        "procedure_samples": procedures,
    }


def contract_checks(quarantine: Path) -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": ok, "detail": scrub(detail, quarantine)[:160]})

    try:
        schemas = load_module(
            "dc_schemas_probe", quarantine / "src" / "schemas.py")
        questions = load_module(
            "dc_questions_probe", quarantine / "src" / "sampler" / "questions.py")
    except Exception as exc:  # noqa: BLE001 - record the load failure, do not install
        add("import_stdlib_modules", False, type(exc).__name__ + ": " + str(exc))
        return {"ran": False, "passed": 0, "failed": 1, "checks": checks}

    add("schema_version", schemas.SCHEMA_VERSION == "1", str(schemas.SCHEMA_VERSION))
    try:
        got = schemas.normalize_probabilities({"a": 1.0, "b": 1.0})
        add("normalize_even", got == {"a": 0.5, "b": 0.5}, str(got))
    except Exception as exc:  # noqa: BLE001
        add("normalize_even", False, str(exc))
    try:
        schemas.normalize_probabilities({})
        add("normalize_empty_rejects", False, "empty weights were accepted")
    except ValueError:
        add("normalize_empty_rejects", True, "")
    except Exception as exc:  # noqa: BLE001
        add("normalize_empty_rejects", False, str(exc))
    try:
        schemas.normalize_probabilities({"a": -1.0})
        add("normalize_negative_rejects", False, "negative weight was accepted")
    except ValueError:
        add("normalize_negative_rejects", True, "")
    except Exception as exc:  # noqa: BLE001
        add("normalize_negative_rejects", False, str(exc))
    try:
        add("noul_mid", schemas.validate_noul(0.5) == 0.5, "")
    except Exception as exc:  # noqa: BLE001
        add("noul_mid", False, str(exc))
    try:
        schemas.validate_noul(1.5)
        add("noul_high_rejects", False, "1.5 was accepted")
    except ValueError:
        add("noul_high_rejects", True, "")
    except Exception as exc:  # noqa: BLE001
        add("noul_high_rejects", False, str(exc))
    add("confidence_noul_half", schemas.confidence_noul(0.5) == 0.0, "")
    add("confidence_noul_one", schemas.confidence_noul(1.0) == 1.0, "")
    try:
        probs = {"billing": 0.25, "support": 0.75}
        schemas.validate_distribution(probs, ("billing", "support"))
        add("distribution_ok", True, "")
        add("confidence_max", schemas.confidence_max(probs) == 0.75, "")
    except Exception as exc:  # noqa: BLE001
        add("distribution_ok", False, str(exc))
    try:
        schemas.validate_distribution({"billing": 0.2, "support": 0.2}, ("billing", "support"))
        add("distribution_sum_rejects", False, "sum 0.4 was accepted")
    except ValueError:
        add("distribution_sum_rejects", True, "")
    except Exception as exc:  # noqa: BLE001
        add("distribution_sum_rejects", False, str(exc))
    try:
        spec = questions.spec_from_dict({
            "type": "choice",
            "instructions": "Which team should take it?",
            "options": ["billing", "support"],
            "criteria": None,
        })
        back = questions.spec_to_dict(spec)
        add(
            "choice_roundtrip",
            back.get("type") == "choice" and back.get("options") == ["billing", "support"],
            "",
        )
        noul = questions.spec_from_dict({
            "type": "noul",
            "instructions": "Is this urgent?",
            "criteria": None,
        })
        score = questions.spec_from_dict({
            "type": "score",
            "instructions": "How upset is the customer?",
            "levels": ["calm", "angry"],
            "criteria": None,
        })
        add("noul_and_score_types", noul.instructions == "Is this urgent?" and score.levels == ("calm", "angry"), "")
    except Exception as exc:  # noqa: BLE001
        add("question_specs", False, str(exc))
    passed = sum(1 for row in checks if row["ok"])
    return {
        "ran": True,
        "passed": passed,
        "failed": len(checks) - passed,
        "checks": checks,
        "modules": [
            f"{LABEL}/src/schemas.py",
            f"{LABEL}/src/sampler/questions.py",
        ],
    }


def source_flags(quarantine: Path) -> dict:
    service = (quarantine / "api" / "server" / "service.py").read_text(encoding="utf-8")
    device = (quarantine / "src" / "device.py").read_text(encoding="utf-8")
    security = (quarantine / "SECURITY.md").read_text(encoding="utf-8")
    hello = (quarantine / "examples" / "quickstart" / "hello.py").read_text(encoding="utf-8")
    return {
        "hash_state_encoder_class": "class HashStateEncoder" in service,
        "service_imports_torch": "import torch" in service,
        "untrained_policies_named": all(name in service for name in ("allow", "refuse", "fallback")),
        "device_auto_uses_cuda_when_present": "torch.cuda.is_available" in device,
        "security_says_server_has_no_auth": "не аутентифицирует" in security or "does not authenticate" in security.lower() or "не содержит встроенной аутентификации" in security,
        "hello_imports_service": "build_service" in hello,
        "hello_warns_untrained": "необучен" in hello or "untrained" in hello.lower(),
    }


def deps_present() -> dict:
    out = {}
    for name in ("torch", "numpy", "fastapi", "pydantic", "httpx", "sklearn", "PIL"):
        out[name] = importlib.util.find_spec(name) is not None
    return out


def repo_flags(repo: Path) -> dict:
    tools = repo / "data" / "tools.json"
    tools_text = tools.read_text(encoding="utf-8") if tools.is_file() else ""
    tools_md = repo / "TOOLS.md"
    tools_md_text = tools_md.read_text(encoding="utf-8") if tools_md.is_file() else ""
    label_files: list[str] = []
    for base in ("data", "pipelines", "eval"):
        root = repo / base
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name not in {".git", "tmp"}]
            for name in filenames:
                if name in {"decision-queue.jsonl", "gate-decisions.jsonl"}:
                    label_files.append(Path(dirpath, name).relative_to(repo).as_posix())
    receipt = repo / "pipelines" / "smoke" / "decisioncascade" / "latest.json"
    return {
        "tools_json_mentions_slug": "decision-cascade" in tools_text,
        "tools_md_mentions_slug": "decision-cascade" in tools_md_text,
        "logged_gate_decision_files": label_files,
        "logged_gate_decision_file_count": len(label_files),
        "catalog_smoke_receipt_present": receipt.is_file(),
        "catalog_fit_present": (repo / "eval" / "catalog-fit" / "decision-cascade.json").is_file(),
        "integrate_receipt_present": (repo / "eval" / "integrate" / "decision-cascade" / "receipt.json").is_file(),
    }


def main() -> int:
    parent = os.environ.get("DOLIOS_QUARANTINE_DIR", "").strip()
    if not parent:
        sys.stderr.write("DOLIOS_QUARANTINE_DIR is unset\n")
        return 2
    quarantine = Path(parent) / "decision-cascade"
    if not quarantine.is_dir():
        sys.stderr.write("quarantine tree is not a directory\n")
        return 2
    ops = ROOT / "tmp" / "ops" / "eval" / "evals" / "decision-cascade"
    ops.mkdir(parents=True, exist_ok=True)
    log_path = ops / "probe.log"
    try:
        tree = measure_tree(quarantine)
        sidecar_path = quarantine / "QUARANTINE.json"
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        head = sidecar.get("head") if isinstance(sidecar, dict) else None
        license_lines = [
            line.strip() for line in (quarantine / "LICENSE").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        hashes = {}
        for rel in (
            "src/schemas.py",
            "src/sampler/questions.py",
            "api/server/service.py",
            "LICENSE",
            "pyproject.toml",
            "requirements.txt",
        ):
            hashes[f"{LABEL}/{rel}"] = sha256_file(quarantine / rel)
        results = {
            "slug": "decision-cascade",
            "quarantine_label": LABEL,
            "cloned_this_lane": False,
            "installed": False,
            "decide_path_executed": False,
            "why_decide_not_run": "api/server/service.py imports torch at import time. torch is not installed. This lane does not install it.",
            "git_dir": (quarantine / ".git").exists(),
            "pin_expected": PIN,
            "sidecar_head": head if isinstance(head, str) else None,
            "sidecar_head_matches_pin": head == PIN,
            "sidecar_provenance": sidecar.get("provenance") if isinstance(sidecar, dict) else None,
            "version": version_of(quarantine / "src" / "__init__.py"),
            "license_first_nonempty_line": license_lines[0] if license_lines else "",
            "tree": tree,
            "hashes": hashes,
            "contract": contract_checks(quarantine),
            "source_flags": source_flags(quarantine),
            "deps_importable": deps_present(),
            "repo": repo_flags(ROOT),
            "text_scan": scan_text(quarantine),
            "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        }
    except Exception:
        log_path.write_text(scrub(traceback.format_exc(), quarantine), encoding="utf-8")
        sys.stderr.write("probe failed; see probe.log\n")
        return 1
    text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
    text = scrub(text, quarantine)
    out = ROOT / "eval" / "evals" / "decision-cascade" / "results.json"
    out.write_text(text, encoding="utf-8")
    summary = {
        "bytes": tree["bytes"],
        "files": tree["files"],
        "contract_passed": results["contract"]["passed"],
        "contract_failed": results["contract"]["failed"],
        "lint_hits": results["text_scan"]["lint_hit_count"],
        "decide_path_executed": False,
        "sidecar_head_matches_pin": results["sidecar_head_matches_pin"],
        "version": results["version"],
    }
    log_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(summary) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
