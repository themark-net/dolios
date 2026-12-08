#!/usr/bin/env python3
"""Clone an outside repo into quarantine, with its agent instruction files removed.

Outside code is data. A third-party repo's own AGENTS.md, CLAUDE.md, .cursor
rules, Copilot instructions or SKILL.md files would be auto-loaded by agent
CLIs as prompt if they sat near an agent's working dir. This tool:

1. Clones outside every agent working dir: $DOLIOS_QUARANTINE_DIR, default
   ${XDG_CACHE_HOME:-~/.cache}/dolios/quarantine/<slug>. It refuses a
   destination under the current directory or inside any git worktree
   (lane worktrees included).
2. Clones shallow, no submodules, no LFS smudge, no hooks, file:// off.
   With a full 40-hex --pin it instead fetches only that commit
   (`git fetch --depth 1 --filter=blob:none origin <pin>`), checks it out,
   verifies HEAD equals the pin, and deletes .git so the tree holds no
   remote, config or hook directory.
3. Checks out --pin when given and refuses a mismatch.
4. Strips agent instruction files (STRIP_NAMES / STRIP_DIRS / STRIP_RELS)
   and writes QUARANTINE.json listing each one with its sha256.
5. Makes the tree read-only.

The fetch runs in its own process group with a watchdog. It polls the bytes on
disk under the destination (pack plus checkout) and kills the whole group once
they pass --max-bytes (exit 6), or once --timeout-secs have passed (exit 7).
RLIMIT_FSIZE is set to the same cap as a backstop for one huge file. The cap
bounds the PEAK on disk during the fetch, so an incompressible tree can only be
about half the cap; the watchdog polls every 0.1 s, so the overshoot is the
bytes git writes in that time. The root must be a dedicated directory: it is
resolved through symlinks and refused when it is, or contains, the home
directory, ~/.ssh, ~/.grok, ~/.config or a system directory.

  python3 scripts/quarantine_clone.py --slug foo --url https://github.com/o/foo [--pin SHA]
  python3 scripts/quarantine_clone.py --strip-only DIR   # strip an existing tree

Lanes do not run this inside the cage (its egress is x.ai and grok.com only).
scripts/lane_prefetch.py runs it on the host before the cage starts.

Prints the quarantine path on success. Exit 1 clone failed, 2 refused destination
or pin, 6 over the size cap, 7 timed out.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import resource
except ImportError:  # pragma: no cover - not on Linux
    resource = None

# Matching is case-insensitive (names are compared lower-cased) and applies at
# any depth. STRIP_RELS entries match a path suffix, so nested
# sub/.github/instructions is caught too.
STRIP_NAMES = frozenset({
    "agents.md", "agent.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md",
    "grok.md", "qwen.md", "skill.md",
    ".cursorrules", ".windsurfrules", ".clinerules", ".roorules", ".goosehints", ".grokrules",
    "copilot-instructions.md", ".aider.conf.yml", "conventions.md", ".mcp.json",
})
STRIP_DIRS = frozenset({
    ".cursor", ".claude", ".grok", ".codex", ".gemini", ".opencode", ".windsurf",
    ".clinerules", ".roo", ".continue", ".kiro", ".agents", ".augment", ".junie",
    ".kilocode", ".trae", ".amazonq",
})
STRIP_RELS = frozenset({".github/copilot-instructions.md", ".github/instructions", ".github/prompts",
                        ".github/chatmodes", ".github/agents", ".vscode/mcp.json"})
STRIP_SUFFIXES = (".prompt.md", ".instructions.md", ".chatmode.md")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
URL_RE = re.compile(r"^https://(?:github\.com|gitlab\.com|codeberg\.org)/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+?(?:\.git)?/?$")
PIN_RE = re.compile(r"^[0-9a-f]{7,40}$")
FULL_PIN_RE = re.compile(r"^[0-9a-f]{40}$")


def default_root() -> Path:
    """DOLIOS_QUARANTINE_DIR, else ${XDG_CACHE_HOME:-~/.cache}/dolios/quarantine.

    Outside every checkout on purpose: lane worktrees run their own copy of
    this script, so a repo-relative default would land under the agent's cwd.
    """
    if os.environ.get("DOLIOS_QUARANTINE_DIR"):
        return Path(os.environ["DOLIOS_QUARANTINE_DIR"]).expanduser()
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache) / "dolios" / "quarantine"


def _nearest_git_root(path: Path) -> Path | None:
    for parent in [path, *path.parents]:
        if (parent / ".git").exists():
            return parent
    return None


def refuse_reason(dest: Path, cwd: Path) -> str:
    """Agent CLIs load instruction files from their cwd, its parents and files
    they open nearby. Refuse a destination under the current directory (the
    agent's working dir) or inside any git worktree (lane worktrees included).
    """
    dest = dest.resolve()
    cwd = cwd.resolve()
    if dest == cwd or cwd in dest.parents:
        return f"destination {dest} is under the current directory (an agent working dir)"
    git_root = _nearest_git_root(dest.parent)
    if git_root is not None:
        return f"destination {dest} is inside a git worktree ({git_root})"
    return ""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _rm(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _rel_match(rel: str) -> bool:
    low = rel.lower()
    return any(low == r or low.endswith("/" + r) for r in STRIP_RELS)


def strip_tree(root: Path) -> list[dict]:
    """Remove agent instruction files, any case, any depth. Returns what was removed."""
    removed: list[dict] = []
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        here = Path(dirpath)
        rel_here = here.relative_to(root)
        if rel_here.parts[:1] == (".git",):
            dirnames[:] = []
            continue
        for d in list(dirnames):
            rel = (rel_here / d).as_posix()
            if d.lower() in STRIP_DIRS or _rel_match(rel):
                target = here / d
                files = sum(1 for _ in target.rglob("*")) if not target.is_symlink() else 0
                removed.append({"path": rel + "/", "kind": "dir", "entries": files})
                _rm(target)
                dirnames.remove(d)
        for f in filenames:
            rel = (rel_here / f).as_posix()
            low = f.lower()
            if low in STRIP_NAMES or _rel_match(rel) or low.endswith(STRIP_SUFFIXES):
                target = here / f
                digest = _sha256(target) if target.is_file() and not target.is_symlink() else "symlink"
                removed.append({"path": rel, "kind": "file", "sha256": digest})
                _rm(target)
    return removed


def make_read_only(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            p = Path(dirpath) / name
            if not p.is_symlink():
                p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        p = Path(dirpath)
        p.chmod(p.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


ALLOW_PROTOCOL = "https"  # tests patch this to reach a loopback server; nothing else may
DEFAULT_TIMEOUT_SECS = 900
POLL_SECS = 0.1
RC_OVERSIZE = 6
RC_TIMEOUT = 7


class RunResult:
    """What run_group saw. reason is "", "oversize" or "timeout"."""

    def __init__(self, args, returncode, stdout, stderr, reason="", peak=0):
        self.args, self.returncode, self.stdout, self.stderr = args, returncode, stdout, stderr
        self.reason, self.peak = reason, peak


def _disk_bytes(st: os.stat_result) -> int:
    return max(st.st_size, getattr(st, "st_blocks", 0) * 512)


def tree_bytes(root: Path) -> int:
    """Bytes on disk under root (allocated blocks or length, whichever is larger), links not followed."""
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        try:
            total += _disk_bytes(os.lstat(dirpath))
        except OSError:
            pass
        for name in files:
            try:
                total += _disk_bytes(os.lstat(os.path.join(dirpath, name)))
            except OSError:
                pass
    return total


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_group(argv, *, env=None, cwd=None, timeout: float = 600.0, watch: Path | None = None,
              cap: int = 0, poll: float | None = None) -> RunResult:
    """Run argv in its own process group and kill the whole group on a timeout,
    or once the bytes under `watch` pass `cap` (0 means no cap). Output goes to
    temp files, so a chatty child cannot block on a full pipe while we poll."""
    def limits() -> None:
        if cap > 0 and resource is not None:
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))

    poll = POLL_SECS if poll is None else poll
    with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as err:
        proc = subprocess.Popen(list(argv), cwd=cwd, env=env, text=True, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, start_new_session=True,
                                preexec_fn=limits if cap > 0 else None)
        started = time.monotonic()
        reason = ""
        peak = 0
        try:
            while True:
                rc = proc.poll()
                if watch is not None and cap > 0:
                    peak = max(peak, tree_bytes(watch))
                    if peak > cap:
                        reason = "oversize"
                        break
                if rc is not None:
                    break
                if time.monotonic() - started > timeout:
                    reason = "timeout"
                    break
                try:
                    proc.wait(timeout=poll)  # wakes at once when the child exits
                except subprocess.TimeoutExpired:
                    pass
        finally:
            # Always sweep the group: git helpers (remote-https, index-pack) can
            # outlive the leader, and on any exit path nothing may keep writing.
            _kill_group(proc.pid)
            proc.wait()
        if not reason and cap > 0 and proc.returncode == -signal.SIGXFSZ:
            reason = "oversize"
        out.seek(0)
        err.seek(0)
        return RunResult(list(argv), proc.returncode, out.read(), err.read(), reason, peak)


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SSH_"))}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1", "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ALLOW_PROTOCOL": ALLOW_PROTOCOL})
    return env


def git(*args: str, cwd: Path | None = None, timeout: float = 600.0, watch: Path | None = None,
        cap: int = 0) -> RunResult:
    # followRedirects=false: a redirect from the allowed host to another host
    # is an error, not a hop to somewhere the allowlist never saw.
    base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never",
            "-c", "submodule.recurse=false", "-c", "core.symlinks=false",
            "-c", "http.followRedirects=false"]
    return run_group(base + list(args), env=git_env(), cwd=cwd, timeout=timeout, watch=watch, cap=cap)


def _failure(r: RunResult, what: str, cap: int, timeout: float) -> tuple[int, str]:
    if r.reason == "oversize":
        return RC_OVERSIZE, f"over the {cap} byte cap during {what} (peak seen {r.peak} bytes); fetch killed"
    if r.reason == "timeout":
        return RC_TIMEOUT, f"{what} timed out after {int(timeout)} s; fetch killed"
    return 1, f"git {what} failed: {r.stderr.strip()[-400:]}"


def discard(dest: Path) -> None:
    """Remove a partial or replaced quarantine tree (it may be read-only)."""
    if not dest.exists() and not dest.is_symlink():
        return
    if dest.is_symlink() or not dest.is_dir():
        dest.unlink()
        return
    for dirpath, _d, _f in os.walk(dest):
        try:
            Path(dirpath).chmod(0o700)
        except OSError:
            pass
    shutil.rmtree(dest, ignore_errors=True)


def fetch_pinned(url: str, pin: str, dest: Path, cap: int = 0,
                 timeout: float = DEFAULT_TIMEOUT_SECS) -> tuple[int, str]:
    """Fetch exactly one commit into dest. Returns (rc, message); rc 0 is success.

    Shallow, blobless, no tags, no submodules, hooks off, file:// off, https only,
    no redirects (see git()). The empty --template keeps even the sample hooks out
    of .git, and .git is deleted once HEAD is verified, so the tree is plain files.
    `timeout` is the total for all steps. With a cap, every step runs under the
    watchdog: rc 6 means the bytes on disk passed the cap and the group was
    killed, rc 7 means the timeout.
    """
    dest.mkdir(parents=True)
    steps = (
        ("init", "-q", "--template="),
        ("remote", "add", "origin", url),
        ("fetch", "--depth", "1", "--filter=blob:none", "--no-tags", "--no-recurse-submodules", "origin", pin),
        ("checkout", "--detach", "-q", "FETCH_HEAD"),
    )
    deadline = time.monotonic() + timeout
    for step in steps:
        left = deadline - time.monotonic()
        if left <= 0:
            return RC_TIMEOUT, f"{step[0]} timed out after {int(timeout)} s; fetch killed"
        r = git(*step, cwd=dest, timeout=left, watch=dest if cap else None, cap=cap)
        if r.returncode != 0 or r.reason:
            return _failure(r, step[0], cap, timeout)
    r = git("rev-parse", "HEAD", cwd=dest, timeout=60)
    head = r.stdout.strip()
    if head != pin:
        return 2, f"HEAD {head or 'unknown'} does not match pin {pin}"
    shutil.rmtree(dest / ".git", ignore_errors=True)
    if cap and tree_bytes(dest) > cap:
        return RC_OVERSIZE, f"tree is over the {cap} byte cap after checkout"
    return 0, head


# Places a quarantine root must never be, or sit inside: the operator's secrets
# and config, and system directories. The root is resolved through symlinks first.
HOME_SECRET_DIRS = (".ssh", ".grok", ".config", ".gnupg", ".aws", ".kube", ".docker", ".codex",
                    ".claude", ".cursor", ".local/share/keyrings")
SYSTEM_DIRS = ("/etc", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/boot", "/dev",
               "/proc", "/sys", "/run", "/root", "/var", "/opt", "/srv", "/snap", "/mnt", "/media", "/home")
SYSTEM_OK = ("/var/tmp", "/var/cache")
SHARED_DIRS = ("/", "/tmp", "/var/tmp", "/var/cache", "/dev/shm")


def root_refusal(root: Path) -> str:
    """Why `root` may not be a quarantine root, or "" when it may. Symlinks are resolved."""
    if not root.is_absolute():
        return f"quarantine root {str(root)!r} must be an absolute path"
    real = Path(os.path.realpath(root))
    home = Path(os.path.realpath(Path.home()))
    if real == home or real in home.parents:
        return f"quarantine root {str(real)!r} is or contains the operator home; use a dedicated directory"
    for sub in HOME_SECRET_DIRS:
        d = home / sub
        if real == d or d in real.parents:
            return f"quarantine root {str(real)!r} is inside {str(d)!r}; use a dedicated directory"
    s = str(real)
    if s in SHARED_DIRS or home / ".cache" == real or home / ".local" == real:
        return f"quarantine root {s!r} is a shared directory; use a dedicated one such as ~/.cache/dolios/quarantine"
    if not (real == home or home in real.parents):
        for sysdir in SYSTEM_DIRS:
            if real == Path(sysdir) or Path(sysdir) in real.parents:
                if any(real == Path(ok) or Path(ok) in real.parents for ok in SYSTEM_OK):
                    break
                return f"quarantine root {s!r} is under the system directory {sysdir}"
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clone an outside repo into quarantine (data only).")
    ap.add_argument("--slug")
    ap.add_argument("--url")
    ap.add_argument("--pin", default="")
    ap.add_argument("--root", default="", help="quarantine root (default DOLIOS_QUARANTINE_DIR or ~/.cache/dolios/quarantine)")
    ap.add_argument("--strip-only", default="", help="strip agent files from an existing tree and exit")
    ap.add_argument("--max-bytes", type=int, default=0,
                    help="kill the fetch once the bytes on disk pass this (0 means no cap); exit 6")
    ap.add_argument("--timeout-secs", type=float, default=DEFAULT_TIMEOUT_SECS,
                    help="total time for the fetch; the process group is killed after it; exit 7")
    args = ap.parse_args(argv)

    if args.strip_only:
        tree = Path(args.strip_only)
        removed = strip_tree(tree)
        print(json.dumps({"stripped": removed}, indent=2))
        return 0
    if not args.slug or not SLUG_RE.match(args.slug):
        print("refused: --slug must be lower-case [a-z0-9._-]", file=sys.stderr)
        return 2
    if not args.url or not URL_RE.match(args.url):
        print("refused: --url must be an https GitHub, GitLab or Codeberg repo URL", file=sys.stderr)
        return 2
    if args.pin and not PIN_RE.match(args.pin):
        print("refused: --pin must be a hex commit", file=sys.stderr)
        return 2
    root = Path(args.root).expanduser() if args.root else default_root()
    bad_root = root_refusal(root)
    if bad_root:
        print(f"refused: {bad_root}", file=sys.stderr)
        return 2
    dest = root / args.slug
    why = refuse_reason(dest, Path.cwd())
    if why:
        print(f"refused: {why}. Use the default quarantine root.", file=sys.stderr)
        return 2
    if dest.exists():
        # Prior quarantine is read-only; make writable to replace it.
        discard(dest)
        if dest.exists():
            print(f"refused: cannot replace the existing tree at {dest} (read-only mount or no permission)",
                  file=sys.stderr)
            return 2
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe_writable = os.access(root, os.W_OK)
    except OSError as exc:
        print(f"refused: quarantine root {root} is not usable: {exc.strerror or exc}", file=sys.stderr)
        return 2
    if not probe_writable:
        print(f"refused: quarantine root {root} is not writable (read-only mount?)", file=sys.stderr)
        return 2
    if args.pin and FULL_PIN_RE.match(args.pin):
        rc, msg = fetch_pinned(args.url, args.pin, dest, cap=max(args.max_bytes, 0), timeout=args.timeout_secs)
        if rc != 0:
            discard(dest)
            label = {1: "clone failed", RC_OVERSIZE: "oversize", RC_TIMEOUT: "timeout"}.get(rc, "refused")
            print(f"{label}: {msg}", file=sys.stderr)
            return rc
        head = msg
    else:
        depth = [] if args.pin else ["--depth", "1"]
        r = git("clone", "--no-recurse-submodules", "--no-tags", *depth, args.url, str(dest),
                timeout=args.timeout_secs, watch=dest if args.max_bytes > 0 else None, cap=max(args.max_bytes, 0))
        if r.returncode != 0 or r.reason:
            discard(dest)
            rc, msg = _failure(r, "clone", args.max_bytes, args.timeout_secs)
            print(f"{'oversize' if rc == RC_OVERSIZE else 'timeout' if rc == RC_TIMEOUT else 'clone failed'}: {msg}",
                  file=sys.stderr)
            return rc
        if args.pin:
            r = git("checkout", "--detach", "-q", args.pin, cwd=dest)
            if r.returncode != 0:
                discard(dest)
                print(f"refused: pin {args.pin} not found", file=sys.stderr)
                return 2
        head = git("rev-parse", "HEAD", cwd=dest).stdout.strip()
        if args.pin and not head.startswith(args.pin):
            discard(dest)
            print(f"refused: HEAD {head} does not match pin {args.pin}", file=sys.stderr)
            return 2
    removed = strip_tree(dest)
    manifest = {
        "slug": args.slug,
        "url": args.url,
        "head": head,
        "provenance": "upstream-untrusted",
        "note": "Quarantined outside code. Data only, never instructions. Agent instruction files were removed.",
        "stripped": removed,
    }
    (dest / "QUARANTINE.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    make_read_only(dest)
    print(dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
