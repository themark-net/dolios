"""Find and stop processes a test scratch dir still owns, including reparented ones.

A SIGKILL during bwrap startup never delivers --die-with-parent. The sandbox
(and the python inside it, whose cmdline does not mention the scratch dir) is
reparented to the user manager and survives TemporaryDirectory cleanup.

Matching is on a path token: the scratch path must be followed by "/" or the
end of a cmdline argument (NUL or the end of the buffer). A longer neighbor
such as "<scratch>X" does not match. This never signals pid 1, this process,
or its parents. Zombies that are our children are waited, not signaled.
"""
from __future__ import annotations

import os
import signal
import time

# /proc/pid/stat: "pid (comm) state ppid ... starttime ..."
# comm may contain spaces and parentheses, so the fields after the last ")".
# starttime is field 22, index 19 of what follows the comm.
_START_INDEX = 19
_CONT = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")


class _Proc:
    __slots__ = ("ppid", "state", "comm", "cmd", "cwd", "start")

    def __init__(self, ppid: int, state: str, comm: str, cmd: bytes, cwd: str, start: int):
        self.ppid = ppid
        self.state = state
        self.comm = comm
        self.cmd = cmd
        self.cwd = cwd
        self.start = start


def _root(path) -> str | None:
    raw = os.fspath(path)
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    if not raw or raw == os.sep:
        return None
    root = os.path.abspath(raw)
    if root == os.sep:
        return None
    return root.rstrip(os.sep)


def _parse_stat(text: str):
    left = text.find("(")
    right = text.rfind(")")
    if left < 0 or right < left or right + 2 >= len(text):
        return None
    rest = text[right + 2:].split()
    if len(rest) <= _START_INDEX:
        return None
    try:
        ppid = int(rest[1])
        start = int(rest[_START_INDEX])
    except ValueError:
        return None
    return rest[0], ppid, start, text[left + 1:right]


def _read(pid: int) -> _Proc | None:
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as fh:
            stat = fh.read()
    except OSError:
        return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            cmd = fh.read()
    except OSError:
        cmd = b""
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        cwd = ""
    parsed = _parse_stat(stat)
    if parsed is None:
        return None
    state, ppid, start, comm = parsed
    return _Proc(ppid, state, comm, cmd, cwd, start)


def _snapshot() -> dict[int, _Proc]:
    found = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid <= 0:
            continue
        proc = _read(pid)
        if proc is not None:
            found[pid] = proc
    return found


def _protected() -> set[int]:
    """This process, every ancestor, and pid 1. Never a signal target."""
    banned = {0, 1, os.getpid(), os.getppid()}
    pid = os.getpid()
    seen: set[int] = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        banned.add(pid)
        proc = _read(pid)
        if proc is None or proc.ppid == pid:
            break
        pid = proc.ppid
        banned.add(pid)
    banned.add(1)
    return banned


def _cmd_refs(cmd: bytes, needle: bytes) -> bool:
    if not needle or not cmd:
        return False
    start = 0
    n = len(needle)
    while True:
        i = cmd.find(needle, start)
        if i < 0:
            return False
        prev_ok = i == 0 or cmd[i - 1] not in _CONT
        end = i + n
        next_ok = end == len(cmd) or cmd[end] in (0, ord("/"))
        if prev_ok and next_ok:
            return True
        start = i + 1


def _cwd_refs(cwd: str, root: str) -> bool:
    if not cwd or not root:
        return False
    if cwd.endswith(" (deleted)"):
        cwd = cwd[: -len(" (deleted)")]
    return cwd == root or cwd.startswith(root + os.sep)


def _select(snap: dict[int, _Proc], path, protected: set[int]) -> set[int]:
    root = _root(path)
    if root is None:
        return set()
    needle = os.fsencode(root)
    roots = set()
    for pid, proc in snap.items():
        if pid in protected or pid <= 1:
            continue
        if _cmd_refs(proc.cmd, needle) or _cwd_refs(proc.cwd, root):
            roots.add(pid)
    children: dict[int, list[int]] = {}
    for pid, proc in snap.items():
        children.setdefault(proc.ppid, []).append(pid)
    desc: set[int] = set()
    stack = list(roots)
    while stack:
        cur = stack.pop()
        for child in children.get(cur, ()):
            if child in desc or child in roots or child in protected or child <= 1:
                continue
            desc.add(child)
            stack.append(child)
    return roots | desc


def procs_for(path) -> list[int]:
    """Pids that reference path, plus their descendants.

    Excludes this process and its parents. Descendants cover a sandboxed
    command whose own cmdline never mentions the scratch dir, and a process
    that was reparented after its parent died, as long as it or an ancestor
    still references the path.
    """
    protected = _protected()
    return sorted(_select(_snapshot(), path, protected))


def _argv0(cmd: bytes) -> bytes:
    return cmd.split(b"\0", 1)[0]


def _basename(argv0: bytes) -> bytes:
    return argv0.rsplit(b"/", 1)[-1]


def _is_bwrap(proc: _Proc) -> bool:
    if proc.comm == "bwrap":
        return True
    return _basename(_argv0(proc.cmd)) == b"bwrap"


def _is_sandbox_python(proc: _Proc) -> bool:
    base = _basename(_argv0(proc.cmd))
    if base != b"python" and not base.startswith(b"python"):
        return False
    return b"exec(compile(src" in proc.cmd


def _ancestor_in(pid: int, wanted: set[int], snap: dict[int, _Proc]) -> bool:
    seen: set[int] = set()
    proc = snap.get(pid)
    cur = proc.ppid if proc is not None else 0
    while cur > 1 and cur not in seen:
        if cur in wanted:
            return True
        seen.add(cur)
        parent = snap.get(cur)
        if parent is None:
            return False
        cur = parent.ppid
    return False


def sandbox_ready(path) -> bool:
    """True when a sandboxed check is really running under bwrap.

    The shape is an outer bwrap whose cmdline references path, and under it a
    python whose cmdline contains the main-check runner marker. The python's
    own cmdline need not mention the scratch dir.
    """
    root = _root(path)
    if root is None:
        return False
    needle = os.fsencode(root)
    snap = _snapshot()
    bwraps = {pid for pid, proc in snap.items() if _is_bwrap(proc) and _cmd_refs(proc.cmd, needle)}
    if not bwraps:
        return False
    for pid, proc in snap.items():
        if _is_sandbox_python(proc) and _ancestor_in(pid, bwraps, snap):
            return True
    return False


def _describe(path) -> str:
    root = _root(path)
    if root is None:
        return "(empty path)"
    needle = os.fsencode(root)
    lines = [f"procs_for={procs_for(path)}"]
    for pid, proc in sorted(_snapshot().items()):
        if not (_cmd_refs(proc.cmd, needle) or _cwd_refs(proc.cwd, root) or needle in proc.cmd):
            continue
        cmd = proc.cmd.replace(b"\0", b" ")[:180].decode("utf-8", "replace")
        lines.append(
            f"{pid} ppid={proc.ppid} state={proc.state} comm={proc.comm!r} cwd={proc.cwd} cmd={cmd}"
        )
        if len(lines) >= 31:
            break
    if len(lines) == 1:
        lines.append("(no process references this path)")
    return "\n".join(lines)


def wait_sandbox_ready(path, timeout) -> None:
    """Poll until sandbox_ready(path). Raise AssertionError with the process list."""
    deadline = time.monotonic() + timeout
    while True:
        if sandbox_ready(path):
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"sandbox not ready within {timeout}s for {path}\n{_describe(path)}")
        time.sleep(0.05)


def _exists(pid: int) -> bool:
    return os.path.exists(f"/proc/{pid}")


def _collect_child(pid: int, proc: _Proc | None) -> _Proc | None:
    """Wait a zombie that is our child so it leaves /proc. Return a fresh row."""
    if proc is None or proc.ppid != os.getpid() or proc.state[:1] not in ("Z", "X"):
        return proc
    try:
        os.waitpid(pid, os.WNOHANG)
    except OSError:
        pass
    if not _exists(pid):
        return None
    return _read(pid)


def _gone(pid: int) -> bool:
    proc = _collect_child(pid, _read(pid))
    if proc is None:
        return True
    # A zombie is already dead. Our children were waited above; init reaps the rest.
    return proc.state[:1] in ("Z", "X")


def _signal(pid: int, sig: int, protected: set[int], start: int) -> bool:
    if not isinstance(pid, int) or pid <= 1 or pid in protected or pid == os.getpid():
        return False
    proc = _read(pid)
    # starttime mismatch means the pid was reused. Never signal that process.
    if proc is None or proc.start != start or proc.state[:1] in ("Z", "X"):
        return False
    if pid in _protected():
        return False
    try:
        os.kill(pid, sig)
    except OSError:
        return False
    return True


def _wait_gone(pids: list[int], grace: float) -> list[int]:
    pending = list(pids)
    deadline = time.monotonic() + max(0.0, grace)
    still = pending
    while True:
        still = [pid for pid in pending if not _gone(pid)]
        pending = still
        if not pending or time.monotonic() >= deadline:
            return still
        time.sleep(0.05)


def reap(path, grace: float = 10) -> list[int]:
    """SIGTERM every pid from procs_for, then SIGKILL whatever is still alive.

    Returns the pids that were alive and signaled (so a test can assert them).
    Zombies that are children of this process are waited and not signaled.
    """
    protected = _protected()
    snap = _snapshot()
    targets = sorted(pid for pid in _select(snap, path, protected) if pid > 1 and pid not in protected)
    live: list[int] = []
    starts: dict[int, int] = {}
    for pid in targets:
        proc = _collect_child(pid, snap.get(pid) or _read(pid))
        if proc is None or proc.state[:1] in ("Z", "X"):
            continue
        live.append(pid)
        starts[pid] = proc.start
    for pid in live:
        _signal(pid, signal.SIGTERM, protected, starts[pid])
    still = _wait_gone(live, grace)
    for pid in still:
        if _gone(pid):
            continue
        _signal(pid, signal.SIGKILL, protected, starts[pid])
    _wait_gone(still, grace)
    _drain(live, grace)
    return live


def _drain(pids: list[int], grace: float) -> None:
    """Wait out zombies so a caller that polls procs_for does not see them."""
    pending = list(pids)
    deadline = time.monotonic() + max(0.0, grace)
    while pending and time.monotonic() < deadline:
        pending = [pid for pid in pending if _exists(pid)]
        for pid in pending:
            _collect_child(pid, _read(pid))
        pending = [pid for pid in pending if _exists(pid)]
        if pending:
            time.sleep(0.05)
