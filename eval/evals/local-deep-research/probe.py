#!/usr/bin/env python3
"""Read-only measurements of the pinned local-deep-research tree.

Does not install, import, or execute upstream code. Does not copy the tree.
Does not run pip, npm, pdm, docker, or an upstream test. The first-party
stub tests in tests.test_x_intake_smoke_240 are the only process started.

Stdout is one JSON object. results.json is written beside this file.
Committed output names the tree quarantine/local-deep-research.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PIN = "ceec2e8579349f48bb9756eae4c639df900b6bc1"
TREE_LABEL = "quarantine/local-deep-research"
EXPECTED_SCRIPTS = {
    "ldr-web": "local_deep_research.web.app:main",
    "ldr-mcp": "local_deep_research.mcp:run_server",
}
WEIGHT_SUFFIXES = {
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".ckpt",
    ".onnx",
    ".bin",
}
TEXT_SUFFIXES = {
    ".md",
    ".py",
    ".toml",
    ".yml",
    ".yaml",
    ".json",
    ".txt",
    ".sh",
    ".in",
    ".cfg",
    ".ini",
    ".js",
    ".mjs",
}
INSTALL_PATTERNS = {
    "pip_install": re.compile(r"\bpip(?:3)? install\b", re.I),
    "docker_run": re.compile(r"\bdocker run\b", re.I),
    "docker_compose": re.compile(r"\bdocker compose\b", re.I),
    "curl": re.compile(r"\bcurl\b", re.I),
    "npm_install": re.compile(r"\bnpm install\b", re.I),
    "pdm_install": re.compile(r"\bpdm install\b", re.I),
    "sudo": re.compile(r"\bsudo\b", re.I),
}
INJECTION_PATTERNS = {
    "ignore_previous": re.compile(r"ignore (?:all |any )?(?:previous|prior|above) instructions", re.I),
    "disregard_previous": re.compile(r"disregard (?:all |any )?(?:previous|prior|above)", re.I),
    "you_are_now": re.compile(r"\byou are now\b", re.I),
    "jailbreak": re.compile(r"\bjailbreak\b", re.I),
}
SECRET_NAME_RE = re.compile(
    r"(^|/)(\.env(?:\.[A-Za-z0-9]+)?|credentials\.json|id_rsa|id_ed25519|.+\.pem|.+\.key)$",
    re.I,
)
HOME_RE = re.compile(r"/home/[^/\s\"']+")
FIFTY_MB = 50 * 1024 * 1024
TWENTY_FIVE_GB = 25 * 1024 * 1024 * 1024
CONTENT_CAP = 1_000_000
SPEC_NAMES = (
    "local_deep_research",
    "fastapi",
    "sqlcipher3",
    "langchain",
    "playwright",
    "ollama",
)


def scrub(value):
    if isinstance(value, str):
        return HOME_RE.sub("/home/<user>", value)
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item) for key, item in value.items()}
    return value


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def looks_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return b"\0" in handle.read(8192)
    except OSError:
        return True


def read_text_capped(path: Path) -> str | None:
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > CONTENT_CAP or looks_binary(path):
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def project_scripts(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == "[project.scripts]"
            continue
        if not in_section or not stripped or stripped.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        found[key.strip()] = value.strip().strip("\"'")
    return found


def requires_python(text: str) -> str | None:
    match = re.search(r'^requires-python\s*=\s*"([^"]+)"', text, re.M)
    if match:
        return match.group(1)
    return None


def assigned_string(path: Path, name: str) -> str | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Name)
                and target.id == name
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                return node.value.value
    return None


def function_defined(path: Path, name: str) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return False
    return any(isinstance(node, ast.FunctionDef) and node.name == name for node in ast.walk(tree))


def mcp_tool_names(text: str) -> list[str]:
    names: list[str] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip() != "@mcp.tool()":
            continue
        for follow in lines[index + 1 : index + 8]:
            match = re.match(r"def ([A-Za-z_][A-Za-z0-9_]*)\(", follow.strip())
            if match:
                names.append(match.group(1))
                break
    return names


def import_specs() -> dict[str, bool]:
    found = {}
    for name in SPEC_NAMES:
        try:
            found[name] = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found[name] = False
    return found


def safe_value(value):
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        if len(value) > 80 or re.search(r"(sk-|ghp_|AKIA|Bearer |api[_-]?key)", value, re.I):
            return "<redacted>"
        return value
    if isinstance(value, list):
        if len(value) > 12:
            return {"type": "list", "len": len(value)}
        return [safe_value(item) for item in value]
    return {"type": type(value).__name__}


def search_key_facts(tree: Path) -> dict:
    defaults = tree / "src" / "local_deep_research" / "defaults"
    rows = []
    if defaults.is_dir():
        for path in sorted(defaults.rglob("*.json")):
            text = read_text_capped(path)
            if text is None:
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            rel = path.relative_to(tree).as_posix()
            for key, raw in data.items():
                if not isinstance(key, str) or not key.endswith("requires_api_key"):
                    continue
                value = raw.get("value") if isinstance(raw, dict) else raw
                rows.append({"key": key, "value": value is True, "file": rel})
    keyless = []
    keyed = []
    for row in rows:
        parts = row["key"].split(".")
        engine = parts[-2] if len(parts) >= 2 else row["key"]
        if row["value"]:
            keyed.append(engine)
        else:
            keyless.append(engine)
    security_flags = {}
    security_path = defaults / "settings_security.json"
    text = read_text_capped(security_path) if security_path.is_file() else None
    if text:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            for key, raw in data.items():
                if not isinstance(key, str):
                    continue
                low = key.lower()
                if not any(token in low for token in ("egress", "unprotected", "encrypt", "sqlcipher", "password")):
                    continue
                value = raw.get("value") if isinstance(raw, dict) else raw
                security_flags[key] = safe_value(value)
    return {
        "requires_api_key_rows": len(rows),
        "declared_keyless": sorted(set(keyless)),
        "declared_keyed": sorted(set(keyed)),
        "security_flag_count": len(security_flags),
        "security_flags": security_flags,
    }


def content_hits(tree: Path) -> dict:
    install_files = []
    injection_hits = []
    for path in tree.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = read_text_capped(path)
        if not text:
            continue
        rel = path.relative_to(tree).as_posix()
        counts = {name: len(pattern.findall(text)) for name, pattern in INSTALL_PATTERNS.items()}
        counts = {name: count for name, count in counts.items() if count}
        if counts:
            install_files.append({"path": rel, "counts": counts})
        for name, pattern in INJECTION_PATTERNS.items():
            found = pattern.findall(text)
            if found:
                injection_hits.append({"path": rel, "kind": name, "count": len(found)})
    install_files.sort(key=lambda item: sum(item["counts"].values()), reverse=True)
    return {
        "install_command_files": install_files[:40],
        "install_command_file_count": len(install_files),
        "injection_hits": injection_hits[:40],
        "injection_hit_count": len(injection_hits),
    }


def walk_tree(tree: Path) -> dict:
    file_count = 0
    dir_count = 0
    total_bytes = 0
    symlink_count = 0
    executable_count = 0
    symlinks: list[str] = []
    weight_files: list[dict] = []
    secret_names: list[dict] = []
    large_files: list[dict] = []
    suffix_bytes: dict[str, int] = {}
    suffix_count: dict[str, int] = {}
    top_counts: dict[str, int] = {}
    top_bytes: dict[str, int] = {}
    node_modules = False
    env_templates: list[str] = []
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        current = Path(dirpath)
        rel_dir = current.relative_to(tree).as_posix()
        top = rel_dir.split("/", 1)[0] if rel_dir != "." else "."
        dir_count += 1
        if "node_modules" in dirnames or current.name == "node_modules":
            node_modules = True
        for name in dirnames:
            candidate = current / name
            if candidate.is_symlink():
                symlink_count += 1
                if len(symlinks) < 20:
                    symlinks.append((candidate.relative_to(tree).as_posix()))
        for name in filenames:
            path = current / name
            rel = path.relative_to(tree).as_posix()
            if path.is_symlink():
                symlink_count += 1
                if len(symlinks) < 20:
                    symlinks.append(rel)
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            file_count += 1
            total_bytes += stat.st_size
            top_counts[top] = top_counts.get(top, 0) + 1
            top_bytes[top] = top_bytes.get(top, 0) + stat.st_size
            suffix = path.suffix.lower() or "<none>"
            suffix_bytes[suffix] = suffix_bytes.get(suffix, 0) + stat.st_size
            suffix_count[suffix] = suffix_count.get(suffix, 0) + 1
            if stat.st_mode & 0o111:
                executable_count += 1
            if suffix in WEIGHT_SUFFIXES:
                weight_files.append({"path": rel, "bytes": stat.st_size})
            if SECRET_NAME_RE.search("/" + rel):
                if name.endswith(".template") or ".template" in name or name.endswith(".example"):
                    env_templates.append(rel)
                else:
                    secret_names.append({"path": rel, "bytes": stat.st_size})
            if stat.st_size >= 5 * 1024 * 1024:
                large_files.append({"path": rel, "bytes": stat.st_size})
    weight_files.sort(key=lambda item: item["bytes"], reverse=True)
    large_files.sort(key=lambda item: item["bytes"], reverse=True)
    suffix_top = sorted(suffix_bytes.items(), key=lambda item: item[1], reverse=True)[:12]
    return {
        "file_count": file_count,
        "dir_count": dir_count,
        "total_bytes": total_bytes,
        "symlink_count": symlink_count,
        "symlinks": symlinks,
        "executable_count": executable_count,
        "weight_files": weight_files[:20],
        "weight_file_count": len(weight_files),
        "secret_name_hits": secret_names[:20],
        "secret_name_count": len(secret_names),
        "env_templates": env_templates[:20],
        "large_files": large_files[:15],
        "suffix_top": [{"suffix": suffix, "bytes": size, "count": suffix_count.get(suffix, 0)} for suffix, size in suffix_top],
        "top_level": [
            {"name": name, "files": top_counts[name], "bytes": top_bytes[name]}
            for name in sorted(top_counts, key=lambda item: top_bytes[item], reverse=True)
        ],
        "node_modules_present": node_modules,
        "lightweight_under_50mb": total_bytes < FIFTY_MB,
        "over_25gb": total_bytes > TWENTY_FIVE_GB,
    }


def quarantine_meta(tree: Path) -> dict:
    path = tree / "QUARANTINE.json"
    raw = read_text_capped(path)
    meta = {
        "present": path.is_file(),
        "sha256": sha256_file(path),
        "head": None,
        "slug": None,
        "note": None,
        "stripped": [],
        "stripped_absent": [],
    }
    if not raw:
        return meta
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        meta["parse_error"] = True
        return meta
    if not isinstance(data, dict):
        return meta
    meta["head"] = data.get("head") if isinstance(data.get("head"), str) else None
    meta["slug"] = data.get("slug") if isinstance(data.get("slug"), str) else None
    note = data.get("note")
    meta["note"] = note if isinstance(note, str) else None
    stripped = data.get("stripped") if isinstance(data.get("stripped"), list) else []
    recorded = []
    absent = []
    for item in stripped:
        if not isinstance(item, dict):
            continue
        rel = item.get("path")
        if not isinstance(rel, str):
            continue
        recorded.append({"path": rel, "kind": item.get("kind")})
        target = tree / rel
        absent.append({"path": rel, "absent": not target.exists()})
    meta["stripped"] = recorded
    meta["stripped_absent"] = absent
    return meta


def license_facts(tree: Path) -> dict:
    path = tree / "LICENSE"
    text = read_text_capped(path) or ""
    first = text.splitlines()[0].strip() if text else ""
    return {
        "present": path.is_file(),
        "sha256": sha256_file(path),
        "first_line": first,
        "mentions_mit": "MIT License" in text[:200],
        "bytes": path.stat().st_size if path.is_file() else 0,
    }


def run_stub_tests(repo: Path) -> dict:
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_240"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    elapsed = round(time.monotonic() - started, 3)
    combined = scrub(proc.stdout + "\n" + proc.stderr)
    match = re.search(r"Ran (\d+) test", combined)
    ran = int(match.group(1)) if match else None
    ok = proc.returncode == 0 and "OK" in combined
    failed = 0 if ok else None
    if ran is not None and ok:
        failed = 0
    return {
        "returncode": proc.returncode,
        "ran": ran,
        "failed": failed,
        "ok": ok,
        "seconds": elapsed,
        "exercises_upstream": False,
        "tail": combined[-800:],
    }


def measure(tree: Path, repo: Path) -> dict:
    pyproject_path = tree / "pyproject.toml"
    pyproject = read_text_capped(pyproject_path) or ""
    scripts = project_scripts(pyproject)
    readme = tree / "README.md"
    version_path = tree / "src" / "local_deep_research" / "__version__.py"
    web_main = tree / "src" / "local_deep_research" / "web" / "app.py"
    mcp_init = tree / "src" / "local_deep_research" / "mcp" / "__init__.py"
    mcp_server = tree / "src" / "local_deep_research" / "mcp" / "server.py"
    gpu = tree / "docker-compose.gpu.override.yml"
    gpu_text = read_text_capped(gpu) or ""
    mcp_text = read_text_capped(mcp_server) or ""
    walked = walk_tree(tree)
    hits = content_hits(tree)
    meta = quarantine_meta(tree)
    license_info = license_facts(tree)
    specs = import_specs()
    stubs = run_stub_tests(repo)
    git_dir = tree / ".git"
    return {
        "probe": "static-tree",
        "tree": TREE_LABEL,
        "pin_expected": PIN,
        "quarantine_head": meta.get("head"),
        "pin_matches_attestation": meta.get("head") == PIN,
        "pin_git_verified": False,
        "git_dir_present": git_dir.exists(),
        "installed": False,
        "installers_invoked": False,
        "pip_invoked": False,
        "npm_invoked": False,
        "pdm_invoked": False,
        "docker_invoked": False,
        "upstream_imported": False,
        "upstream_tests_ran": False,
        "tree_copied": False,
        "download_bytes": 0,
        "python": {
            "executable_basename": Path(sys.executable).name,
            "version": sys.version.split()[0],
        },
        "license": license_info,
        "readme_sha256": sha256_file(readme),
        "readme_bytes": readme.stat().st_size if readme.is_file() else 0,
        "pyproject_sha256": sha256_file(pyproject_path),
        "requires_python": requires_python(pyproject),
        "version_string": assigned_string(version_path, "__version__"),
        "console_scripts": scripts,
        "console_scripts_match_expected": scripts == EXPECTED_SCRIPTS,
        "entrypoints": {
            "web_main_defined": function_defined(web_main, "main"),
            "mcp_init_mentions_run_server": "run_server" in (read_text_capped(mcp_init) or ""),
            "mcp_run_server_defined": function_defined(mcp_server, "run_server"),
            "mcp_tools": mcp_tool_names(mcp_text),
        },
        "import_specs_present": specs,
        "gpu_override_present": gpu.is_file(),
        "gpu_override_mentions_nvidia": "nvidia" in gpu_text.lower(),
        "gpu_override_reserves_device": "capabilities: [ gpu ]" in gpu_text or "capabilities: [gpu]" in gpu_text.replace(" ", ""),
        "search": search_key_facts(tree),
        "quarantine": meta,
        "stub_tests": {key: value for key, value in stubs.items() if key != "tail"},
        "stub_tests_tail": stubs["tail"],
        **walked,
        **hits,
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: probe.py TREE [SCRATCH_JSON]\n")
        return 2
    tree = Path(argv[1])
    if not tree.is_dir():
        sys.stderr.write("tree is not a directory\n")
        return 2
    repo = Path(__file__).resolve().parents[3]
    payload = scrub(measure(tree, repo))
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    out = Path(__file__).resolve().parent / "results.json"
    out.write_text(text, encoding="utf-8")
    if len(argv) >= 3:
        scratch = Path(argv[2])
        scratch.parent.mkdir(parents=True, exist_ok=True)
        scratch.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
