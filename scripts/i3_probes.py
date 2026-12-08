#!/usr/bin/env python3
"""Cheap offline probes for I3 tools whose registry command was `none`.

One subcommand per slug. Stdlib only. Each probe is read-only: it does not
start, stop, or restart a process, and it does not call a model.

DOLIOS_TOOL_CACHE replaces ~/.cache/dolios. Other DOLIOS_* / tool variables replace
one binary or path so tests can point at a fixture. A missing binary or a
dead loopback service exits 1. Installed-but-unused is a pass for
opencode-mem, headson, llama-cpp-ngram-mod, and sponsio.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path


def _cache() -> Path:
    raw = os.environ.get("DOLIOS_TOOL_CACHE", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".cache" / "dolios"


def _short(stdout: str, stderr: str) -> str:
    lines = [line.strip() for line in f"{stdout}\n{stderr}".splitlines() if line.strip()]
    for line in lines:
        lowered = line.lower()
        if "version" in lowered or line[:1].isdigit():
            return line[:120]
    return lines[0][:120] if lines else "ok"


def _run(argv: list[str], timeout: int = 8, env: dict | None = None) -> tuple[int, str]:
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as exc:
        return 127, str(exc)
    detail = _short(result.stdout or "", result.stderr or "")
    if result.returncode == 0:
        return 0, detail
    return result.returncode, detail or f"exit {result.returncode}"


def _temp_env(extra: dict | None = None) -> tuple[dict, str]:
    home = tempfile.mkdtemp(prefix="dolios-i3-probe-")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": home,
        "LANG": "C.UTF-8",
        "TMPDIR": home,
    }
    if extra:
        env.update(extra)
    return env, home


def _version_bin(path: str, missing: str) -> tuple[int, str]:
    if not path or not os.access(path, os.X_OK):
        return 1, missing
    env, home = _temp_env()
    try:
        return _run([path, "--version"], env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def _docker_bin() -> str:
    return os.environ.get("DOLIOS_DOCKER_BIN") or "docker"


def _docker_state(name: str) -> tuple[int, str]:
    """docker inspect only. Never docker start, stop, or compose."""
    try:
        result = subprocess.run(
            [_docker_bin(), "inspect", "--format", "{{.State.Status}}", name],
            capture_output=True,
            text=True,
            timeout=8,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as exc:
        return 1, f"docker-cli error: {exc}"
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip() or f"docker inspect {name} failed"
        return 1, f"docker-cli error: {err[:160]}"
    status = (result.stdout or "").strip()
    if status == "running":
        return 0, f"{name} running"
    return 1, f"{name} not running"


def _docker_exec(name: str, argv: list[str]) -> tuple[int, str]:
    """Read-only docker exec as the default user. No -u and no --user."""
    try:
        result = subprocess.run(
            [_docker_bin(), "exec", name, *argv],
            capture_output=True,
            text=True,
            timeout=8,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as exc:
        return 1, f"docker-cli error: {exc}"
    text = f"{result.stdout or ''}\n{result.stderr or ''}"
    if result.returncode == 0:
        return 0, _short(result.stdout or "", result.stderr or "")
    lowered = text.lower()
    if result.returncode == 127 or "executable file not found" in lowered or "not found" in lowered:
        binary_name = argv[0].rsplit("/", 1)[-1] if argv else "binary"
        return 1, f"{binary_name} binary missing"
    if "not running" in lowered or result.returncode != 0 and "no such" in lowered:
        return 1, f"docker-cli error: {text.strip()[:160]}"
    err = text.strip() or f"exit {result.returncode}"
    return result.returncode or 1, err[:160]


def _get_loopback(url: str, label: str) -> tuple[int, str]:
    """HTTP GET on an already-running loopback endpoint. No redirects, no model call."""
    import urllib.parse

    parts = urllib.parse.urlparse(url)
    if parts.scheme not in {"http", "https"} or parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return 1, f"{label} probe refuses a non-loopback URL"

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, method="GET")
    try:
        with opener.open(request, timeout=5) as response:
            status = int(response.getcode())
    except (urllib.error.URLError, TimeoutError, OSError):
        return 1, f"{label} unreachable"
    if status != 200:
        return 1, f"{label} HTTP {status}"
    return 0, f"GET {label} HTTP 200"


def _cage_exec_version(candidates: list[str], missing: str) -> tuple[int, str]:
    """Inspect the cage container, then --version as the default user."""
    name = os.environ.get("DOLIOS_CAGE_AGENT") or "agent-cage-agent"
    code, detail = _docker_state(name)
    if code != 0:
        return code, detail
    last = missing
    for path in candidates:
        code, detail = _docker_exec(name, [path, "--version"])
        if code == 0:
            return 0, detail
        if "binary missing" in detail:
            last = detail
            continue
        return code, detail
    return 1, last


def agent_cage_pnnl() -> tuple[int, str]:
    """docker inspect only. Never docker start."""
    name = os.environ.get("DOLIOS_CAGE_AGENT") or "agent-cage-agent"
    return _docker_state(name)


def bumblebee() -> tuple[int, str]:
    path = os.environ.get("DOLIOS_BUMBLEBEE_BIN") or str(_cache() / "tools" / "bumblebee" / "bumblebee")
    return _version_bin(path, "bumblebee binary missing")


def destructive_command_guard() -> tuple[int, str]:
    path = os.environ.get("DOLIOS_DCG_BIN") or str(
        _cache() / "tools" / "destructive-command-guard" / "unpack" / "dcg"
    )
    return _version_bin(path, "dcg binary missing")


def headson() -> tuple[int, str]:
    path = os.environ.get("HSON_BIN") or str(_cache() / "tools" / "headson" / "bin" / "hson")
    return _version_bin(path, "hson binary missing")


def llama_cpp_ngram_mod() -> tuple[int, str]:
    """Installed llama-cli only. Does not start a server or call a model."""
    path = os.environ.get("DOLIOS_LLAMA_BIN") or shutil.which("llama-cli") or "/usr/bin/llama-cli"
    code, detail = _version_bin(path, "llama-cli missing")
    if code == 0:
        return 0, detail if "version" in detail.lower() else "llama-cli ok"
    return code, detail


def neatroots() -> tuple[int, str]:
    if os.environ.get("NEATROOTS_NODE"):
        node = os.environ["NEATROOTS_NODE"]
    else:
        cached = _cache() / "tools" / "neatroots" / "node" / "bin" / "node"
        node = str(cached) if os.access(cached, os.X_OK) else (shutil.which("node") or "")
    if os.environ.get("NEATROOTS_APP"):
        cli = str(Path(os.environ["NEATROOTS_APP"]) / "neatroots" / "dist" / "cli.js")
    else:
        cli = str(_cache() / "tools" / "neatroots" / "app" / "neatroots" / "dist" / "cli.js")
    if not node or not os.access(node, os.X_OK) or not os.path.isfile(cli):
        return 1, "neatroots binary missing"
    env, home = _temp_env({"NO_COLOR": "1"})
    env.pop("FORCE_COLOR", None)
    try:
        return _run([node, cli, "--version"], env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def ollama() -> tuple[int, str]:
    """GET /api/tags on loopback. Does not start the server or call a model."""
    import urllib.parse

    url = os.environ.get("DOLIOS_OLLAMA_URL") or "http://127.0.0.1:11434/api/tags"
    parts = urllib.parse.urlparse(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost"):
        return 1, "ollama probe refuses a non-loopback URL"

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, method="GET")
    try:
        with opener.open(request, timeout=5) as response:
            status = int(response.getcode())
            # /api/tags lists every local model. A 4 KiB cut is not valid JSON.
            raw = response.read(1_000_001)
    except (urllib.error.URLError, TimeoutError, OSError):
        return 1, "ollama /api/tags unreachable"
    if status != 200:
        return 1, f"ollama /api/tags HTTP {status}"
    if len(raw) > 1_000_000:
        return 1, "ollama /api/tags response too large"
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return 1, "ollama /api/tags is not json"
    if not isinstance(body, dict) or "models" not in body:
        return 1, "ollama /api/tags has no models list"
    return 0, "GET /api/tags HTTP 200"


def opencode_mem() -> tuple[int, str]:
    """Package metadata plus node. Does not load the embedder or call a model."""
    raw = os.environ.get("DOLIOS_OPENCODE_MEM_PKG", "").strip()
    pkg = Path(raw) if raw else (
        _cache() / "tools" / "opencode-mem" / "prefix" / "node_modules" / "opencode-mem" / "package.json"
    )
    node = os.environ.get("DOLIOS_NODE") or shutil.which("node") or ""
    if not pkg.is_file():
        return 1, "opencode-mem package missing"
    if not node or not os.access(node, os.X_OK):
        return 1, "node missing"
    env = os.environ.copy()
    env["DOLIOS_PROBE_PKG"] = str(pkg)
    script = (
        "const fs=require('fs');"
        "const p=JSON.parse(fs.readFileSync(process.env.DOLIOS_PROBE_PKG,'utf8'));"
        "if(!p.version) process.exit(1);"
        "process.stdout.write(String(p.version));"
    )
    return _run([node, "-e", script], env=env)


def project_process_bootstrap() -> tuple[int, str]:
    raw = os.environ.get("DOLIOS_PROJECT_PROCESS", "").strip()
    root = Path(raw) if raw else Path("bootstrap/project-process")
    manifest = root / "manifest.json"
    init = root / "init.sh"
    if not manifest.is_file() or not init.is_file():
        return 1, "project-process bootstrap missing"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 1, "project-process manifest is not json"
    if not isinstance(data, dict) or data.get("name") != "project-process-bootstrap":
        return 1, "project-process manifest name mismatch"
    return _run(["bash", "-n", str(init)])


def sandlock() -> tuple[int, str]:
    path = os.environ.get("DOLIOS_SANDLOCK_BIN") or os.environ.get("SANDLOCK_BIN") or str(
        _cache() / "tools" / "sandlock" / "unpack" / "sandlock"
    )
    return _version_bin(path, "sandlock binary missing")


def skillspector() -> tuple[int, str]:
    """DOLIOS_SKILLSPECTOR_BIN wins and does not fall through."""
    chosen = os.environ.get("DOLIOS_SKILLSPECTOR_BIN")
    if chosen is not None:
        path = chosen
    else:
        path = shutil.which("skillspector") or str(_cache() / "bin" / "skillspector")
    return _version_bin(path, "skillspector binary missing")


def sponsio() -> tuple[int, str]:
    path = os.environ.get("DOLIOS_SPONSIO_BIN") or str(_cache() / "tools" / "sponsio" / "venv" / "bin" / "sponsio")
    if not os.access(path, os.X_OK):
        return 1, "sponsio binary missing"
    env, home = _temp_env({"SPONSIO_NO_AUTO_PUSH": "1"})
    try:
        return _run([path, "--version"], env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def hiroute() -> tuple[int, str]:
    """Binary --version path plus `routing list`. Does not install or start anything."""
    override = os.environ.get("DOLIOS_HIROUTE_BIN") or os.environ.get("HIROUTE_BIN")
    if override:
        path = override
    else:
        path = str(Path.home() / ".cache" / "dolios" / "tools" / "hiroute" / "home" / ".local" / "bin" / "hiroute")
    if not path or not os.access(path, os.X_OK):
        return 1, "hiroute binary missing"
    env, home = _temp_env()
    try:
        return _run([path, "routing", "list", "--output", "json"], env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def litellm() -> tuple[int, str]:
    """docker inspect of an already-running proxy plus a loopback GET. No model call and no start."""
    name = os.environ.get("DOLIOS_LITELLM_CONTAINER") or "litellm"
    code, detail = _docker_state(name)
    if code != 0:
        return code, detail
    url = os.environ.get("DOLIOS_LITELLM_URL") or "http://127.0.0.1:4000/health/liveliness"
    return _get_loopback(url, "litellm")


def repowise() -> tuple[int, str]:
    override = os.environ.get("DOLIOS_REPOWISE_BIN")
    if override:
        candidates = [override]
    else:
        candidates = ["repowise", "/workspace/.venvs/repowise-smoke/bin/repowise"]
    return _cage_exec_version(candidates, "repowise binary missing")


def codebase_memory_mcp() -> tuple[int, str]:
    override = os.environ.get("DOLIOS_CODEBASE_MEMORY_BIN")
    if override:
        candidates = [override]
    else:
        candidates = ["codebase-memory-mcp", "/home/agent/.local/bin/codebase-memory-mcp"]
    return _cage_exec_version(candidates, "codebase-memory-mcp binary missing")


def write_guard_mcp() -> tuple[int, str]:
    """Cage container running, plus the host package file. Does not stage an in-cage copy."""
    name = os.environ.get("DOLIOS_CAGE_AGENT") or "agent-cage-agent"
    code, detail = _docker_state(name)
    if code != 0:
        return code, detail
    raw = os.environ.get("DOLIOS_WRITE_GUARD_FILE", "").strip()
    path = Path(raw) if raw else Path("harness/write-guard-mcp/pyproject.toml")
    if not path.is_file():
        return 1, "write-guard file missing"
    return 0, f"{name} running; {path.name} present"


def taste_skill() -> tuple[int, str]:
    """Run the pinned lint on one page. Exit 0 or 1 means the linter ran."""
    cache = Path(os.environ["TASTE_SKILL_CACHE"]) if os.environ.get("TASTE_SKILL_CACHE") else (
        _cache() / "tools" / "taste-skill"
    )
    lint = cache / "src" / "skills" / "taste-skill" / "scripts" / "lint.mjs"
    if os.environ.get("TASTE_SKILL_NODE"):
        node = os.environ["TASTE_SKILL_NODE"]
    else:
        node = shutil.which("node") or ""
    page = os.environ.get("TASTE_SKILL_PAGE") or "gui/operator/frontend/index.html"
    if not node or not os.access(node, os.X_OK) or not lint.is_file():
        return 1, "pinned cache binary missing"
    if not Path(page).is_file():
        return 1, f"fixture missing: {page}"
    env, home = _temp_env({"NO_COLOR": "1"})
    try:
        code, detail = _run([node, str(lint), page, "--app", "--json"], timeout=8, env=env)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    if code in (0, 1):
        return 0, f"taste-skill lint exit {code}"
    return code, detail or "taste-skill lint failed"


PROBES = {
    "agent-cage-pnnl": agent_cage_pnnl,
    "bumblebee": bumblebee,
    "codebase-memory-mcp": codebase_memory_mcp,
    "destructive-command-guard": destructive_command_guard,
    "headson": headson,
    "hiroute": hiroute,
    "litellm": litellm,
    "llama-cpp-ngram-mod": llama_cpp_ngram_mod,
    "neatroots": neatroots,
    "ollama": ollama,
    "opencode-mem": opencode_mem,
    "project-process-bootstrap": project_process_bootstrap,
    "repowise": repowise,
    "sandlock": sandlock,
    "skillspector": skillspector,
    "sponsio": sponsio,
    "taste-skill": taste_skill,
    "write-guard-mcp": write_guard_mcp,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One cheap offline I3 probe.")
    parser.add_argument("tool", choices=sorted(PROBES))
    args = parser.parse_args(argv)
    code, detail = PROBES[args.tool]()
    if code == 0:
        sys.stdout.write(detail + "\n")
        return 0
    sys.stderr.write(detail + "\n")
    return code if code else 1


if __name__ == "__main__":
    raise SystemExit(main())
