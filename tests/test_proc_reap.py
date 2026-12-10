"""Reap scratch-dir processes, including ones a SIGKILL reparented to the user manager.

How this fails: procs_for only walks children of this test, splits /proc/pid/stat
on spaces, or treats the scratch path as a string prefix. A reparented sleeper,
a descendant whose cmdline never mentions the scratch dir, or a neighbor named
"<scratch>X" is then missed or killed. reap can also signal this process when
its cwd is the scratch dir.
How we recover: scan /proc, parse comm up to the last ")", match the path only
when it is followed by "/" or the end of an argument, SIGTERM then SIGKILL,
and never signal pid 1, this process, or its parents.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests._proc_reap import procs_for, reap
from tests.test_integrate_land_card_conflict import _imc, needs_sandbox

_CHAIN = r"""
import ctypes, os, signal, subprocess, sys, time

def _ignore():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

def _comm():
    libc = ctypes.CDLL("libc.so.6")
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(15, b"a b (c)", 0, 0, 0) != 0:
        raise SystemExit("prctl failed")

role = sys.argv[1]
if role == "parent":
    scratch, opid, midfile, src = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
    child = subprocess.Popen(
        [sys.executable, "-c", src, "orphan", scratch, midfile, src],
        start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    open(opid, "w").write(str(child.pid))
elif role == "orphan":
    _ignore()
    midfile, src = sys.argv[3], sys.argv[4]
    subprocess.Popen(
        [sys.executable, "-c", src, "middle", midfile],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    time.sleep(300)
elif role == "middle":
    _ignore()
    _comm()
    midfile = sys.argv[2]
    kid = subprocess.Popen(
        [sys.executable, "-c", "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(300)"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    open(midfile, "w").write("%s %s\n" % (os.getpid(), kid.pid))
    time.sleep(300)
else:
    raise SystemExit("bad role")
"""

_BWRAP_PARENT = r"""
import subprocess, sys, time
scratch, bwrap = sys.argv[1], sys.argv[2]
argv = [bwrap, "--unshare-all", "--die-with-parent", "--new-session",
        "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--chdir", "/tmp",
        "--setenv", "DOLIOS_REAP_SCRATCH", scratch, "/bin/sleep", "120"]
subprocess.Popen(argv, start_new_session=True, cwd="/", stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(120)
"""

_WORKER = r"""
import importlib.util, os, sys
repo, scratch, marker = sys.argv[1], sys.argv[2], sys.argv[3]
os.chdir(scratch)
spec = importlib.util.spec_from_file_location("_proc_reap", repo + "/tests/_proc_reap.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
me, parent = os.getpid(), os.getppid()
found = mod.procs_for(scratch)
if me in found or parent in found or 1 in found:
    raise SystemExit("protected pid selected: %s" % (found,))
killed = mod.reap(scratch)
if me in killed or parent in killed or 1 in killed:
    raise SystemExit("protected pid killed: %s" % (killed,))
open(marker, "w").write("alive\n")
"""

_MIDDLE = r"""
import subprocess, sys
repo, scratch, marker, worker = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
ran = subprocess.run([sys.executable, "-c", worker, repo, scratch, marker], cwd=scratch)
if ran.returncode != 0:
    raise SystemExit(ran.returncode if ran.returncode > 0 else 1)
"""


def _ppid(pid: int) -> int:
    text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.startswith("PPid:"):
            return int(line.split()[1])
    raise AssertionError("no PPid for %s" % pid)


def _alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    right = stat.rfind(")")
    if right < 0:
        return False
    return stat[right + 2:].split()[0][:1] not in ("Z", "X")


def _comm(pid: int) -> str:
    return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()


def _cmdline(pid: int) -> bytes:
    return Path(f"/proc/{pid}/cmdline").read_bytes()


def _clear(path: Path, timeout: float = 2.0) -> list[int]:
    deadline = time.monotonic() + timeout
    left = procs_for(path)
    while left and time.monotonic() < deadline:
        time.sleep(0.05)
        left = procs_for(path)
    return left


class ProcReapTest(unittest.TestCase):
    def test_reap_kills_a_reparented_orphan_and_its_descendants(self):
        # SIGTERM is ignored, so a reap that never SIGKILLs leaves the chain up.
        # The middle comm contains spaces and parentheses; its child does not
        # mention the scratch path and is found only by walking ppid.
        with tempfile.TemporaryDirectory(prefix="dolios-reap-") as raw:
            base = Path(raw)
            scratch = base / "lane"
            scratch.mkdir()
            inner = scratch / "inner"
            inner.mkdir()
            cwd_sleeper = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(300)"],
                cwd=inner, start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            opid = base / "orphan.pid"
            midfile = base / "middle.pid"
            err = base / "err"
            tracked = [cwd_sleeper.pid]
            try:
                self.assertIn(cwd_sleeper.pid, procs_for(scratch))
                self.assertNotIn(os.fsencode(str(scratch)), _cmdline(cwd_sleeper.pid))
                killed = reap(scratch, grace=0.4)
                self.assertIn(cwd_sleeper.pid, killed)
                self.assertFalse(_alive(cwd_sleeper.pid))

                with err.open("w") as fh:
                    parent = subprocess.Popen(
                        [sys.executable, "-c", _CHAIN, "parent", str(scratch), str(opid), str(midfile), _CHAIN],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=fh)
                try:
                    parent.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.kill(parent.pid, signal.SIGKILL)
                    parent.wait(timeout=5)
                    self.fail("orphan parent did not exit")
                self.assertEqual(parent.returncode, 0, err.read_text(encoding="utf-8", errors="replace")[-2000:])
                orphan = int(opid.read_text())
                deadline = time.monotonic() + 3
                while not midfile.exists() and time.monotonic() < deadline:
                    self.assertTrue(_alive(orphan), "orphan died before its child started")
                    time.sleep(0.02)
                self.assertTrue(midfile.exists(), err.read_text(encoding="utf-8", errors="replace")[-2000:])
                middle_s, kid_s = midfile.read_text().split()
                middle, kid = int(middle_s), int(kid_s)
                tracked.extend((orphan, middle, kid))
                self.assertNotEqual(_ppid(orphan), parent.pid)
                self.assertEqual(_comm(middle), "a b (c)")
                self.assertNotIn(os.fsencode(str(scratch)), _cmdline(middle))
                self.assertNotIn(os.fsencode(str(scratch)), _cmdline(kid))
                found = procs_for(scratch)
                self.assertIn(orphan, found)
                self.assertIn(middle, found)
                self.assertIn(kid, found)
                killed = reap(scratch, grace=0.4)
                for pid in (orphan, middle, kid):
                    self.assertIn(pid, killed)
                    self.assertFalse(_alive(pid))
                self.assertEqual(_clear(scratch), [])
            finally:
                reap(scratch, grace=1)
                for pid in tracked:
                    if not _alive(pid):
                        continue
                    try:
                        if b"time.sleep(300)" not in _cmdline(pid):
                            continue
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                try:
                    cwd_sleeper.wait(timeout=5)
                except ChildProcessError:
                    pass

    def test_reap_leaves_an_unrelated_process(self):
        # "<scratch>X" contains the scratch path as a string prefix. A substring
        # or bare startswith match would kill this sleeper.
        with tempfile.TemporaryDirectory(prefix="dolios-reap-") as raw:
            base = Path(raw)
            scratch = base / "lane"
            other = base / "laneX"
            scratch.mkdir()
            other.mkdir()
            sleeper = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(300)", str(other)],
                cwd=other, start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.assertNotIn(sleeper.pid, procs_for(scratch))
                killed = reap(scratch)
                self.assertNotIn(sleeper.pid, killed)
                self.assertIsNone(sleeper.poll())
                self.assertTrue(_alive(sleeper.pid))
            finally:
                os.kill(sleeper.pid, signal.SIGKILL)
                sleeper.wait(timeout=5)

    def test_reap_does_not_kill_the_process_whose_cwd_is_the_scratch(self):
        # The worker's argv and cwd both reference the scratch dir, and its
        # parent argv does too. reap runs in the worker.
        repo = str(Path(__file__).resolve().parents[1])
        with tempfile.TemporaryDirectory(prefix="dolios-reap-") as raw:
            base = Path(raw)
            scratch = base / "scratch"
            scratch.mkdir()
            marker = base / "alive"
            result = subprocess.run(
                [sys.executable, "-c", _MIDDLE, repo, str(scratch), str(marker), _WORKER],
                cwd=base, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(marker.read_text(encoding="utf-8"), "alive\n")
            self.assertTrue(_alive(os.getpid()))

    @needs_sandbox
    def test_reap_clears_bwrap_whether_or_not_the_parent_kill_orphaned_it(self):
        bwrap = _imc().bwrap_path()
        self.assertTrue(bwrap)
        with tempfile.TemporaryDirectory(prefix="dolios-reap-") as raw:
            scratch = Path(raw)
            try:
                self._bwrap_established(scratch, bwrap)
                self._bwrap_killed_immediately(scratch, bwrap)
            finally:
                time.sleep(0.3)
                reap(scratch, grace=1)
                time.sleep(0.3)
                reap(scratch, grace=1)

    def _bwrap_parent(self, scratch: Path, bwrap: str) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-c", _BWRAP_PARENT, str(scratch), bwrap],
            start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _stop(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def _bwrap_established(self, scratch: Path, bwrap: str) -> None:
        proc = self._bwrap_parent(scratch, bwrap)
        sleep_pid = None
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                self.assertIsNone(proc.poll(), "bwrap parent exited before the sandbox was up")
                for pid in procs_for(scratch):
                    if _alive(pid) and _comm(pid) == "sleep":
                        sleep_pid = pid
                        break
                if sleep_pid is not None:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(sleep_pid, "sleep inside bwrap was not visible via its ancestor")
            self.assertNotIn(os.fsencode(str(scratch)), _cmdline(sleep_pid))
            self._stop(proc)
            reap(scratch, grace=1)
            self.assertFalse(_alive(sleep_pid))
            self.assertEqual(_clear(scratch), [])
        finally:
            self._stop(proc)
            reap(scratch, grace=1)

    def _bwrap_killed_immediately(self, scratch: Path, bwrap: str) -> None:
        proc = self._bwrap_parent(scratch, bwrap)
        try:
            self._stop(proc)
            # The spawn either dies with the parent or shows up as an orphan.
            deadline = time.monotonic() + 1
            seen: list[int] = []
            while time.monotonic() < deadline:
                seen = [pid for pid in procs_for(scratch) if _alive(pid)]
                if seen:
                    break
                time.sleep(0.02)
            reap(scratch, grace=1)
            for pid in seen:
                self.assertFalse(_alive(pid))
            self.assertEqual(_clear(scratch), [])
        finally:
            self._stop(proc)
            reap(scratch, grace=1)
