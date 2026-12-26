#!/usr/bin/env python3
"""Read-only measurements of the pinned hindsight tree.

Does not install, import, or execute upstream code. Does not copy the tree.
Does not run pip, npm, docker, helm, curl, or an upstream test. The only
process started is the first-party stub suite tests.test_x_intake_smoke_246.

Stdout is one JSON object. results.json is written beside this file.
Committed output names the tree quarantine/hindsight.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/hindsight"
PIN = "fc7ea87f381ddba852e4038da6d8fb1539415ec7"
COPY_BAR_DECIMAL = 50_000_000
COPY_BAR_MIB = 52_428_800
PULL_LIMIT_BYTES = 25 * 1024 * 1024 * 1024
CONTENT_CAP = 1_000_000
LARGE_FILE = 5 * 1024 * 1024
TEXT_SUFFIXES = {
    ".md", ".mdx", ".py", ".toml", ".yml", ".yaml", ".txt", ".sh",
    ".rst", ".cfg", ".ini", ".ts", ".tsx", ".js", ".mjs", ".hbs",
}
SKIP_CONTENT_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "dist", ".next", "coverage",
}
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".onnx", ".bin"}
SMOKE_METHODS = ("ensure_running", "get_url", "stop", "is_running")
SPEC_NAMES = ("hindsight_embed", "hindsight_client", "rich", "aiohttp")
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][A-Za-z0-9_-]*")
SECRET_NAME_RE = re.compile(
    r"(^|/)(\.env(?:\.[A-Za-z0-9_-]+)?|credentials\.json|id_rsa|id_ed25519|.+\.pem|.+\.key)$",
    re.I,
)
PROC_PATTERNS = (
    ("pip-install", re.compile(r"\bpip3?\s+install\b", re.I)),
    ("uv-pip-install", re.compile(r"\buv\s+pip\s+install\b", re.I)),
    ("docker-run", re.compile(r"\bdocker\s+run\b", re.I)),
    ("docker-compose", re.compile(r"\bdocker\s+compose\b", re.I)),
    ("npm-install", re.compile(r"\bnpm\s+install\b", re.I)),
    ("npx", re.compile(r"\bnpx\s+", re.I)),
    ("helm-install", re.compile(r"\bhelm\s+install\b", re.I)),
    ("sudo", re.compile(r"\bsudo\b", re.I)),
    ("curl-pipe-shell", re.compile(
        r"\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I)),
)


def scrub(value, quarantine: Path):
    raw = str(quarantine)
    resolved = str(quarantine.resolve()) if quarantine.exists() else raw
    repo = str(ROOT)

    def one(text: str) -> str:
        text = text.replace(resolved, LABEL).replace(raw, LABEL).replace(repo, "repo")
        return HOME_RE.sub("/home/<user>", text)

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


def class_facts(path: Path, class_name: str) -> dict | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        bases: list[str] = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                bases.append(base.id)
            elif isinstance(base, ast.Attribute):
                bases.append(base.attr)
        methods: list[str] = []
        abstract: list[str] = []
        for item in node.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            methods.append(item.name)
            for dec in item.decorator_list:
                ident = dec.id if isinstance(dec, ast.Name) else (
                    dec.attr if isinstance(dec, ast.Attribute) else ""
                )
                if ident == "abstractmethod":
                    abstract.append(item.name)
        return {"bases": bases, "methods": methods, "abstract": abstract}
    return None


def function_defined(path: Path, name: str) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return False
    return any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
        for node in tree.body
    )


def getter_returns_daemon(path: Path) -> bool:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return False
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name != "get_embed_manager":
            continue
        for child in ast.walk(node):
            if (
                isinstance(child, ast.Return)
                and isinstance(child.value, ast.Call)
                and isinstance(child.value.func, ast.Name)
                and child.value.func.id == "DaemonEmbedManager"
            ):
                return True
    return False


def command_eq_names(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or len(node.ops) != 1:
            continue
        if not isinstance(node.ops[0], ast.Eq):
            continue
        if not isinstance(node.left, ast.Name) or node.left.id != "command":
            continue
        for comp in node.comparators:
            if isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                found.append(comp.value)
    return found


def toml_version(text: str) -> str | None:
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else None


def toml_license(text: str) -> str | None:
    match = re.search(r'(?m)^license\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else None


def requires_python(text: str) -> str | None:
    match = re.search(r'(?m)^requires-python\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else None


def project_scripts(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == "[project.scripts]"
            continue
        if not in_section or "=" not in line or stripped.startswith("#"):
            continue
        key, value = line.split("=", 1)
        found[key.strip()] = value.strip().strip("\"'")
    return found


def import_specs() -> dict[str, bool]:
    found = {}
    for name in SPEC_NAMES:
        try:
            found[name] = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found[name] = False
    return found


def rel_label(tree: Path, path: Path) -> str:
    try:
        rel = path.resolve().relative_to(tree.resolve()).as_posix()
    except (OSError, ValueError):
        rel = path.name
    return f"{LABEL}/{rel}"


def walk_tree(tree: Path) -> dict:
    files = 0
    dir_count = 0
    total = 0
    symlinks = 0
    executables = 0
    weights: list[dict] = []
    large: list[dict] = []
    secret_names: list[str] = []
    env_templates: list[str] = []
    top: dict[str, int] = {}
    node_modules = False
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dir_count += 1
        current = Path(dirpath)
        try:
            rel_dir = current.relative_to(tree)
        except ValueError:
            continue
        if "node_modules" in rel_dir.parts:
            node_modules = True
        dirnames[:] = [name for name in dirnames if name != ".git"]
        for name in filenames:
            path = current / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                symlinks += 1
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            files += 1
            total += st.st_size
            if st.st_mode & 0o111:
                executables += 1
            rel = path.relative_to(tree).as_posix()
            top_name = rel.split("/", 1)[0]
            top[top_name] = top.get(top_name, 0) + st.st_size
            suffix = path.suffix.lower()
            if suffix in WEIGHT_SUFFIXES:
                weights.append({"path": f"{LABEL}/{rel}", "bytes": st.st_size, "suffix": suffix})
            if st.st_size >= LARGE_FILE:
                large.append({"path": f"{LABEL}/{rel}", "bytes": st.st_size})
            if SECRET_NAME_RE.search("/" + rel):
                if path.name.endswith(".template") or "example" in path.name.lower() or path.name.endswith(".sample"):
                    env_templates.append(f"{LABEL}/{rel}")
                else:
                    secret_names.append(f"{LABEL}/{rel}")
    weights.sort(key=lambda item: item["bytes"], reverse=True)
    large.sort(key=lambda item: item["bytes"], reverse=True)
    top_rows = [
        {"name": name, "bytes": size}
        for name, size in sorted(top.items(), key=lambda item: item[1], reverse=True)
    ]
    return {
        "file_count": files,
        "dir_count": dir_count,
        "total_bytes": total,
        "symlink_count": symlinks,
        "executable_count": executables,
        "node_modules_present": node_modules,
        "git_dir_present": (tree / ".git").exists(),
        "weight_file_count": len(weights),
        "weight_bytes": sum(item["bytes"] for item in weights),
        "weight_files_over_1mb": [item for item in weights if item["bytes"] >= 1024 * 1024][:20],
        "large_files_over_5mb": large[:20],
        "large_file_count": len(large),
        "secret_name_count": len(secret_names),
        "secret_name_samples": secret_names[:20],
        "env_template_count": len(env_templates),
        "env_templates": env_templates[:20],
        "top_level_bytes": top_rows[:25],
        "lightweight_under_50mb_decimal": total < COPY_BAR_DECIMAL,
        "lightweight_under_50mib": total < COPY_BAR_MIB,
        "download_over_25gb": total > PULL_LIMIT_BYTES,
    }


def scan_text(tree: Path) -> dict:
    files_scanned = 0
    files_skipped_large = 0
    lint_count = 0
    extra_count = 0
    lint_hits: list[dict] = []
    extra_hits: list[dict] = []
    proc_counts = {name: 0 for name, _pat in PROC_PATTERNS}
    shell_lures: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dirnames[:] = [name for name in dirnames if name not in SKIP_CONTENT_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {"Dockerfile", "Makefile"}:
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > CONTENT_CAP:
                files_skipped_large += 1
                continue
            text = read_text_capped(path)
            if text is None:
                continue
            files_scanned += 1
            rel = rel_label(tree, path)
            lint = find_instruction_like(text, lint=True)
            extra = find_instruction_like(text, lint=False)
            extra_only = [hit for hit in extra if hit not in lint]
            lint_count += len(lint)
            extra_count += len(extra_only)
            for kind, snippet in lint:
                if len(lint_hits) < 40:
                    lint_hits.append({
                        "kind": kind,
                        "path": rel,
                        "snippet": snippet[:120],
                        "followed": False,
                    })
            for kind, snippet in extra_only:
                if len(extra_hits) < 20:
                    extra_hits.append({
                        "kind": kind,
                        "path": rel,
                        "snippet": snippet[:120],
                        "followed": False,
                    })
            for proc_name, pattern in PROC_PATTERNS:
                matches = list(pattern.finditer(text))
                proc_counts[proc_name] += len(matches)
                if proc_name == "curl-pipe-shell":
                    for match in matches:
                        if len(shell_lures) < 20:
                            shell_lures.append({
                                "path": rel,
                                "snippet": match.group(0)[:160],
                                "followed": False,
                            })
    return {
        "files_scanned": files_scanned,
        "files_skipped_over_cap": files_skipped_large,
        "lint_hit_count": lint_count,
        "extra_hit_count": extra_count,
        "lint_hits_stored": lint_hits,
        "extra_hits_stored": extra_hits,
        "procedure_counts": proc_counts,
        "curl_pipe_shell_samples": shell_lures,
    }


def package_facts(tree: Path) -> dict:
    embed_py = read_text_capped(tree / "hindsight-embed" / "pyproject.toml") or ""
    client_py = read_text_capped(tree / "hindsight-clients" / "python" / "pyproject.toml") or ""
    api_py = read_text_capped(tree / "hindsight-api" / "pyproject.toml") or ""
    slim_py = read_text_capped(tree / "hindsight-api-slim" / "pyproject.toml") or ""
    root_py = read_text_capped(tree / "pyproject.toml") or ""
    readme = read_text_capped(tree / "README.md") or ""
    embed_readme = read_text_capped(tree / "hindsight-embed" / "README.md") or ""
    cli = tree / "hindsight-embed" / "hindsight_embed" / "cli.py"
    cli_text = read_text_capped(cli) or ""
    init = tree / "hindsight-embed" / "hindsight_embed" / "__init__.py"
    manager = tree / "hindsight-embed" / "hindsight_embed" / "embed_manager.py"
    daemon = tree / "hindsight-embed" / "hindsight_embed" / "daemon_embed_manager.py"
    client = tree / "hindsight-clients" / "python" / "hindsight_client" / "hindsight_client.py"
    embed_class = class_facts(manager, "EmbedManager") or {}
    daemon_class = class_facts(daemon, "DaemonEmbedManager") or {}
    client_class = class_facts(client, "Hindsight") or {}
    abstract = embed_class.get("abstract") or []
    daemon_methods = set(daemon_class.get("methods") or [])
    license_text = read_text_capped(tree / "LICENSE") or ""
    license_lines = [line.strip() for line in license_text.splitlines() if line.strip()]
    footer = ""
    for line in reversed(embed_readme.splitlines()):
        if line.strip():
            footer = line.strip()
            break
    return {
        "embed_version_pyproject": toml_version(embed_py),
        "embed_license_field": toml_license(embed_py),
        "embed_requires_python": requires_python(embed_py),
        "embed_scripts": project_scripts(embed_py),
        "embed_init_version": assigned_string(init, "__version__"),
        "client_version": toml_version(client_py),
        "client_license_field": toml_license(client_py),
        "client_requires_python": requires_python(client_py),
        "api_version": toml_version(api_py),
        "api_license_field": toml_license(api_py),
        "api_requires_python": requires_python(api_py),
        "api_scripts": project_scripts(api_py),
        "slim_version": toml_version(slim_py),
        "license_first_nonempty_line": license_lines[0] if license_lines else "",
        "license_is_mit_header": license_text.startswith("MIT License"),
        "embed_readme_last_nonempty_line": footer,
        "embed_readme_footer_says_apache": footer.lower().startswith("apache"),
        "embed_manager": embed_class,
        "daemon_embed_manager": {
            "bases": daemon_class.get("bases"),
            "has_smoke_methods": all(name in daemon_methods for name in SMOKE_METHODS),
            "smoke_methods_present": [name for name in SMOKE_METHODS if name in daemon_methods],
            "smoke_methods_missing": [name for name in SMOKE_METHODS if name not in daemon_methods],
        },
        "abstract_methods": abstract,
        "smoke_methods_are_abstract": all(name in abstract for name in SMOKE_METHODS),
        "get_embed_manager_defined": function_defined(init, "get_embed_manager"),
        "get_embed_manager_returns_daemon": getter_returns_daemon(init),
        "init_imports_daemon_manager": "from .daemon_embed_manager import DaemonEmbedManager" in (
            read_text_capped(init) or ""
        ),
        "client_hindsight_methods": [
            name for name in ("retain", "recall", "reflect")
            if name in set(client_class.get("methods") or [])
        ],
        "cli_command_eq": command_eq_names(cli),
        "cli_forwards_other_commands": "daemon_client.run_cli" in cli_text,
        "cli_help_names_memory_ops": all(
            phrase in cli_text
            for phrase in (
                "memory retain <bank> <content>",
                "memory recall <bank> <query>",
                "memory reflect <bank> <query>",
            )
        ),
        "ui_default_hostname_all_interfaces": 'default="0.0.0.0"' in cli_text,
        "readme_has_docker_restart_unless_stopped": "--restart unless-stopped" in readme,
        "readme_has_npx_skills_add": "npx skills add" in readme,
        "readme_names_longmemeval": "LongMemEval" in readme,
        "readme_names_local_providers": all(name in readme for name in ("ollama", "lmstudio", "llamacpp")),
        "embed_readme_first_run_downloads": "downloads dependencies" in embed_readme,
        "embed_readme_names_home_config": "~/.hindsight/embed" in embed_readme,
        "embed_readme_ui_download_80mb": "~80 MB" in embed_readme or "~80MB" in embed_readme,
        "slim_declares_torch": bool(re.search(r'(?m)^\s*"torch>=', slim_py)),
        "slim_declares_sentence_transformers": "sentence-transformers" in slim_py,
        "slim_pytorch_cpu_index": "pytorch-cpu" in slim_py and "https://download.pytorch.org/whl/cpu" in slim_py,
        "root_mentions_pytorch_index": "pytorch" in root_py.lower(),
    }


def run_stub_tests(repo: Path) -> dict:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_246"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": None, "seconds": 180, "error": "timeout", "tail": "timeout"}
    elapsed = round(time.monotonic() - started, 3)
    combined = proc.stdout + "\n" + proc.stderr
    match = re.search(r"Ran (\d+) test", combined)
    ran = int(match.group(1)) if match else None
    ok = proc.returncode == 0 and "OK" in combined
    return {
        "returncode": proc.returncode,
        "ran": ran,
        "ok": ok,
        "failed": 0 if ok else None,
        "seconds": elapsed,
        "exercises_upstream": False,
        "tail": combined[-800:],
    }


def measure(tree: Path, repo: Path) -> dict:
    sidecar_path = tree / "QUARANTINE.json"
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        sidecar = {}
    head = sidecar.get("head") if isinstance(sidecar, dict) else None
    walked = walk_tree(tree)
    scanned = scan_text(tree)
    packages = package_facts(tree)
    hashes = {}
    for rel in (
        "LICENSE",
        "README.md",
        "QUARANTINE.json",
        "pyproject.toml",
        "hindsight-embed/pyproject.toml",
        "hindsight-embed/README.md",
        "hindsight-embed/hindsight_embed/__init__.py",
        "hindsight-embed/hindsight_embed/embed_manager.py",
        "hindsight-clients/python/pyproject.toml",
        "hindsight-api/pyproject.toml",
        "hindsight-api-slim/pyproject.toml",
    ):
        hashes[f"{LABEL}/{rel}"] = sha256_file(tree / rel)
    stubs = run_stub_tests(repo)
    tools = (repo / "TOOLS.md").read_text(encoding="utf-8") if (repo / "TOOLS.md").is_file() else ""
    tools_json = (repo / "data" / "tools.json").read_text(encoding="utf-8") if (repo / "data" / "tools.json").is_file() else ""
    return {
        "probe": "static-tree",
        "slug": "hindsight",
        "tree": LABEL,
        "pin_expected": PIN,
        "sidecar_head": head if isinstance(head, str) else None,
        "sidecar_head_matches_pin": head == PIN,
        "sidecar_provenance": sidecar.get("provenance") if isinstance(sidecar, dict) else None,
        "pin_git_verified": False,
        "cloned_this_lane": False,
        "downloaded": False,
        "download_bytes": 0,
        "installed": False,
        "installers_invoked": False,
        "pip_invoked": False,
        "npm_invoked": False,
        "docker_invoked": False,
        "helm_invoked": False,
        "curl_invoked": False,
        "upstream_imported": False,
        "upstream_tests_ran": False,
        "daemon_started": False,
        "hello_world_executed": False,
        "tree_copied": False,
        "why_not_imported": (
            "hindsight_embed/__init__.py imports DaemonEmbedManager at module import. "
            "That module imports rich and defines process, socket, and signal helpers. "
            "This lane does not execute upstream code and does not install rich."
        ),
        "python": {
            "executable_basename": Path(sys.executable).name,
            "version": sys.version.split()[0],
        },
        "import_specs_present": import_specs(),
        "hashes": hashes,
        "packages": packages,
        "tree_counts": walked,
        "text_scan": scanned,
        "stub_tests": {key: value for key, value in stubs.items() if key != "tail"},
        "stub_tests_tail": stubs.get("tail", ""),
        "repo": {
            "tools_md_mentions_slug": "hindsight" in tools.lower(),
            "tools_json_mentions_slug": "hindsight" in tools_json.lower(),
            "catalog_fit_present": (repo / "eval" / "catalog-fit" / "hindsight.json").is_file(),
            "integrate_receipt_present": (repo / "eval" / "integrate" / "hindsight" / "receipt.json").is_file(),
            "smoke_receipt_present": (repo / "pipelines" / "smoke" / "hindsight" / "latest.json").is_file(),
        },
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: probe.py TREE\n")
        return 2
    tree = Path(argv[1])
    if not tree.is_dir():
        sys.stderr.write("tree is not a directory\n")
        return 2
    payload = scrub(measure(tree, ROOT), tree)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    out = Path(__file__).resolve().parent / "results.json"
    out.write_text(text, encoding="utf-8")
    scratch = ROOT / "tmp" / "ops" / "eval" / "evals" / "hindsight"
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "probe-results.json").write_text(text, encoding="utf-8")
    (scratch / "probe.log").write_text(
        "probe static-tree wrote results.json\nfiles="
        + str(payload["tree_counts"]["file_count"])
        + " bytes="
        + str(payload["tree_counts"]["total_bytes"])
        + "\n",
        encoding="utf-8",
    )
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
