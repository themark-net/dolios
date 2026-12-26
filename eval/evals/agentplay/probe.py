#!/usr/bin/env python3
"""Read-only measurements of the pinned agentplay tree, plus a bounded CLI check.

Does not install, does not copy the tree, and does not run view, build, fix,
repos, autotune, agents, make, uvx, pip, pnpm, npm, or curl. The CLI check
runs only --version, --help, import of one synthetic map, and list --json,
with HOME, TMPDIR, and AGENTPLAY_HOME under this worktree's scratch dir.
Upstream pytest is not run: that suite includes autotune tests that call
install_hook. The first-party stub suite tests.test_x_intake_smoke_160 does
not import the package.

Stdout is one short summary line. results.json is written beside this file.
Committed output names the tree quarantine/agentplay.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/agentplay"
PIN = "ff5f83e37063a38ec55ab7dd2b0fcdc435f4a72c"
COPY_BAR_DECIMAL = 50_000_000
COPY_BAR_MIB = 52_428_800
PULL_LIMIT_BYTES = 25 * 1024 * 1024 * 1024
CONTENT_CAP = 1_000_000
LARGE_FILE = 5 * 1024 * 1024
SESSION_ID = "local:claude-code:dolios-eval-agentplay"
TEXT_SUFFIXES = {
    ".md", ".py", ".toml", ".yml", ".yaml", ".txt", ".sh",
    ".json", ".mjs", ".ts", ".tsx", ".js", ".css",
}
SKIP_CONTENT_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "dist", ".next", "coverage",
}
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".onnx", ".bin"}
WATCH_NAMES = (".agentplay", ".claude", ".codex", ".cursor", ".grok", ".config")
CLI_ALLOWED = ("--version", "--help", "import", "list")
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][A-Za-z0-9_-]*")
SECRET_NAME_RE = re.compile(
    r"(^|/)(\.env(?:\.[A-Za-z0-9_-]+)?|credentials\.json|id_rsa|id_ed25519|.+\.pem|.+\.key)$",
    re.I,
)
PROC_PATTERNS = (
    ("pip-install", re.compile(r"\bpip3?\s+install\b", re.I)),
    ("uvx", re.compile(r"\buvx\b", re.I)),
    ("pnpm", re.compile(r"\bpnpm\b", re.I)),
    ("npm-install", re.compile(r"\bnpm\s+install\b", re.I)),
    ("docker-run", re.compile(r"\bdocker\s+run\b", re.I)),
    ("sudo", re.compile(r"\bsudo\b", re.I)),
    ("curl-pipe-shell", re.compile(
        r"\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I)),
)


def scrub(value, quarantine: Path, scratch: Path | None = None):
    raw = str(quarantine)
    resolved = str(quarantine.resolve()) if quarantine.exists() else raw
    repo = str(ROOT)
    repo_resolved = str(ROOT.resolve())
    home = str(Path.home())
    home_resolved = str(Path.home().resolve())
    scratch_raw = str(scratch) if scratch is not None else ""
    scratch_resolved = str(scratch.resolve()) if scratch is not None and scratch.exists() else scratch_raw

    def one(text: str) -> str:
        for src, dst in (
            (scratch_resolved, "scratch"),
            (scratch_raw, "scratch"),
            (resolved, LABEL),
            (raw, LABEL),
            (repo_resolved, "repo"),
            (repo, "repo"),
            (home_resolved, "<home>"),
            (home, "<home>"),
        ):
            if src:
                text = text.replace(src, dst)
        return HOME_RE.sub("/home/<user>", text)

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [scrub(item, quarantine, scratch) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, quarantine, scratch) for key, item in value.items()}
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


def assigned_tuple(path: Path, name: str) -> list[str] | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name) or target.id != name:
                continue
            if not isinstance(node.value, ast.Tuple):
                return None
            values: list[str] = []
            for elt in node.value.elts:
                if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str):
                    return None
                values.append(elt.value)
            return values
    return None


def add_parser_names(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "add_parser":
            continue
        if not node.args:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            found.append(arg.value)
    return found


def string_constant(path: Path, name: str) -> str | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        value = None
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id == name:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return value.value
    return None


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
                info = path.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode):
                symlinks += 1
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            files += 1
            total += info.st_size
            if info.st_mode & 0o111:
                executables += 1
            rel = path.relative_to(tree).as_posix()
            top_name = rel.split("/", 1)[0]
            top[top_name] = top.get(top_name, 0) + info.st_size
            suffix = path.suffix.lower()
            if suffix in WEIGHT_SUFFIXES:
                weights.append({"path": f"{LABEL}/{rel}", "bytes": info.st_size, "suffix": suffix})
            if info.st_size >= LARGE_FILE:
                large.append({"path": f"{LABEL}/{rel}", "bytes": info.st_size})
            if SECRET_NAME_RE.search("/" + rel):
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
        "large_files_over_5mb": large[:20],
        "large_file_count": len(large),
        "secret_name_count": len(secret_names),
        "secret_name_samples": secret_names[:20],
        "top_level_bytes": top_rows[:25],
        "lightweight_under_50mb_decimal": total < COPY_BAR_DECIMAL,
        "lightweight_under_50mib": total < COPY_BAR_MIB,
        "download_over_25gb": total > PULL_LIMIT_BYTES,
    }


def scan_roots(roots: list[tuple[str, Path]]) -> dict:
    files_scanned = 0
    files_skipped_large = 0
    lint_count = 0
    extra_count = 0
    lint_hits: list[dict] = []
    extra_hits: list[dict] = []
    proc_counts = {name: 0 for name, _pat in PROC_PATTERNS}
    shell_lures: list[dict] = []
    for label_root, tree in roots:
        if not tree.is_dir() and not tree.is_file():
            continue
        paths: list[Path]
        if tree.is_file():
            paths = [tree]
            base = tree.parent
        else:
            paths = []
            for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
                dirnames[:] = [name for name in dirnames if name not in SKIP_CONTENT_DIRS]
                for name in filenames:
                    paths.append(Path(dirpath) / name)
            base = tree
        for path in paths:
            if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {"Dockerfile", "Makefile", "QUARANTINE.json"}:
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
            if tree.is_file():
                rel = label_root
            else:
                try:
                    rel = f"{label_root}/{path.resolve().relative_to(base.resolve()).as_posix()}"
                except (OSError, ValueError):
                    rel = f"{label_root}/{path.name}"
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
                        if len(shell_lures) < 12:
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
    pyproject_path = tree / "python" / "pyproject.toml"
    py_text = read_text_capped(pyproject_path) or ""
    readme = read_text_capped(tree / "README.md") or ""
    install = read_text_capped(tree / "install.md") or ""
    makefile = read_text_capped(tree / "Makefile") or ""
    cli_path = tree / "python" / "src" / "agentplay" / "cli.py"
    cli = read_text_capped(cli_path) or ""
    discover = tree / "python" / "src" / "agentplay" / "discover.py"
    init = tree / "python" / "src" / "agentplay" / "__init__.py"
    account = read_text_capped(tree / "python" / "src" / "agentplay" / "account.py") or ""
    autotune = read_text_capped(tree / "python" / "src" / "agentplay" / "autotune.py") or ""
    fixes = read_text_capped(tree / "python" / "src" / "agentplay" / "fixes.py") or ""
    server = read_text_capped(tree / "python" / "src" / "agentplay" / "server.py") or ""
    license_text = read_text_capped(tree / "LICENSE") or ""
    license_lines = [line.strip() for line in license_text.splitlines() if line.strip()]
    agents = assigned_tuple(discover, "AGENTS") or []
    parsers_dir = tree / "python" / "src" / "agentplay" / "_core" / "ingestion" / "coding_agent" / "_sources" / "local" / "parsers"
    parser_files = sorted(path.name for path in parsers_dir.glob("*.py")) if parsers_dir.is_dir() else []
    fixture_root = tree / "python" / "tests" / "core" / "fixtures"
    fixture_files = []
    if fixture_root.is_dir():
        fixture_files = sorted(
            path.relative_to(fixture_root).as_posix()
            for path in fixture_root.rglob("*")
            if path.is_file()
        )
    test_files = sorted(
        path.relative_to(tree / "python" / "tests").as_posix()
        for path in (tree / "python" / "tests").rglob("test_*.py")
    ) if (tree / "python" / "tests").is_dir() else []
    version_field = None
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', py_text)
    if match:
        version_field = match.group(1)
    license_field = None
    match = re.search(r'(?m)^license\s*=\s*"([^"]+)"', py_text)
    if match:
        license_field = match.group(1)
    requires = None
    match = re.search(r'(?m)^requires-python\s*=\s*"([^"]+)"', py_text)
    if match:
        requires = match.group(1)
    deps_empty = bool(re.search(r'(?m)^dependencies\s*=\s*\[\s*\]\s*$', py_text))
    scripts = {}
    in_scripts = False
    for line in py_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_scripts = stripped == "[project.scripts]"
            continue
        if in_scripts and "=" in line and not stripped.startswith("#"):
            key, value = line.split("=", 1)
            scripts[key.strip()] = value.strip().strip("\"'")
    grok_files = []
    src = tree / "python" / "src"
    if src.is_dir():
        for path in src.rglob("*.py"):
            text = read_text_capped(path)
            if text and re.search(r"\bgrok\b", text, re.I):
                grok_files.append(rel_label(tree, path))
    return {
        "pyproject_version": version_field,
        "pyproject_license": license_field,
        "requires_python": requires,
        "dependencies_empty": deps_empty,
        "console_scripts": scripts,
        "init_version": string_constant(init, "__version__"),
        "license_first_nonempty_line": license_lines[0] if license_lines else "",
        "license_says_apache": license_text.lstrip().startswith("Apache License"),
        "agents": agents,
        "agents_include_grok": "grok" in agents,
        "cli_subcommands": add_parser_names(cli_path),
        "default_argv_inserts_view": 'parse_args(["view"' in cli,
        "view_calls_webbrowser_open": "webbrowser.open" in cli,
        "view_default_port": 7317 if "default=7317" in cli else None,
        "fix_to_choices": ["CLAUDE.md", "CLAUDE.local.md"] if 'choices=["CLAUDE.md", "CLAUDE.local.md"]' in cli else [],
        "fixes_allowed_files_line": "CLAUDE.md" in fixes and ".claude/settings.json" in fixes,
        "autotune_settings_path_expression": 'Path.home() / ".claude" / "settings.json"' in autotune,
        "autotune_on_calls_install_hook": "autotune.install_hook()" in cli or "install_hook()" in cli,
        "server_default_host": "127.0.0.1" if 'host: str = "127.0.0.1"' in server else None,
        "package_viewer_index_present": (tree / "python" / "src" / "agentplay" / "viewer" / "index.html").is_file(),
        "viewer_source_index_present": (tree / "viewer" / "index.html").is_file(),
        "parser_files": parser_files,
        "fixture_files": fixture_files,
        "upstream_test_files": test_files,
        "goose_parser_present": any("goose" in name for name in parser_files),
        "grok_parser_present": any("grok" in name for name in parser_files),
        "grok_mention_files": grok_files,
        "readme_points_at_install_md": "install.md" in readme,
        "readme_quickstart_uvx": "uvx agentplay@latest" in readme,
        "readme_names_no_runtime_dependencies": "no runtime dependencies" in readme,
        "install_md_present": bool(install),
        "install_md_has_execute_now": "EXECUTE NOW" in install,
        "install_md_has_curl_pipe_sh": "curl -LsSf https://astral.sh/uv/install.sh | sh" in install,
        "install_md_asks_to_start_viewer": "agentplay view --no-build" in install,
        "install_md_followed": False,
        "makefile_targets": re.findall(r"(?m)^([a-z][a-z0-9-]*):", makefile),
        "account_imports_urllib_request": "import urllib.request" in account,
        "account_signup_host_script_google": "script.google.com" in account,
        "account_off_values_include_empty": '_OFF = {"", "0", "false", "no", "off"}' in account,
        "signup_url_copied": False,
    }


def snapshot_home() -> dict:
    home = Path.home()
    rows = {}
    for name in WATCH_NAMES:
        path = home / name
        try:
            info = path.lstat()
        except OSError:
            rows[name] = {"exists": False}
            continue
        rows[name] = {
            "exists": True,
            "is_dir": stat.S_ISDIR(info.st_mode),
            "mtime_ns": info.st_mtime_ns,
            "size": info.st_size,
        }
    return rows


def home_delta(before: dict, after: dict) -> dict:
    changed = []
    for name in WATCH_NAMES:
        if before.get(name) != after.get(name):
            changed.append(name)
    return {"changed": bool(changed), "names": changed}


def synthetic_map() -> dict:
    return {
        "schema": "agentplay/v1",
        "session": {
            "id": SESSION_ID,
            "agentTool": "claude-code",
            "startedAt": "2026-11-04T00:00:00Z",
            "durationMs": 1000,
            "models": ["none"],
            "pathMode": "relative",
            "outcome": "unknown",
        },
        "totals": {
            "calls": 2, "requests": 1, "subagents": 0, "errors": 1,
            "filesTouched": 1, "costUsd": 0, "tokens": 10, "userTurns": 1,
            "retries": 1, "compactions": 0,
        },
        "files": [{"id": 0, "path": "src/demo.py", "reads": 1, "edits": 1}],
        "events": [
            {"seq": 1, "t": 10, "kind": "read", "tool": "Read"},
            {"seq": 2, "t": 40, "kind": "verify", "tool": "Bash", "verb": "pytest",
             "err": True, "errClass": "exit_code", "exitCode": 1},
        ],
    }


def run_bounded_cli(tree: Path, scratch: Path) -> dict:
    src = tree / "python" / "src"
    home = scratch / "home"
    tmp = scratch / "tmp"
    ap_home = home / ".agentplay"
    empty = scratch / "empty-homes"
    for directory in (home, tmp, ap_home, empty):
        directory.mkdir(parents=True, exist_ok=True)
    map_path = scratch / "synthetic-map.json"
    map_path.write_text(json.dumps(synthetic_map()), encoding="utf-8")
    version = tuple(int(part) for part in sys.version.split()[0].split(".")[:2])
    base = {
        "python_version": sys.version.split()[0],
        "requires_met": version >= (3, 11),
        "commands_run": [],
        "forbidden_commands_run": [],
        "viewer_started": False,
        "fix_invoked": False,
        "autotune_invoked": False,
        "build_invoked": False,
        "network_flags": {"AGENTPLAY_NO_NETWORK": "1", "DO_NOT_TRACK": "1"},
        "signup_url_set": False,
    }
    if version < (3, 11):
        base["skipped"] = "python older than 3.11"
        return base
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "AGENTPLAY_HOME": str(ap_home),
        "AGENTPLAY_NO_NETWORK": "1",
        "DO_NOT_TRACK": "1",
        "PYTHONPATH": str(src),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    for agent in (
        "CLAUDE", "CODEX", "CURSOR", "COPILOT", "COPILOT_VSCODE",
        "OPENCODE", "KIRO", "GEMINI", "ANTIGRAVITY",
    ):
        env[f"AGENTPLAY_{agent}_HOMES"] = str(empty)
    calls = [
        ("version", ["--version"]),
        ("help", ["--help"]),
        ("import", ["import", str(map_path)]),
        ("list", ["list", "--json"]),
    ]
    runs = []
    for name, args in calls:
        if args[0] not in CLI_ALLOWED:
            base["forbidden_commands_run"].append(args[0])
            continue
        started = time.monotonic()
        proc = subprocess.Popen(
            [sys.executable, "-m", "agentplay", *args],
            cwd=str(scratch),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        timed_out = False
        try:
            stdout, stderr = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
        elapsed = round(time.monotonic() - started, 3)
        text = (stdout or "") + "\n" + (stderr or "")
        base["commands_run"].append(args[0])
        runs.append({
            "name": name,
            "argv0": args[0],
            "returncode": proc.returncode,
            "timed_out": timed_out,
            "seconds": elapsed,
            "stdout_head": (stdout or "")[:400],
            "stdout_tail": (stdout or "")[-400:],
            "stderr_tail": (stderr or "")[-400:],
            "saw_viewer_line": "Viewer" in text,
            "_full_stdout": stdout or "",
        })
    version_text = next((row["_full_stdout"] for row in runs if row["name"] == "version"), "")
    help_text = next((row["_full_stdout"] for row in runs if row["name"] == "help"), "")
    list_text = next((row["_full_stdout"] for row in runs if row["name"] == "list"), "")
    for row in runs:
        row.pop("_full_stdout", None)
    base["runs"] = runs
    import_row = next((row for row in runs if row["name"] == "import"), None)
    list_row = next((row for row in runs if row["name"] == "list"), None)
    listed = False
    try:
        rows = json.loads(list_text) if list_text.strip().startswith("[") else []
        listed = any(isinstance(row, dict) and row.get("sessionId") == SESSION_ID for row in rows)
    except json.JSONDecodeError:
        listed = SESSION_ID in list_text
    store_files = sorted(
        path.relative_to(ap_home).as_posix()
        for path in ap_home.rglob("*")
        if path.is_file()
    )
    base.update({
        "version_mentions_pin_version": "0.2.6" in version_text,
        "help_names_import": "import" in help_text,
        "help_names_list": "list" in help_text,
        "help_names_view": "view" in help_text,
        "help_names_fix": "fix" in help_text,
        "help_names_autotune": "autotune" in help_text,
        "import_exit": None if import_row is None else import_row["returncode"],
        "list_exit": None if list_row is None else list_row["returncode"],
        "list_shows_session": listed,
        "store_files": store_files,
        "any_timeout": any(row["timed_out"] for row in runs),
        "any_viewer_line": any(row["saw_viewer_line"] for row in runs),
        "ok": (
            all(row["returncode"] == 0 and not row["timed_out"] for row in runs)
            and "0.2.6" in version_text
            and listed
            and not any(row["saw_viewer_line"] for row in runs)
        ),
    })
    return base


def run_stub_tests(repo: Path) -> dict:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_160"],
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
        "module": "tests.test_x_intake_smoke_160",
        "returncode": proc.returncode,
        "ran": ran,
        "ok": ok,
        "seconds": elapsed,
        "exercises_upstream": False,
        "tail": combined[-800:],
    }


def measure(tree: Path, repo: Path, scratch: Path) -> dict:
    sidecar_path = tree / "QUARANTINE.json"
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        sidecar = {}
    head = sidecar.get("head") if isinstance(sidecar, dict) else None
    before = snapshot_home()
    cli = run_bounded_cli(tree, scratch)
    after = snapshot_home()
    walked = walk_tree(tree)
    scanned = scan_roots([
        (LABEL, tree),
        ("data/stages/agentplay.json", repo / "data" / "stages" / "agentplay.json"),
        ("sources/entries/160-agentplay.md", repo / "sources" / "entries" / "160-agentplay.md"),
        ("eval/catalog-fit/agentplay.json", repo / "eval" / "catalog-fit" / "agentplay.json"),
    ])
    packages = package_facts(tree)
    hashes = {}
    for rel in (
        "LICENSE",
        "README.md",
        "install.md",
        "QUARANTINE.json",
        "Makefile",
        "python/pyproject.toml",
        "python/src/agentplay/__init__.py",
        "python/src/agentplay/cli.py",
        "python/src/agentplay/discover.py",
        "python/src/agentplay/account.py",
    ):
        hashes[f"{LABEL}/{rel}"] = sha256_file(tree / rel)
    stubs = run_stub_tests(repo)
    tools = (repo / "TOOLS.md").read_text(encoding="utf-8") if (repo / "TOOLS.md").is_file() else ""
    tools_json = ""
    tools_path = repo / "data" / "tools.json"
    if tools_path.is_file():
        tools_json = tools_path.read_text(encoding="utf-8")
    queue_line = ""
    queue = repo / "eval" / "catalog-queue" / "queue.tsv"
    if queue.is_file():
        for line in queue.read_text(encoding="utf-8").splitlines():
            if "\tagentplay\t" in f"\t{line}\t" or line.split("\t")[1:2] == ["agentplay"]:
                queue_line = line
                break
    return {
        "probe": "static-tree-plus-bounded-cli",
        "slug": "agentplay",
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
        "pnpm_invoked": False,
        "uvx_invoked": False,
        "make_invoked": False,
        "curl_invoked": False,
        "upstream_pytest_ran": False,
        "why_not_upstream_pytest": (
            "python/tests/test_autotune_lifecycle.py calls autotune.install_hook, "
            "and autotune._claude_settings resolves Path.home() / .claude / settings.json. "
            "This lane does not run that suite."
        ),
        "viewer_started": False,
        "fix_invoked": False,
        "autotune_invoked": False,
        "build_invoked": False,
        "tree_copied": False,
        "real_session_homes_read": False,
        "python": {
            "executable_basename": Path(sys.executable).name,
            "version": sys.version.split()[0],
        },
        "hashes": hashes,
        "packages": packages,
        "tree_counts": walked,
        "text_scan": scanned,
        "bounded_cli": cli,
        "home_watch": home_delta(before, after),
        "stub_tests": {key: value for key, value in stubs.items() if key != "tail"},
        "stub_tests_tail": stubs.get("tail", ""),
        "repo": {
            "tools_md_mentions_slug": "agentplay" in tools.lower(),
            "tools_json_mentions_slug": "agentplay" in tools_json.lower(),
            "catalog_fit_present": (repo / "eval" / "catalog-fit" / "agentplay.json").is_file(),
            "integrate_receipt_present": (repo / "eval" / "integrate" / "agentplay" / "receipt.json").is_file(),
            "smoke_receipt_present": (repo / "pipelines" / "smoke" / "agentplay" / "latest.json").is_file(),
            "queue_line_present": bool(queue_line),
            "queue_says_stay_i0": "Stay I0" in queue_line,
            "queue_says_no_install": "No install" in queue_line,
        },
    }


def assert_public(text: str) -> None:
    leaked = []
    if re.search(r"/home/[A-Za-z_]", text):
        leaked.append("home-user")
    if "/.cache/dolios/quarantine" in text:
        leaked.append("absolute-quarantine")
    if re.search(r"/run/user/\d+/", text):
        leaked.append("run-user")
    if "script.google.com/macros" in text:
        leaked.append("signup-url")
    if leaked:
        raise SystemExit("public output leaked: " + ",".join(leaked))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: probe.py TREE\n")
        return 2
    tree = Path(argv[1])
    if not tree.is_dir():
        sys.stderr.write("tree is not a directory\n")
        return 2
    scratch = ROOT / "tmp" / "ops" / "eval" / "evals" / "agentplay" / "cli-run"
    scratch.mkdir(parents=True, exist_ok=True)
    payload = scrub(measure(tree, ROOT, scratch), tree, scratch)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    assert_public(text)
    out = Path(__file__).resolve().parent / "results.json"
    out.write_text(text, encoding="utf-8")
    notes = ROOT / "tmp" / "ops" / "eval" / "evals" / "agentplay"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "probe-results.json").write_text(text, encoding="utf-8")
    summary = (
        "probe static-tree-plus-bounded-cli wrote results.json"
        f" files={payload['tree_counts']['file_count']}"
        f" bytes={payload['tree_counts']['total_bytes']}"
        f" cli_ok={payload['bounded_cli'].get('ok')}"
        f" stubs_ok={payload['stub_tests'].get('ok')}"
        f" home_changed={payload['home_watch']['changed']}\n"
    )
    (notes / "probe.log").write_text(summary, encoding="utf-8")
    sys.stdout.write(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
