"""Small helpers shared by the lane prefetch tests."""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


def pid_gone(pid: int, wait: float = 3.0) -> bool:
    """True once pid is dead (a zombie awaiting its reaper counts as dead)."""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            return True
        if state in ("Z", "X"):
            return True
        time.sleep(0.05)
    return False


def private_tmp(case, prefix: str) -> Path:
    """A fresh temp dir for `case`, immune to what other modules left in the one test process.

    Under one-process `unittest discover`, another module can leave TMPDIR, tempfile.tempdir or HOME
    pointing inside a worktree. That makes the quarantine's own refusals (destination inside a git
    worktree or the current directory, root under a system dir) fire on a perfectly good test root.
    So: no TMPDIR, the default temp dir, a fake HOME under the temp dir, and no exported quarantine
    dir, all restored at cleanup. The dir itself is removed at cleanup (prefetched trees are read-only).
    """
    for var in ("TMPDIR", "DOLIOS_QUARANTINE_DIR"):
        os.environ.pop(var, None)
    p_tmp = patch.object(tempfile, "tempdir", None)
    p_tmp.start()
    case.addCleanup(p_tmp.stop)
    td = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))
    home = td / "fake-home"
    home.mkdir()
    p_home = patch.dict(os.environ, {"HOME": str(home)})
    p_home.start()
    case.addCleanup(p_home.stop)
    case.addCleanup(rm_tree, td)
    return td


def rm_tree(path) -> None:
    import shutil
    for d, _subs, _files in os.walk(path):
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)
