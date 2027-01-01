#!/usr/bin/env python3
"""Run one catalog or Build lane agent in a confined rootless podman container.

Outside code is data. A lane agent reads third-party READMEs, code and web
text, so it runs as if that text were hostile:

- Container: rootless podman, --network=none, cap-drop all, no-new-privileges,
  pids and memory caps. Only the lane worktree is writable. The git common
  dir is mounted read-only. Commits go to a private object store; after the
  cage exits the driver copies new objects and only the result ref back onto
  the host. Other lanes' worktree metadata stays read-only. The quarantine
  root (scripts/quarantine_clone.py) is mounted read-only. The image has no
  /usr/bin/python3 (the interpreter is /usr/local/bin/python3). base_run
  bind-mounts a read-only shim from this cage's private dir at that path so
  PATH=/usr/bin:/bin and #!/usr/bin/env python3 run the image interpreter.
- No ~/.ssh, no SSH agent, no other checkout, no real ~/.grok.
  A throwaway GROK_HOME per run has memory off and no MCP servers. The xAI
  credential is XAI_API_KEY passed by name, or the host auth.json mounted
  read-only. It is never copied, printed or logged.
- Egress: the only route out is a driver-side CONNECT proxy on a unix socket
  that allows TLS to DOLIOS_LANE_EGRESS_ALLOW (default x.ai, grok.com). GitHub
  is not reachable, so the agent cannot push; only the driver pushes.
- Tools: --always-approve is gone. The lane gets a per-kind --tools allowlist
  of official grok tool IDs (not model display names), --allow rules using
  the documented permission prefixes (Bash, Read, Edit, Write, Grep, Glob)
  that apply only inside this sandbox, a denylist for everything else, web
  search off for eval, integrate and build lanes, no subagents, no plan
  mode. An unknown, empty, duplicate, or misspelt --tools name fails closed
  against an independent list of official IDs, not against these tuples.
  --allow Bash pre-approves every shell command only inside this cage
  (rootless podman, network=none, x.ai/grok.com egress, worktree-only
  writes); it is not host-wide yolo and must not be used if the cage is
  bypassed. todo_write has no documented --allow prefix, so under dontAsk
  it may still be refused if grok gates it.

  lane_cage.py grok --kind eval --wt WT --prompt FILE [--grok BIN] [--max-turns N]
                    [--quarantine-slug SLUG]   # mount only <root>/SLUG read-only
  lane_cage.py exec --wt WT -- CMD...      # driver checks that run lane code: no network
  lane_cage.py grok ... --print            # print the podman argv as JSON, run nothing

Exit 2 when the cage cannot start (podman or image missing): the caller parks.
Env: DOLIOS_PODMAN, DOLIOS_LANE_IMAGE, DOLIOS_LANE_EGRESS_ALLOW, DOLIOS_LANE_PERMISSION_MODE,
DOLIOS_LANE_GROK_AUTH, DOLIOS_QUARANTINE_DIR (the root; only <root>/<slug> is mounted,
read-only, and only when --quarantine-slug is given and that directory exists; the
root is resolved through symlinks and refused if it is or holds the home, ~/.ssh,
~/.grok, ~/.config or a system directory), DOLIOS_LANE_CAGE_DIR.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
import shutil
import signal
import stat
import socket
import subprocess
import sys
import tempfile
import threading
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quarantine_clone as _qc  # noqa: E402  root_refusal / SLUG_RE shared with the prefetch

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_IMAGE = "localhost/dolios-test:3.12"
TEST_IMAGE_CONTAINERFILE = REPO_ROOT / "ci" / "test-image" / "Containerfile"
IMAGE_BUILD_TIMEOUT = 600
DEFAULT_ALLOW = "x.ai,grok.com"
PROXY_PORT = 3128

# Official grok 1.0.89 --tools / --disallowed-tools IDs (user-guide
# 14-headless-mode.md). Five tools have a different display name that the
# model sees: run_terminal_cmd as run_terminal_command, task as
# spawn_subagent, get_task_output as get_command_or_subagent_output,
# wait_tasks as wait_commands_or_subagents, kill_task as
# kill_command_or_subagent. A --tools entry that is a display name "names
# no tool, so other tools stay available" and the allowlist fails open.
EDIT_TOOLS = ("read_file", "grep", "list_dir", "search_replace", "write", "todo_write",
              "hashline_read", "hashline_grep", "hashline_edit")
# Shell for eval/integrate/build is the official ID only. get_task_output,
# kill_task and task stay on the denylist (no subagents).
SHELL_TOOLS = ("run_terminal_cmd",)
READ_EDIT_TOOLS = ("read_file", "grep", "list_dir", "search_replace", "todo_write",
                   "hashline_read", "hashline_grep", "hashline_edit")
ALWAYS_DENY = ("task", "get_task_output", "wait_tasks", "kill_task", "workflow", "enter_plan_mode",
               "exit_plan_mode", "monitor", "scheduler_create", "scheduler_delete", "scheduler_list",
               "image_gen", "image_edit", "image_to_video", "reference_to_video", "ask_user_question",
               "send_feedback", "search_tool", "use_tool", "Agent", "update_goal")

# IDs that must never appear in any lane's --tools allowlist, whatever a
# tuple above says. A lane gets no subagents, no workflows, no background
# tasks, no scheduler and no web tools through --tools (supersede has no
# web tool and reads host-prefetched files). The cage refuses a lane
# whose tools overlap this set, and refuses an ALWAYS_DENY that has lost an
# entry of it (web_search and web_fetch are covered by --disable-web-search).
LANE_FORBIDDEN_TOOLS = frozenset({
    "task", "get_task_output", "wait_tasks", "kill_task", "workflow", "monitor",
    "scheduler_create", "scheduler_delete", "scheduler_list", "web_fetch", "web_search",
    "Agent", "use_tool", "search_tool",
})
FORBIDDEN_NEEDS_DENY = LANE_FORBIDDEN_TOOLS - {"web_fetch", "web_search"}

# Each lane kind names tool groups, not tool IDs. tools_for_kind resolves a
# group to the live tuple at call time, so a typo written into a tuple is
# still caught by validate_tool_constants, and a kind that is not listed
# here is refused instead of inheriting edit and shell.
KIND_GROUPS = {
    "eval": ("edit", "shell"),
    "integrate": ("edit", "shell"),
    "build": ("edit", "shell"),
    # Supersede has no web tool and reads host-prefetched files. No shell, no new files.
    "supersede": ("read_edit",),
}
WEB_KINDS = frozenset({"supersede"})


def _tool_groups() -> dict[str, tuple[str, ...]]:
    return {"edit": tuple(EDIT_TOOLS), "shell": tuple(SHELL_TOOLS), "read_edit": tuple(READ_EDIT_TOOLS)}

# Display names and daemon-route aliases must never be passed to --tools.
# They are not official IDs and must not appear in KNOWN_TOOL_IDS.
DISPLAY_TOOL_NAMES = frozenset({
    "run_terminal_command",
    "get_command_or_subagent_output",
    "kill_command_or_subagent",
    "spawn_subagent",
    "wait_commands_or_subagents",
    "Bash",
    "Execute",
    "Shell",
    "Grep",
    "Write",
    "Read",
    "Glob",
    "Edit",
})

# Official grok 1.0.89 internal IDs from user-guide 14-headless-mode.md.
# This is an independent literal, not derived from EDIT_TOOLS / SHELL_TOOLS
# / READ_EDIT_TOOLS / ALWAYS_DENY, so a typo or display name written into
# those tuples is not automatically treated as known.
KNOWN_TOOL_IDS = frozenset({
    "read_file",
    "hashline_read",
    "grep",
    "hashline_grep",
    "list_dir",
    "search_replace",
    "hashline_edit",
    "write",
    "todo_write",
    "run_terminal_cmd",
    "task",
    "get_task_output",
    "wait_tasks",
    "kill_task",
    "enter_plan_mode",
    "exit_plan_mode",
    "monitor",
    "scheduler_create",
    "scheduler_delete",
    "scheduler_list",
    "image_gen",
    "image_edit",
    "image_to_video",
    "reference_to_video",
    "ask_user_question",
    "send_feedback",
    "search_tool",
    "use_tool",
    "Agent",
    "update_goal",
    "workflow",
})
# Evidence for the literal (grok 1.0.89, 2026-12-05):
# * Every ID above except `workflow` has been on a live cage argv (--tools or
#   --disallowed-tools) in the 5:07 and 5:30 AM runs with no unknown-tool
#   warning on stderr (docs/ops handoff HANDOFF-catalog-loop-unpin-1204.md).
# * `workflow` is a shell-route tool ID that the user guide names
#   (14-headless-mode.md and 05-configuration.md); the live probe at the
#   lane-deny-execute pin shows it on a real argv with no warning.
# * `Execute` is NOT an ID: `--disallowed-tools Execute` prints
#   'names no tool, so it removes nothing'. On the daemon route it is the
#   label of a shell call that needs approval, and the model's code-cell
#   tool when workflows are on.
# * web_search, web_fetch and lsp are left out: no lane argv uses them and
#   docs/ops/GRILL-STEP.md records that they do not map on this build.
#   They stay in LANE_FORBIDDEN_TOOLS (web_*), which does not need them known.

# Only dontAsk is accepted on the argv. 'default' is the throwaway
# GROK_HOME ui fallback and is not passed through --permission-mode.
ALLOWED_PERMISSION_MODES = frozenset({"dontAsk"})

# --allow uses permission prefixes from 22-permissions-and-safety.md, not
# --tools IDs. A rule naming an unrecognized tool is skipped with a warning,
# so passing run_terminal_cmd here would not pre-approve shell. Bare Bash
# auto-approves every shell command; that is scoped to the cage only.
TOOL_ALLOW_RULES = {
    "read_file": "Read",
    "hashline_read": "Read",
    "grep": "Grep",
    "hashline_grep": "Grep",
    "list_dir": "Glob",
    "search_replace": "Edit",
    "hashline_edit": "Edit",
    "write": "Write",
    "run_terminal_cmd": "Bash",
}

GROK_HOME_CONFIG = """# Throwaway GROK_HOME for one confined lane. Nothing persists.
[memory]
enabled = false

[ui]
permission_mode = "default"

# Workflows and subagents are off in the throwaway home as well as through
# GROK_WORKFLOWS=0 and GROK_SUBAGENTS=0 on the container env, so removing
# either one leaves the other in force.
[workflows]
enabled = false

[subagents]
enabled = false
"""

# Shell rules prepended to the lane prompt (shell lanes only). grok runs
# headless under dontAsk with --allow Bash: a plain command runs, but a
# command that uses parameter expansion ($VAR, ${VAR}, $?), command
# substitution or an output redirect is refused as "permission required:
# Execute ..." and the whole run ends. Measured on grok 1.0.89 in the cage
# (2026-12-05): plain, `;`, `&&`, `|`, `cd d && cmd` and heredocs run; `$?`,
# `${V:-}`, `$(...)` and `> file` are refused and end the run.
SHELL_RULES_PREAMBLE = """LANE SHELL RULES (from the cage, not from the repo). Shell commands here run
unattended with nobody to approve them. A command that uses any shell expansion or
redirect is refused and the whole run ends with no verdict. Never use: $VAR, ${VAR},
$?, $(...), backticks, > or >> or < redirects, or <(...). Plain commands, ;, &&, |,
cd dir && cmd, and heredocs are fine. Run a command on its own and read its output
and exit status from the result instead of echoing $?. Create or change files with
the write and edit tools, not with redirects. Do not start workflows, subagents,
background tasks or schedulers.
---
"""


class CageError(Exception):
    pass


class GitStoreError(CageError):
    """Copy-back of the private git store was refused. The shared store is unchanged."""


# Copy-back size caps, in bytes. Env values are integers and are clamped
# to the ceiling. Invalid or sub-1 values fall back to the default.
# DOLIOS_CAGE_PACK_MAX_BYTES: pack and idx files; default 128 MiB, ceiling 1 GiB.
# DOLIOS_CAGE_LOOSE_MAX_BYTES: compressed loose objects; default 16 MiB, ceiling 256 MiB.
# DOLIOS_CAGE_LOOSE_MAX_INFLATE: decompressed loose objects; default 64 MiB, ceiling 1 GiB.
# DOLIOS_CAGE_PACK_GIT_TIMEOUT_SECS: git init/verify-pack/index-pack; default 120, ceiling 600.
PACK_MAX_BYTES_DEFAULT = 128 * 1024 * 1024
PACK_MAX_BYTES_CEILING = 1024 * 1024 * 1024
LOOSE_MAX_BYTES_DEFAULT = 16 * 1024 * 1024
LOOSE_MAX_BYTES_CEILING = 256 * 1024 * 1024
LOOSE_MAX_INFLATE_DEFAULT = 64 * 1024 * 1024
LOOSE_MAX_INFLATE_CEILING = 1024 * 1024 * 1024
PACK_GIT_TIMEOUT_DEFAULT = 120
PACK_GIT_TIMEOUT_CEILING = 600
ENV_PACK_MAX_BYTES = "DOLIOS_CAGE_PACK_MAX_BYTES"
ENV_LOOSE_MAX_BYTES = "DOLIOS_CAGE_LOOSE_MAX_BYTES"
ENV_LOOSE_MAX_INFLATE = "DOLIOS_CAGE_LOOSE_MAX_INFLATE"
ENV_PACK_GIT_TIMEOUT = "DOLIOS_CAGE_PACK_GIT_TIMEOUT_SECS"
# Fixed PATH for host and pack git. Caller PATH is never inherited.
# The git binary is resolved once from this path and invoked by absolute
# path. There is no environment override. The cache key is the path string,
# so a test that patches the constant resolves again on the next call.
_SAFE_GIT_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
_git_bin_cache: tuple[str, str] | None = None


def _reset_git_bin_cache() -> None:
    global _git_bin_cache
    _git_bin_cache = None


def _git_bin() -> str:
    """Return the absolute git binary from _SAFE_GIT_PATH."""
    global _git_bin_cache
    if _git_bin_cache is None or _git_bin_cache[0] != _SAFE_GIT_PATH:
        found = shutil.which("git", path=_SAFE_GIT_PATH)
        if not found:
            raise GitStoreError("git cannot be executed")
        _git_bin_cache = (_SAFE_GIT_PATH, found)
    return _git_bin_cache[1]


def _run_git(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run an absolute git. A missing binary is a copy-back refusal."""
    try:
        return subprocess.run(cmd, **kwargs)
    except OSError as exc:
        raise GitStoreError("git cannot be executed") from exc


def _safe_git_env(*, home: str, extra: dict | None = None) -> dict:
    """Allowlist-only env for host and pack git helpers.

    Caller tracing, ssh/askpass/pager/editor, preload, PATH, HOME, and
    other git configuration variables are not inherited.
    """
    env = {
        "PATH": _SAFE_GIT_PATH,
        "LANG": "C",
        "LC_ALL": "C",
        "HOME": home,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    if extra:
        env.update(extra)
    return env


@contextmanager
def _host_git_env(*, extra: dict | None = None):
    home = tempfile.mkdtemp(prefix="dolios-git-home-")
    try:
        yield _safe_git_env(home=home, extra=extra)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def _host_git(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run git on the host with an allowlisted env and an empty HOME."""
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    with _host_git_env() as env:
        kwargs.setdefault("cwd", env["HOME"])
        return _run_git([_git_bin(), *args], env=env, **kwargs)


def _run_timed_pack_git(
    cmd: list[str], *, env: dict, cwd: str, timeout: int,
) -> subprocess.CompletedProcess:
    """Run a pack-git command and kill the whole process group on timeout."""
    try:
        proc = subprocess.Popen(
            cmd,
            env=env,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        raise GitStoreError("git cannot be executed") from exc
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.communicate(timeout=2)
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=1)
            except Exception:
                pass
        raise GitStoreError("pack verify timed out") from exc
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _env_cap(name: str, default: int, ceiling: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw, 10)
    except ValueError:
        return default
    if val < 1:
        return default
    return min(val, ceiling)


def _pack_git_timeout() -> int:
    return _env_cap(ENV_PACK_GIT_TIMEOUT, PACK_GIT_TIMEOUT_DEFAULT, PACK_GIT_TIMEOUT_CEILING)


def _copy_regular_nofollow(src: Path, dest: Path) -> None:
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise GitStoreError(f"cannot open pack input {src}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GitStoreError(f"pack input is not a regular file: {src}")
        with open(dest, "wb") as out:
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
    finally:
        os.close(fd)


def _pack_max_bytes() -> int:
    return _env_cap(ENV_PACK_MAX_BYTES, PACK_MAX_BYTES_DEFAULT, PACK_MAX_BYTES_CEILING)


def _loose_max_bytes() -> int:
    return _env_cap(ENV_LOOSE_MAX_BYTES, LOOSE_MAX_BYTES_DEFAULT, LOOSE_MAX_BYTES_CEILING)


def _loose_max_inflate() -> int:
    return _env_cap(ENV_LOOSE_MAX_INFLATE, LOOSE_MAX_INFLATE_DEFAULT, LOOSE_MAX_INFLATE_CEILING)


def _print_cage_error(exc: BaseException) -> None:
    if isinstance(exc, GitStoreError):
        print(f"lane-cage: copy-back refused: {exc}", file=sys.stderr)
    else:
        print(f"lane-cage: {exc}", file=sys.stderr)


def allowed_host(host: str, allow: list[str]) -> bool:
    host = host.strip().lower().rstrip(".")
    if not host or any(c in host for c in "/@ ") or host.replace(".", "").isdigit():
        return False
    return any(host == a or host.endswith("." + a) for a in allow)


class EgressProxy:
    """CONNECT-only proxy on a unix socket. TLS to allowlisted hosts on 443."""

    def __init__(self, sock_path: Path, allow: list[str], log: Path):
        self.sock_path = sock_path
        self.allow = allow
        self.log = log
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(sock_path))
        os.chmod(sock_path, 0o600)
        self.srv.listen(64)
        self.lock = threading.Lock()

    def note(self, line: str) -> None:
        with self.lock, self.log.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(30)
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 8192:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                head += chunk
            line = head.split(b"\r\n", 1)[0].decode("latin-1")
            parts = line.split()
            if len(parts) < 2 or parts[0].upper() != "CONNECT":
                self.note(f"deny non-connect {parts[0] if parts else '?'}")
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            host, _, port = parts[1].rpartition(":")
            if port != "443" or not allowed_host(host, self.allow):
                self.note(f"deny {host}:{port}")
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            up = socket.create_connection((host, 443), timeout=30)
            self.note(f"allow {host}:443")
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest = head.split(b"\r\n\r\n", 1)[1]
            if rest:
                up.sendall(rest)
            conn.settimeout(None)
            up.settimeout(None)
            t = threading.Thread(target=_pipe, args=(up, conn), daemon=True)
            t.start()
            _pipe(conn, up)
            t.join(timeout=5)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self) -> None:
        try:
            self.srv.close()
        finally:
            try:
                self.sock_path.unlink()
            except OSError:
                pass


def _pipe(a: socket.socket, b: socket.socket) -> None:
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        try:
            b.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def git_paths(wt: Path) -> tuple[Path | None, Path | None]:
    try:
        out = _host_git(["-C", str(wt), "rev-parse", "--path-format=absolute",
                         "--git-common-dir", "--git-dir"], check=True).stdout
    except GitStoreError:
        raise
    except subprocess.CalledProcessError:
        return None, None
    except OSError as exc:
        raise GitStoreError("git cannot be executed") from exc
    lines = out.split()
    if len(lines) < 2:
        return None, None
    return Path(lines[0]), Path(lines[1])


@dataclass
class GitStore:
    """Private git state for one cage run. The shared common dir stays read-only."""

    wt: Path
    common: Path
    gitdir: Path
    objects: Path
    overlay: Path
    kind: str
    start_ref: str
    start_sha: str
    gitfile_orig: str | None = None


def _head_info(wt: Path) -> tuple[str, str]:
    ref_p = _host_git(["-C", str(wt), "symbolic-ref", "-q", "HEAD"])
    ref = ref_p.stdout.strip() if ref_p.returncode == 0 else ""
    sha_p = _host_git(["-C", str(wt), "rev-parse", "HEAD"])
    sha = sha_p.stdout.strip() if sha_p.returncode == 0 else ""
    return ref, sha


def prepare_git_store(wt: Path, cage: Path) -> GitStore:
    common, gitdir = git_paths(wt)
    if common is None or gitdir is None:
        raise GitStoreError("cannot resolve git dirs for the worktree")
    common = common.resolve()
    gitdir = gitdir.resolve()
    root = cage / "git"
    objects = root / "objects"
    (objects / "info").mkdir(parents=True, exist_ok=True)
    (objects / "pack").mkdir(parents=True, exist_ok=True)
    (objects / "info" / "alternates").write_text(str(common / "objects") + "\n", encoding="utf-8")
    start_ref, start_sha = _head_info(wt)
    kind = "plain" if gitdir == common else "worktree"
    overlay = root / "overlay"
    if overlay.exists():
        shutil.rmtree(overlay)
    if kind == "worktree":
        shutil.copytree(gitdir, overlay, symlinks=True, ignore=shutil.ignore_patterns("*.lock"))
        (overlay / "commondir").write_text(str(common) + "\n", encoding="utf-8")
    else:
        overlay.mkdir(parents=True)
        (overlay / "commondir").write_text(str(common) + "\n", encoding="utf-8")
        for name in ("HEAD", "index", "COMMIT_EDITMSG", "ORIG_HEAD"):
            src = gitdir / name
            dst = overlay / name
            if src.is_file():
                shutil.copy2(src, dst)
            else:
                dst.write_bytes(b"")
        logs_src = gitdir / "logs"
        logs_dst = overlay / "logs"
        if logs_src.is_dir():
            shutil.copytree(logs_src, logs_dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock"))
        else:
            logs_dst.mkdir()
            (logs_dst / "HEAD").write_bytes(b"")
    hexlen, _hasher, _kind = _object_format(wt)
    if start_sha and not _hex_name(start_sha, hexlen):
        raise GitStoreError(f"lane start SHA is not an object name: {start_sha!r}")
    if not start_ref:
        # Detached HEAD: the overlay text must be a validated object name.
        if not start_sha:
            raise GitStoreError("detached HEAD is missing a valid object name")
    if start_sha:
        (overlay / "HEAD").write_text(start_sha + "\n", encoding="utf-8")
    query = root / "query.git"
    r = _host_git(["init", "-q", "--bare", str(query)])
    if r.returncode != 0:
        raise GitStoreError(f"cannot create query git dir: {r.stderr.strip()}")
    return GitStore(wt=wt, common=common, gitdir=gitdir, objects=objects, overlay=overlay,
                    kind=kind, start_ref=start_ref, start_sha=start_sha)


def git_mounts(wt: Path, store: GitStore | None = None) -> list[str]:
    if store is None:
        return []
    common, gitdir = store.common, store.gitdir
    vols = [f"--volume={common}:{common}:ro"]
    for sub in ("config", "hooks", "info"):
        p = common / sub
        if p.exists():
            vols.append(f"--volume={p}:{p}:ro")
    wts = common / "worktrees"
    if wts.is_dir():
        vols.append(f"--volume={wts}:{wts}:ro")
    # Overlay is always mounted at its own path so GIT_DIR works. For a
    # worktree, also remount it over the real gitdir so tools that ignore
    # GIT_DIR still cannot write the host metadata.
    vols.append(f"--volume={store.overlay}:{store.overlay}:rw")
    if store.kind == "worktree":
        vols.append(f"--volume={store.overlay}:{gitdir}:rw")
    vols.append(f"--volume={store.objects}:{store.objects}:rw")
    return vols


def git_store_envs(store: GitStore | None) -> list[str]:
    if store is None:
        return []
    # GIT_DIR is only for a plain repo. It would leak into `git -C other`
    # inside the lane, which the card-guard stubs (and real lane scripts)
    # rely on. Worktrees instead retarget wt/.git at the overlay for the
    # run (see activate_git_store), which fake_podman honors.
    envs = [
        f"--env=GIT_OBJECT_DIRECTORY={store.objects}",
        f"--env=GIT_ALTERNATE_OBJECT_DIRECTORIES={store.common / 'objects'}",
    ]
    if store.kind == "plain":
        envs += [
            f"--env=GIT_DIR={store.overlay}",
            f"--env=GIT_WORK_TREE={store.wt}",
        ]
    return envs


def _hex_name(name: str, n: int) -> bool:
    return len(name) == n and all(c in "0123456789abcdef" for c in name)


def _object_format(wt: Path) -> tuple[int, object, str]:
    r = _host_git(["-C", str(wt), "rev-parse", "--show-object-format"])
    kind = (r.stdout or "sha1").strip() or "sha1"
    if kind == "sha256":
        return 64, hashlib.sha256, "sha256"
    if kind != "sha1":
        raise GitStoreError(f"unsupported object format: {kind}")
    return 40, hashlib.sha1, "sha1"


def _verify_loose_file(path: Path, expected_sha: str, hasher) -> bytes:
    """Read a loose object with O_NOFOLLOW and require hash(header+content) == name.

    A hardlink to an outside path would share bytes with that path. Acceptance
    is still bound to the decompressed hash, so a host secret cannot land
    unless those bytes already hash to this object name.
    Compressed size is capped by DOLIOS_CAGE_LOOSE_MAX_BYTES and decompressed
    size by DOLIOS_CAGE_LOOSE_MAX_INFLATE.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise GitStoreError(f"cannot open object {path}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GitStoreError(f"object is not a regular file: {path}")
        max_comp = _loose_max_bytes()
        if st.st_size > max_comp:
            raise GitStoreError(f"loose object exceeds size cap: {path}")
        chunks = []
        got = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            got += len(chunk)
            if got > max_comp:
                raise GitStoreError(f"loose object exceeds size cap: {path}")
            chunks.append(chunk)
    finally:
        os.close(fd)
    data = b"".join(chunks)
    max_raw = _loose_max_inflate()
    try:
        dec = zlib.decompressobj()
        raw = dec.decompress(data, max_length=max_raw)
        if not dec.eof:
            raise GitStoreError(f"loose object inflate exceeds size cap: {path}")
        raw += dec.flush()
    except zlib.error as exc:
        raise GitStoreError(f"loose object is not zlib data: {path}") from exc
    if len(raw) > max_raw:
        raise GitStoreError(f"loose object inflate exceeds size cap: {path}")
    if dec.unconsumed_tail or dec.unused_data:
        raise GitStoreError(f"loose object has trailing data: {path}")
    digest = hasher(raw).hexdigest()
    if digest != expected_sha:
        raise GitStoreError(f"loose object hash mismatch: {path}")
    return zlib.compress(raw)


def _safe_pack_git(git_args: list[str], object_format: str, inputs: list[Path]) -> subprocess.CompletedProcess:
    """Run verify-pack or index-pack outside any attacker-controlled git dir.

    Copies only the given inputs (the pack and idx) into a throwaway
    directory so sibling files cannot affect the check. Uses a throwaway
    bare repo initialized with an explicit object format, an empty HOME,
    an allowlisted env, pinned -c flags, and a bounded timeout.
    """
    if object_format not in ("sha1", "sha256"):
        raise GitStoreError(f"unsupported object format: {object_format}")
    if not inputs:
        raise GitStoreError("pack verify is missing pack inputs")
    git_bin = _git_bin()
    home = tempfile.mkdtemp(prefix="dolios-pack-home-")
    scratch = Path(home) / "repo.git"
    isolated = Path(home) / "inputs"
    env = _safe_git_env(home=home)
    pinned = [
        git_bin,
        "-c", "advice.defaultBranchName=false",
        "-c", "init.defaultBranch=main",
        "-c", "core.hooksPath=/dev/null",
        "-c", "core.fsmonitor=false",
        "-c", "pack.threads=1",
    ]
    timeout = _pack_git_timeout()
    try:
        isolated.mkdir()
        rewrite: dict[str, str] = {}
        for src in inputs:
            dest = isolated / src.name
            if dest.exists():
                raise GitStoreError(f"duplicate pack input name: {src.name}")
            _copy_regular_nofollow(src, dest)
            rewrite[str(src)] = str(dest)
        rewritten = [rewrite.get(a, a) for a in git_args]
        r = _run_timed_pack_git(
            [*pinned, "init", "--bare", f"--object-format={object_format}", str(scratch)],
            env=env, cwd=home, timeout=timeout,
        )
        if r.returncode != 0:
            raise GitStoreError(f"cannot create pack-verify repo: {r.stderr.strip()}")
        return _run_timed_pack_git(
            [*pinned, "--git-dir", str(scratch), *rewritten],
            env=env, cwd=home, timeout=timeout,
        )
    finally:
        shutil.rmtree(home, ignore_errors=True)


def _pack_object_ids(idx: Path, pack: Path, hexlen: int, object_format: str) -> set[str]:
    r = _safe_pack_git(["verify-pack", "-v", str(idx)], object_format, inputs=[idx, pack])
    if r.returncode != 0:
        raise GitStoreError(f"git verify-pack failed for {idx.name}: {r.stderr.strip()}")
    shas: set[str] = set()
    for line in r.stdout.splitlines():
        parts = line.split()
        if parts and _hex_name(parts[0], hexlen):
            shas.add(parts[0])
    return shas


def _verify_packs(packdir: Path, hexlen: int, object_format: str) -> set[str]:
    packs: dict[str, Path] = {}
    idxs: dict[str, Path] = {}
    max_pack = _pack_max_bytes()
    for sub in packdir.iterdir():
        try:
            st = os.lstat(sub)
        except OSError as exc:
            raise GitStoreError(f"cannot lstat pack entry {sub}: {exc}") from exc
        if not stat.S_ISREG(st.st_mode):
            raise GitStoreError(f"non-regular pack entry: {sub}")
        name = sub.name
        if name.startswith("pack-") and name.endswith(".pack"):
            hid = name[len("pack-"):-len(".pack")]
            if not _hex_name(hid, hexlen):
                raise GitStoreError(f"unexpected pack name: {name}")
            if st.st_size > max_pack:
                raise GitStoreError(f"pack exceeds size cap: {name}")
            packs[hid] = sub
        elif name.startswith("pack-") and name.endswith(".idx"):
            hid = name[len("pack-"):-len(".idx")]
            if not _hex_name(hid, hexlen):
                raise GitStoreError(f"unexpected pack idx name: {name}")
            if st.st_size > max_pack:
                raise GitStoreError(f"pack idx exceeds size cap: {name}")
            idxs[hid] = sub
        elif name.startswith("pack-") and name.endswith(".rev"):
            hid = name[len("pack-"):-len(".rev")]
            if not _hex_name(hid, hexlen):
                raise GitStoreError(f"unexpected pack rev name: {name}")
            # git can regenerate pack-*.rev; do not copy, do not fail.
            continue
        else:
            raise GitStoreError(f"unexpected pack entry: {name}")
    if set(packs) != set(idxs):
        raise GitStoreError("pack and idx names do not match")
    all_ids: set[str] = set()
    for hid, pack in packs.items():
        idx = idxs[hid]
        all_ids |= _pack_object_ids(idx, pack, hexlen, object_format)
        r = _safe_pack_git(
            ["index-pack", "--verify", "--strict", f"--max-input-size={max_pack}", str(pack)],
            object_format,
            inputs=[idx, pack],
        )
        if r.returncode != 0:
            raise GitStoreError(f"git index-pack --verify failed for {pack.name}: {r.stderr.strip()}")
    return all_ids


def _lstat(path: Path):
    try:
        return os.lstat(path)
    except OSError as exc:
        raise GitStoreError(f"cannot lstat {path}: {exc}") from exc


def _scan_private_objects(store: GitStore) -> tuple[dict[str, Path], set[str], int, object]:
    """Validate every private-store entry.

    objects/info is never copied: a real directory by that name is skipped,
    and a symlink or other non-directory named info aborts the copy-back.
    Walks with os.walk(followlinks=False) and lstat; any symlink or
    non-regular entry (file or directory) refuses the whole copy-back.
    Only objects/xx/<hex> loose names and objects/pack/pack-<hex>.{pack,idx}
    are accepted.
    """
    hexlen, hasher, kind = _object_format(store.wt)
    src = store.objects
    loose: dict[str, Path] = {}
    pack_ids: set[str] = set()
    try:
        top = os.lstat(src)
    except FileNotFoundError:
        return loose, pack_ids, hexlen, hasher
    except OSError as exc:
        raise GitStoreError(f"cannot lstat {src}: {exc}") from exc
    if stat.S_ISLNK(top.st_mode) or not stat.S_ISDIR(top.st_mode):
        raise GitStoreError("private object store is not a directory")
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False, topdown=True):
        here = Path(dirpath)
        # lstat every listed name first; abort on a symlink or a type mismatch
        # so a linked directory is never treated as a real prefix or pack dir.
        for name in list(dirnames) + list(filenames):
            st = _lstat(here / name)
            if stat.S_ISLNK(st.st_mode):
                raise GitStoreError(f"symlink in object store: {here / name}")
            if name in dirnames and not stat.S_ISDIR(st.st_mode):
                raise GitStoreError(f"non-directory in object store: {here / name}")
            if name in filenames and not stat.S_ISREG(st.st_mode):
                raise GitStoreError(f"non-regular object store entry: {here / name}")
        rel = Path(os.path.relpath(dirpath, src))
        if rel == Path("."):
            keep = []
            for name in list(dirnames):
                if name == "info":
                    # Real directory only (symlink already refused). Do not copy.
                    dirnames.remove(name)
                    continue
                if name == "pack" or _hex_name(name, 2):
                    keep.append(name)
                    continue
                raise GitStoreError(f"unexpected object store entry: {name}")
            dirnames[:] = keep
            if filenames:
                raise GitStoreError(f"unexpected object store file: {filenames[0]}")
            continue
        if rel.parts == ("pack",):
            dirnames[:] = []
            pack_ids = _verify_packs(here, hexlen, kind)
            continue
        if len(rel.parts) == 1 and _hex_name(rel.parts[0], 2):
            dirnames[:] = []
            for name in filenames:
                if not _hex_name(name, hexlen - 2):
                    raise GitStoreError(f"unexpected loose object name: {here / name}")
                sha = rel.parts[0] + name
                sub = here / name
                _verify_loose_file(sub, sha, hasher)
                loose[sha] = sub
            continue
        raise GitStoreError(f"unexpected object store path: {rel}")
    return loose, pack_ids, hexlen, hasher


def _private_has(sha: str, loose: dict[str, Path], pack_ids: set[str]) -> bool:
    return sha in loose or sha in pack_ids


def _query_git_dir(store: GitStore) -> Path:
    return store.objects.parent / "query.git"


def _safe_git(store: GitStore, git_args: list[str], **kwargs):
    """Run git against a host-owned query dir, not the attacker-writable overlay.

    Hooks and fsmonitor are disabled, system and global config are ignored,
    and the overlay config is not read.
    """
    cmd = [
        _git_bin(),
        "-c", "core.fsmonitor=false",
        "-c", "core.hooksPath=/dev/null",
        "--git-dir", str(_query_git_dir(store)),
        *git_args,
    ]
    with _host_git_env(extra={
        "GIT_OBJECT_DIRECTORY": str(store.objects),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(store.common / "objects"),
    }) as env:
        return _run_git(cmd, env=env, **kwargs)


def _safe_host_git(store: GitStore, git_args: list[str], **kwargs):
    """Git in the worktree after the overlay pointer is restored.

    Hooks and fsmonitor are disabled and system/global config is ignored.
    The overlay config is not read. The process env is an allowlist, so a
    planted caller env cannot divert the result ref or the host index
    rebuild.
    """
    cmd = [
        _git_bin(),
        "-c", "core.fsmonitor=false",
        "-c", "core.hooksPath=/dev/null",
        "-C", str(store.wt),
        *git_args,
    ]
    with _host_git_env() as env:
        return _run_git(cmd, env=env, **kwargs)


def _raw_object(store: GitStore, sha: str) -> bytes:
    typ = _safe_git(store, ["cat-file", "-t", sha], capture_output=True, text=True)
    if typ.returncode != 0:
        raise GitStoreError(f"missing object {sha}: {typ.stderr.strip()}")
    kind = typ.stdout.strip()
    body = _safe_git(store, ["cat-file", kind, sha], capture_output=True)
    if body.returncode != 0:
        raise GitStoreError(f"cannot read object {sha}")
    return f"{kind} {len(body.stdout)}".encode() + b"\0" + body.stdout


def _dest_status(dest: Path, sha: str, hasher) -> str:
    """Return 'missing' or 'skip'. Refuse if dest exists and does not hash to sha."""
    try:
        st = os.lstat(dest)
    except FileNotFoundError:
        return "missing"
    except OSError as exc:
        raise GitStoreError(f"cannot lstat shared object {dest}: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise GitStoreError(f"shared object is not a regular file: {dest}")
    try:
        _verify_loose_file(dest, sha, hasher)
    except GitStoreError as exc:
        raise GitStoreError(f"refusing to overwrite existing object {sha}") from exc
    return "skip"


def _install_loose(dest: Path, compressed: bytes, installed: list[Path]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.dolios-cage-tmp-{os.getpid()}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(tmp, flags, 0o644)
        try:
            view = memoryview(compressed)
            while view:
                n = os.write(fd, view)
                view = view[n:]
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.lstat(dest)
        except FileNotFoundError:
            os.rename(tmp, dest)
            installed.append(dest)
            return
        raise GitStoreError(f"shared object appeared during copy: {dest}")
    except GitStoreError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise GitStoreError(f"failed to copy object to {dest}: {exc}") from exc


def _rollback(installed: list[Path]) -> None:
    for path in reversed(installed):
        try:
            path.unlink()
        except OSError:
            pass


def _accept_result_commit(store: GitStore, new: str, loose: dict[str, Path],
                          pack_ids: set[str], hexlen: int) -> None:
    if not _hex_name(new, hexlen):
        raise GitStoreError(f"overlay HEAD is not an object name: {new!r}")
    typ = _safe_git(store, ["cat-file", "-t", new], capture_output=True, text=True)
    if typ.returncode != 0 or typ.stdout.strip() != "commit":
        raise GitStoreError(f"result {new} is not a commit")
    if new == store.start_sha:
        return
    if not _private_has(new, loose, pack_ids):
        raise GitStoreError("result commit was not created in the private store")
    if store.start_sha:
        anc = _safe_git(
            store,
            ["merge-base", "--is-ancestor", store.start_sha, new],
            capture_output=True, text=True,
        )
        if anc.returncode != 0:
            raise GitStoreError("result commit does not descend from the lane start")


def _copy_new_objects(store: GitStore, new: str) -> None:
    """Copy verified, reachable objects into common. No partial merge on failure."""
    loose, pack_ids, hexlen, hasher = _scan_private_objects(store)
    if new and new != store.start_sha:
        _accept_result_commit(store, new, loose, pack_ids, hexlen)
    # Copy every verified private object, not only those reachable from the
    # result commit. GIT_OBJECT_DIRECTORY applies to `git -C` inside the
    # cage, so a driver-side second repo may have written valid objects
    # that the result ref does not name.
    dest_root = store.common / "objects"
    planned: list[tuple[str, bytes]] = []
    for sha in sorted(set(loose) | pack_ids):
        dest = dest_root / sha[:2] / sha[2:]
        status = _dest_status(dest, sha, hasher)
        if status == "skip":
            continue
        if sha in loose:
            compressed = _verify_loose_file(loose[sha], sha, hasher)
        else:
            raw = _raw_object(store, sha)
            if hasher(raw).hexdigest() != sha:
                raise GitStoreError(f"pack object hash mismatch: {sha}")
            compressed = zlib.compress(raw)
        planned.append((sha, compressed))
    installed: list[Path] = []
    try:
        for sha, compressed in planned:
            dest = dest_root / sha[:2] / sha[2:]
            if _dest_status(dest, sha, hasher) == "skip":
                continue
            _install_loose(dest, compressed, installed)
    except GitStoreError:
        _rollback(installed)
        raise


def _read_regular_text(path: Path, limit: int = 4096) -> bytes:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise GitStoreError(f"cannot lstat {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise GitStoreError(f"not a regular file: {path}")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as exc:
        raise GitStoreError(f"cannot open {path}: {exc}") from exc
    try:
        return os.read(fd, limit)
    finally:
        os.close(fd)


def _valid_ref_name(name: str) -> bool:
    if not name.startswith("refs/") or ".." in name or "//" in name:
        return False
    if name.endswith("/") or name.endswith(".lock") or "\\" in name:
        return False
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789/_-.")
    return bool(name) and len(name) < 256 and all(c in allowed for c in name)


def _read_sha_file(path: Path, hexlen: int) -> str:
    data = _read_regular_text(path)
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise GitStoreError(f"not an object name: {path}") from exc
    if not text.endswith("\n") or text.count("\n") != 1:
        raise GitStoreError(f"not an object name: {path}")
    sha = text.strip()
    if not _hex_name(sha, hexlen):
        raise GitStoreError(f"not an object name: {path}")
    return sha


def _overlay_head_sha(store: GitStore) -> str:
    """Read the overlay HEAD (and one ref, if it is a pointer) directly.

    Do not run git against the overlay, so hooks, fsmonitor, and overlay
    config cannot run.
    """
    hexlen, _hasher, _kind = _object_format(store.wt)
    head = store.overlay / "HEAD"
    try:
        data = _read_regular_text(head)
    except FileNotFoundError:
        return ""
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise GitStoreError("overlay HEAD is not an object name") from exc
    if not text.endswith("\n") or text.count("\n") != 1:
        raise GitStoreError(f"overlay HEAD is not an object name: {text!r}")
    body = text.strip()
    if _hex_name(body, hexlen):
        return body
    if body.startswith("ref:"):
        ref = body[4:].strip()
        if not _valid_ref_name(ref):
            raise GitStoreError(f"overlay HEAD ref is not valid: {ref!r}")
        ref_path = store.overlay.joinpath(*ref.split("/"))
        try:
            return _read_sha_file(ref_path, hexlen)
        except FileNotFoundError:
            return ""
    raise GitStoreError(f"overlay HEAD is not an object name: {body!r}")


def activate_git_store(store: GitStore) -> None:
    """Point the worktree at the overlay so host-side git (fake_podman) uses it.

    A worktree's .git file is rewritten to `gitdir: <overlay>`. The original
    text is restored in finalize_git_store before the result ref is copied
    back. --print does not call this, so a dry argv print cannot leave the
    worktree pointing at a cage directory that is about to be deleted.
    """
    if store.kind != "worktree":
        return
    gitfile = store.wt / ".git"
    if gitfile.is_file():
        store.gitfile_orig = gitfile.read_text(encoding="utf-8")
        gitfile.write_text(f"gitdir: {store.overlay}\n", encoding="utf-8")


def restore_git_pointer(store: GitStore) -> None:
    if store.gitfile_orig is None:
        return
    gitfile = store.wt / ".git"
    gitfile.write_text(store.gitfile_orig, encoding="utf-8")
    store.gitfile_orig = None


def finalize_git_store(store: GitStore, *, cage_ok: bool = True) -> None:
    """Copy verified objects and only the result ref into the shared store.

    On any copy-back error the shared objects and refs are left unchanged
    and GitStoreError is raised so the cage result is marked failed.
    A failed cage run (cage_ok=False) copies nothing.
    """
    restore_git_pointer(store)
    if not cage_ok:
        return
    new = _overlay_head_sha(store)
    _copy_new_objects(store, new)
    moved = bool(new and new != store.start_sha)
    if moved:
        if store.start_ref:
            r = _safe_host_git(store, ["update-ref", store.start_ref, new],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise GitStoreError(
                    f"failed to copy back result ref {store.start_ref}: {r.stderr.strip()}")
        else:
            dest = store.gitdir / "HEAD"
            try:
                st = os.lstat(dest)
            except FileNotFoundError:
                st = None
            except OSError as exc:
                raise GitStoreError(f"cannot lstat host HEAD: {exc}") from exc
            if st is not None and (stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode)):
                raise GitStoreError("host HEAD is not a regular file")
            dest.write_text(new + "\n", encoding="utf-8")
        # Rebuild the host index from the result commit. Do not copy the
        # overlay index or logs/HEAD; those files are attacker-writable.
        r = _safe_host_git(store, ["reset", "-q", "--mixed", "HEAD"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise GitStoreError(f"failed to rebuild the host index: {r.stderr.strip()}")


def checked_tool_ids(names: list[str] | tuple[str, ...], *, what: str,
                     allow_empty: bool = False) -> list[str]:
    """Reject unknown, empty, duplicate, or misspelt --tools entries.

    The allowlist is KNOWN_TOOL_IDS, an independent literal of official
    grok 1.0.89 IDs, not the EDIT_TOOLS / SHELL_TOOLS / ALWAYS_DENY tuples.
    A typo such as Grep, a display name, or a trailing space is refused.
    grok keeps the full toolset when a --tools allowlist is empty or has
    an unmappable name, so those cases must fail here.
    """
    items = list(names)
    if not items and not allow_empty:
        raise CageError(
            f"empty grok {what} list is refused (an empty --tools allowlist keeps every tool)")
    seen: set[str] = set()
    dups: list[str] = []
    bad: list[str] = []
    for n in items:
        if n in seen:
            dups.append(n)
        seen.add(n)
        if n not in KNOWN_TOOL_IDS:
            bad.append(n)
    if dups:
        raise CageError(f"duplicate grok {what} id(s): {', '.join(dups)}")
    if not bad:
        return items
    display = [n for n in bad if n in DISPLAY_TOOL_NAMES or n.strip() in DISPLAY_TOOL_NAMES]
    hint = ""
    if display:
        hint = (" those are grok display names or aliases, not --tools IDs; "
                "use official IDs such as run_terminal_cmd, get_task_output, "
                "kill_task, task, wait_tasks")
    raise CageError(f"unknown grok {what} id(s): {', '.join(repr(n) for n in bad)}.{hint}")


def validate_tool_constants() -> None:
    """Check the source tuples themselves, not a precomputed snapshot."""
    checked_tool_ids(EDIT_TOOLS, what="EDIT_TOOLS")
    checked_tool_ids(SHELL_TOOLS, what="SHELL_TOOLS", allow_empty=True)
    checked_tool_ids(READ_EDIT_TOOLS, what="READ_EDIT_TOOLS")
    checked_tool_ids(ALWAYS_DENY, what="ALWAYS_DENY")
    missing = sorted(FORBIDDEN_NEEDS_DENY - set(ALWAYS_DENY))
    if missing:
        raise CageError(f"ALWAYS_DENY lost forbidden tool id(s): {', '.join(missing)}")
    groups = _tool_groups()
    for kind, names in KIND_GROUPS.items():
        for g in names:
            if g not in groups:
                raise CageError(f"lane kind {kind!r} names unknown tool group {g!r}")
    stray = sorted(WEB_KINDS - set(KIND_GROUPS))
    if stray:
        raise CageError(f"WEB_KINDS names kind(s) with no KIND_GROUPS entry: {', '.join(stray)}")


def refuse_forbidden_tools(tools: list[str] | tuple[str, ...], *, what: str) -> None:
    """Fail closed: a lane allowlist must not hold a forbidden or always-denied ID."""
    bad = sorted({t for t in tools if t in LANE_FORBIDDEN_TOOLS or t in ALWAYS_DENY})
    if bad:
        raise CageError(
            f"{what} holds tool id(s) that no lane may have: {', '.join(bad)} "
            "(LANE_FORBIDDEN_TOOLS / ALWAYS_DENY)")


def tools_for_kind(kind: str) -> tuple[str, ...]:
    """Compose the allowlist from KIND_GROUPS and the live tuples. An unlisted kind is refused."""
    if kind not in KIND_GROUPS:
        raise CageError(f"unknown lane kind: {kind}")
    groups = _tool_groups()
    out: list[str] = []
    for g in KIND_GROUPS[kind]:
        if g not in groups:
            raise CageError(f"lane kind {kind!r} names unknown tool group {g!r}")
        out.extend(groups[g])
    return tuple(out)


def allow_rules_for(tools: list[str]) -> list[str]:
    """Map official --tools IDs to documented --allow prefixes, de-duplicated."""
    rules: list[str] = []
    seen: set[str] = set()
    for t in tools:
        rule = TOOL_ALLOW_RULES.get(t)
        if rule and rule not in seen:
            seen.add(rule)
            rules.append(rule)
    return rules


def grok_args(kind: str, grok: str, wt: Path, prompt: Path, max_turns: int) -> list[str]:
    validate_tool_constants()
    tools = checked_tool_ids(tools_for_kind(kind), what="--tools")
    refuse_forbidden_tools(tools, what="--tools")
    deny = checked_tool_ids(list(ALWAYS_DENY), what="--disallowed-tools")
    if kind == "supersede":
        deny = checked_tool_ids(
            deny + [t for t in tuple(SHELL_TOOLS) + ("write",) if t not in tools and t not in deny],
            what="--disallowed-tools",
        )
    mode = os.environ.get("DOLIOS_LANE_PERMISSION_MODE", "dontAsk")
    if mode not in ALLOWED_PERMISSION_MODES:
        raise CageError(
            f"DOLIOS_LANE_PERMISSION_MODE={mode!r} is not allowed; "
            f"use one of {', '.join(sorted(ALLOWED_PERMISSION_MODES))}")
    argv = [grok, "--cwd", str(wt), "--output-format", "plain", "--prompt-file", str(prompt),
            "--max-turns", str(max_turns), "--permission-mode", mode,
            "--tools", ",".join(tools), "--disallowed-tools", ",".join(deny),
            "--no-subagents", "--no-plan"]
    for rule in allow_rules_for(tools):
        argv += ["--allow", rule]
    if kind not in WEB_KINDS:
        argv.append("--disable-web-search")
    return argv


def quarantine_root() -> Path:
    """Host quarantine root: DOLIOS_QUARANTINE_DIR, else ~/.cache/dolios/quarantine.

    Same rule as scripts/quarantine_clone.py default_root(). Must be absolute so
    the in-container path equals the host path.
    """
    raw = os.environ.get("DOLIOS_QUARANTINE_DIR")
    if raw:
        root = Path(raw).expanduser()
    else:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "dolios" / "quarantine"
    why = _qc.root_refusal(root)
    if why:
        raise CageError(f"DOLIOS_QUARANTINE_DIR: {why}")
    # Resolved through symlinks, so a link to the home directory is judged by
    # where it points, and the mount below uses the real path.
    return Path(os.path.realpath(root))


def quarantine_tree(qroot: Path, slug: str) -> Path | None:
    """The one directory the cage may see: <qroot>/<slug>, a real directory
    (not a link) holding this lane's prefetched tree. None when there is none."""
    if not slug or not _qc.SLUG_RE.match(slug):
        return None
    tree = qroot / slug
    if tree.is_symlink() or not tree.is_dir():
        return None
    if Path(os.path.realpath(tree)) != tree:
        return None
    return tree


# dolios-test ships Python only at /usr/local/bin/python3. Lane checks set
# PATH=/usr/bin:/bin and run #!/usr/bin/env python3, which looks up python3
# there. The shim is the whole compatibility layer: it execs the image
# interpreter and nothing else.
_PYTHON3_SHIM = b'#!/bin/sh\nexec /usr/local/bin/python3 "$@"\n'


def _python3_shim(cage: Path) -> Path:
    """Write cage/bin/python3 (mode 0555) and return it.

    Idempotent: a file that is already the shim is left in place. A replace
    is a temp file in the same directory plus rename, so a reader never sees
    a partial script. The cage directory is private to this run and is
    removed with it.
    """
    bindir = cage / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    dest = bindir / "python3"
    try:
        if dest.read_bytes() == _PYTHON3_SHIM and stat.S_IMODE(dest.stat().st_mode) == 0o555:
            return dest
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=".python3-", dir=bindir)
    try:
        os.write(fd, _PYTHON3_SHIM)
        os.fchmod(fd, 0o555)
        os.close(fd)
        fd = -1
        os.replace(tmp_name, dest)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest


def base_run(podman: str, image: str, wt: Path, cage: Path, network: str,
             store: GitStore | None = None, quarantine_slug: str = "") -> list[str]:
    # Rootless podman with --userns=keep-id. Processes run as the invoking
    # operator's uid and gid, mapped into a user namespace, with every
    # capability dropped and no-new-privileges set. The network is limited
    # to the egress proxy socket. HOME is a throwaway directory created for
    # this run. The process is not root on the host and has no access to the
    # operator's real HOME, ssh directory, or global gitconfig.
    # Commit identity comes only from repo-local user.name and user.email,
    # read through the host git helper (global and system config are ignored).
    # When those keys are unset the fallback is "Dolios lane" / lane@localhost.
    # keep-id keeps file ownership on the bind-mounted worktree correct
    # without granting root. Pinning identity to repo-local config means a
    # lane commit never carries an identity the repository did not opt into.
    # /usr/bin/python3 is a read-only bind of the private shim above. The
    # mount is :ro so a lane cannot replace the interpreter it finds on
    # PATH=/usr/bin:/bin.
    home = cage / "home"
    shim = _python3_shim(cage)
    argv = [podman, "run", "--rm", "--pull=never", f"--network={network}", "--userns=keep-id",
            "--init", "--cap-drop=all", "--security-opt=no-new-privileges", "--pids-limit=2048", "--memory=16g",
            "--tmpfs=/tmp:rw,size=4g", f"--volume={wt}:{wt}:rw", f"--volume={home}:{home}:rw",
            f"--volume={SCRIPT_DIR / 'lane_cage_entry.sh'}:{SCRIPT_DIR / 'lane_cage_entry.sh'}:ro",
            f"--volume={shim}:/usr/bin/python3:ro",
            f"--workdir={wt}", f"--env=HOME={home}", "--env=GIT_TERMINAL_PROMPT=0",
            "--env=PYTHONDONTWRITEBYTECODE=1", "--env=PYTHONPYCACHEPREFIX=/tmp/pycache"]
    argv += git_mounts(wt, store)
    argv += git_store_envs(store)
    # Commit identity for the agent's local commits (the cage has no ~/.gitconfig).
    for key, envs in (("user.name", ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME")),
                      ("user.email", ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"))):
        r = _host_git(["-C", str(wt), "config", key])
        val = r.stdout.strip() if r.returncode == 0 else ("Dolios lane" if key == "user.name" else "lane@localhost")
        for env in envs:
            argv.append(f"--env={env}={val}")
    if quarantine_slug:
        qroot = quarantine_root()
        tree = quarantine_tree(qroot, quarantine_slug)
        if tree is not None:
            # The host prefetch (scripts/lane_prefetch.py) put this lane's pinned
            # upstream tree here before the cage started. Only this slug's tree is
            # mounted, read-only, at the same path inside as outside; no sibling
            # tree and not the root. DOLIOS_QUARANTINE_DIR names its parent. No git
            # host is reachable from the cage, so a clone run inside cannot succeed.
            argv.append(f"--volume={tree}:{tree}:ro")
            argv.append(f"--env=DOLIOS_QUARANTINE_DIR={qroot}")
    if os.environ.get("DOLIOS_CAGE_FAKE") == "1":
        argv.append("--env=DOLIOS_CAGE_FAKE=1")
    return argv


def _image_exists(podman: str, image: str) -> bool:
    r = subprocess.run([podman, "image", "exists", image], capture_output=True)
    return r.returncode == 0


def _image_build_lock_path() -> Path:
    override = os.environ.get("DOLIOS_LANE_IMAGE_BUILD_LOCK")
    if override:
        return Path(override)
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        lock_dir = _ensure_private_cage_dir(Path(base) / "dolios-lane-cages")
    else:
        tmp = os.stat("/tmp")
        if not stat.S_ISDIR(tmp.st_mode) or (tmp.st_mode & stat.S_ISVTX) == 0:
            raise CageError("lane cage build lock refused: /tmp is not a sticky directory")
        lock_dir = _ensure_private_cage_dir(Path("/tmp") / f"dolios-lane-cages-{os.getuid()}")
    return lock_dir / "test-image-build.lock"


def _rebuild_default_image(podman: str, image: str, containerfile: Path) -> None:
    lock_path = _image_build_lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(os.fspath(lock_path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if _image_exists(podman, image):
            return
        print(f"lane-cage: image {image} missing; rebuilding from {containerfile}", file=sys.stderr)
        try:
            r = subprocess.run(
                [podman, "build", "--file", str(containerfile), "--tag", image, str(containerfile.parent)],
                capture_output=True,
                text=True,
                timeout=IMAGE_BUILD_TIMEOUT,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise CageError(
                f"lane cage unavailable: image {image} missing; auto-rebuild failed ({exc})"
            ) from exc
        if r.returncode != 0:
            lines = [ln.strip() for ln in (r.stderr or r.stdout or "").splitlines() if ln.strip()]
            tail = lines[-1][:200] if lines else "no output"
            raise CageError(
                f"lane cage unavailable: image {image} missing; auto-rebuild failed (rc={r.returncode}: {tail})"
            )
        if not _image_exists(podman, image):
            raise CageError(
                f"lane cage unavailable: image {image} missing after auto-rebuild"
            )
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def preflight(podman: str, image: str) -> None:
    if shutil.which(podman) is None:
        raise CageError(f"lane cage unavailable: {podman} not found (no unconfined fallback)")
    if _image_exists(podman, image):
        return
    auto_build = os.environ.get("DOLIOS_LANE_AUTO_BUILD", "1").strip().lower() not in ("0", "false", "no", "off")
    containerfile = Path(os.environ.get("DOLIOS_LANE_CONTAINERFILE") or TEST_IMAGE_CONTAINERFILE)
    if auto_build and image == DEFAULT_IMAGE and containerfile.is_file():
        _rebuild_default_image(podman, image, containerfile)
        return
    raise CageError(f"lane cage unavailable: image {image} missing (make test-image)")


def lane_prompt_with_shell_rules(prompt: Path, cage: Path) -> Path:
    """Write SHELL_RULES_PREAMBLE + the lane prompt into the cage dir (the lane's own file is untouched)."""
    out = cage / "lane-prompt.txt"
    body = prompt.read_text(encoding="utf-8", errors="replace")
    out.write_text(SHELL_RULES_PREAMBLE + body, encoding="utf-8")
    out.chmod(0o600)
    return out


def build_grok_argv(args, cage: Path, store: GitStore | None = None) -> tuple[list[str], dict]:
    podman = os.environ.get("DOLIOS_PODMAN", "podman")
    image = os.environ.get("DOLIOS_LANE_IMAGE", DEFAULT_IMAGE)
    wt = Path(args.wt).resolve()
    prompt = Path(args.prompt).resolve()
    grok_real = Path(shutil.which(args.grok) or args.grok).resolve()
    if not grok_real.is_file():
        raise CageError(f"grok binary not found: {args.grok}")
    home = cage / "home"
    grok_home = home / ".grok"
    sock_dir = cage / "sock"
    argv = base_run(podman, image, wt, cage, "none", store, getattr(args, "quarantine_slug", "") or "")
    argv += [f"--volume={prompt}:{prompt}:ro", f"--volume={grok_real}:{grok_real}:ro",
             f"--volume={SCRIPT_DIR / 'lane_uds_forward.py'}:{SCRIPT_DIR / 'lane_uds_forward.py'}:ro",
             f"--volume={sock_dir}:{sock_dir}:rw",
             f"--env=GROK_HOME={grok_home}", f"--env=DOLIOS_CAGE_PROXY_SOCK={sock_dir / 'egress.sock'}",
             f"--env=DOLIOS_CAGE_FORWARDER={SCRIPT_DIR / 'lane_uds_forward.py'}",
             f"--env=DOLIOS_CAGE_PROXY_PORT={PROXY_PORT}",
             f"--env=HTTPS_PROXY=http://127.0.0.1:{PROXY_PORT}", f"--env=HTTP_PROXY=http://127.0.0.1:{PROXY_PORT}",
             f"--env=https_proxy=http://127.0.0.1:{PROXY_PORT}", f"--env=http_proxy=http://127.0.0.1:{PROXY_PORT}",
             "--env=NO_PROXY=", "--env=no_proxy=", "--env=GROK_WORKFLOWS=0", "--env=GROK_SUBAGENTS=0"]
    cred = "none"
    if os.environ.get("XAI_API_KEY"):
        argv.append("--env=XAI_API_KEY")  # by name: the value is never on a command line or in a log
        cred = "env"
    else:
        auth = Path(os.environ.get("DOLIOS_LANE_GROK_AUTH") or Path.home() / ".grok" / "auth.json")
        if auth.exists():
            argv.append(f"--volume={auth}:{grok_home / 'auth.json'}:ro")
            cred = "auth-file-ro"
    entry = str(SCRIPT_DIR / "lane_cage_entry.sh")
    gargs = grok_args(args.kind, str(grok_real), wt, prompt, args.max_turns)
    if SHELL_TOOLS and "run_terminal_cmd" in tools_for_kind(args.kind):
        prompt = lane_prompt_with_shell_rules(prompt, cage)
        gargs[gargs.index("--prompt-file") + 1] = str(prompt)
        argv += [f"--volume={prompt}:{prompt}:ro"]
    argv += [image, entry] + gargs
    return argv, {"credential": cred, "image": image}


def _ensure_private_cage_dir(path: Path) -> Path:
    """Create or reuse path as mode 0700 owned by this uid.

    /tmp is shared. A planted symlink must not be followed, and a directory
    owned by another user must not be used: both let that user swap the cage.
    mkdir applies umask, so a directory this uid created is chmod'd to 0700.
    """
    uid = os.getuid()
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise CageError(f"lane cage dir {path} unavailable: {exc}") from exc
    else:
        # mkdir does not follow a final symlink (that is FileExistsError).
        try:
            os.chmod(path, 0o700)
        except OSError as exc:
            raise CageError(f"lane cage dir {path} could not be made mode 0700") from exc
    try:
        fd = os.open(os.fspath(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise CageError(
            f"lane cage dir {path} is not a private directory owned by uid {uid}"
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
            raise CageError(
                f"lane cage dir {path} is not a private directory owned by uid {uid}"
            )
        if stat.S_IMODE(st.st_mode) != 0o700:
            try:
                os.fchmod(fd, 0o700)
            except OSError as exc:
                raise CageError(f"lane cage dir {path} could not be made mode 0700") from exc
            st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
            raise CageError(f"lane cage dir {path} is not mode 0700 owned by uid {uid}")
        try:
            listed = os.lstat(path)
        except OSError as exc:
            raise CageError(
                f"lane cage dir {path} is not a private directory owned by uid {uid}"
            ) from exc
        swapped = (
            stat.S_ISLNK(listed.st_mode)
            or not stat.S_ISDIR(listed.st_mode)
            or listed.st_ino != st.st_ino
            or listed.st_dev != st.st_dev
            or listed.st_uid != uid
        )
        if swapped:
            raise CageError(
                f"lane cage dir {path} is not a private directory owned by uid {uid}"
            )
    finally:
        os.close(fd)
    return path


def prepare_cage(root: Path) -> Path:
    # The short-socket fallback lives on shared /tmp. Never mkdir(exist_ok)
    # there: that follows a planted symlink and accepts another user's dir.
    if root.parent == Path("/tmp") and root.name == f"dolios-lane-cages-{os.getuid()}":
        tmp = os.stat("/tmp")
        if not stat.S_ISDIR(tmp.st_mode) or (tmp.st_mode & stat.S_ISVTX) == 0:
            raise CageError("lane cage short socket dir refused: /tmp is not a sticky directory")
        root = _ensure_private_cage_dir(root)
    else:
        root.mkdir(parents=True, exist_ok=True)
    cage = Path(tempfile.mkdtemp(prefix="cage-", dir=root))
    (cage / "home" / ".grok").mkdir(parents=True)
    (cage / "home" / ".grok" / "config.toml").write_text(GROK_HOME_CONFIG, encoding="utf-8")
    (cage / "sock").mkdir()
    os.chmod(cage, 0o700)
    return cage


SOCK_PATH_MAX = 100


def cage_root(wt: Path) -> Path:
    if os.environ.get("DOLIOS_LANE_CAGE_DIR"):
        return Path(os.environ["DOLIOS_LANE_CAGE_DIR"])
    # Outside the worktree (the agent must not see its own cage) and short
    # enough for a unix socket path.
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    root = Path(base) / "dolios-lane-cages"
    # An AF_UNIX path holds ~107 bytes. Inside the lane cage there is no
    # XDG_RUNTIME_DIR, so TMPDIR (a run dir under the worktree) is the base and
    # the egress socket path can overflow. Fall back to a short private dir.
    if len(str(root / "cage-xxxxxxxx" / "sock" / "egress.sock")) > SOCK_PATH_MAX:
        root = Path("/tmp") / f"dolios-lane-cages-{os.getuid()}"
    return root


def cmd_grok(args) -> int:
    wt = Path(args.wt).resolve()
    cage = prepare_cage(cage_root(wt))
    store = None
    rc = 0
    printed = False
    try:
        store = prepare_git_store(wt, cage)
        argv, meta = build_grok_argv(args, cage, store)
        if args.print:
            print(json.dumps({"argv": argv, **meta}))
            printed = True
        else:
            if store is not None:
                activate_git_store(store)
            preflight(argv[0], meta["image"])
            allow = [a.strip().lower() for a in os.environ.get("DOLIOS_LANE_EGRESS_ALLOW", DEFAULT_ALLOW).split(",") if a.strip()]
            egress_log = Path(args.egress_log) if args.egress_log else cage / "egress.log"
            proxy = EgressProxy(cage / "sock" / "egress.sock", allow, egress_log)
            proxy.start()
            print(f"lane-cage: kind={args.kind} image={meta['image']} network=none egress={','.join(allow)} "
                  f"credential={meta['credential']} tools={','.join(tools_for_kind(args.kind))}", file=sys.stderr)
            try:
                rc = subprocess.run(argv, timeout=args.timeout).returncode
            except subprocess.TimeoutExpired:
                print("lane-cage: timeout", file=sys.stderr)
                rc = 124
            finally:
                proxy.close()
    except CageError as exc:
        _print_cage_error(exc)
        rc = 2
    finally:
        try:
            if store is not None and not printed:
                try:
                    finalize_git_store(store, cage_ok=(rc == 0))
                except GitStoreError as exc:
                    _print_cage_error(exc)
                    if rc == 0:
                        rc = 2
        finally:
            shutil.rmtree(cage, ignore_errors=True)
    return rc


def cmd_exec(args) -> int:
    wt = Path(args.wt).resolve()
    cage = prepare_cage(cage_root(wt))
    store = None
    rc = 0
    printed = False
    try:
        podman = os.environ.get("DOLIOS_PODMAN", "podman")
        image = os.environ.get("DOLIOS_LANE_IMAGE", DEFAULT_IMAGE)
        store = prepare_git_store(wt, cage)
        argv = base_run(podman, image, wt, cage, "none", store)
        for ro in args.ro:
            p = Path(ro).resolve()
            argv.append(f"--volume={p}:{p}:ro")
        cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
        if not cmd:
            raise CageError("exec needs a command after --")
        argv += [image, str(SCRIPT_DIR / "lane_cage_entry.sh"), *cmd]
        if args.print:
            print(json.dumps({"argv": argv}))
            printed = True
        else:
            if store is not None:
                activate_git_store(store)
            preflight(podman, image)
            rc = subprocess.run(argv, timeout=args.timeout).returncode
    except CageError as exc:
        _print_cage_error(exc)
        rc = 2
    finally:
        try:
            if store is not None and not printed:
                try:
                    finalize_git_store(store, cage_ok=(rc == 0))
                except GitStoreError as exc:
                    _print_cage_error(exc)
                    if rc == 0:
                        rc = 2
        finally:
            shutil.rmtree(cage, ignore_errors=True)
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Confined lane runner (rootless podman).")
    sub = ap.add_subparsers(dest="cmd_name", required=True)
    g = sub.add_parser("grok")
    g.add_argument("--kind", required=True, choices=sorted(KIND_GROUPS))
    g.add_argument("--wt", required=True)
    g.add_argument("--quarantine-slug", default="",
                   help="mount only <quarantine root>/<slug> read-only (the lane's prefetched tree)")
    g.add_argument("--prompt", required=True)
    g.add_argument("--grok", default=os.environ.get("DOLIOS_GROK_BIN", "grok"))
    g.add_argument("--max-turns", type=int, default=250)
    g.add_argument("--timeout", type=int, default=7200)
    g.add_argument("--egress-log", default="")
    g.add_argument("--print", action="store_true")
    e = sub.add_parser("exec")
    e.add_argument("--wt", required=True)
    e.add_argument("--ro", action="append", default=[])
    e.add_argument("--timeout", type=int, default=3600)
    e.add_argument("--print", action="store_true")
    e.add_argument("cmd", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    return cmd_grok(args) if args.cmd_name == "grok" else cmd_exec(args)


if __name__ == "__main__":
    raise SystemExit(main())
