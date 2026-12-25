"""Main-check sandbox still runs where a fresh procfs cannot be mounted.

Inside the lane cage the runtime masks paths under /proc with locked mounts,
so bwrap cannot mount a fresh procfs in its nested PID namespace and every
main check exited 1 (check-exit-1). That parked the eval lanes on
test_integrate_land_card_conflict, test_integrate_hardening2 and
test_catalog_i1_path. The sandbox binds the caller's own /proc read-only only
when the probe fails with that locked-/proc refusal. Any other probe failure
keeps the fresh procfs, and a timeout is not cached.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.test_integrate_main_check_export import _imc

PASS_CHECK = 'import json\nprint(json.dumps({"outcome": "pass"}))\n'
LOCKED_PROC = "Can't mount proc on /proc: Operation not permitted"


def _fresh_proc_works(bwrap: str) -> bool:
    proc = subprocess.run([bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
                           "--dev", "/dev", "--proc", "/proc", "/bin/true"],
                          capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
    return proc.returncode == 0


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class NestedProcTest(unittest.TestCase):
    def setUp(self):
        self.imc = _imc()
        self.bwrap = self.imc.bwrap_path()
        if self.bwrap is None or not self.imc.sandbox_ok(self.bwrap):
            self.skipTest("bwrap sandbox not usable here")

    def _check(self) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            (root / "scripts" / "main_checks" / "t.py").write_text(PASS_CHECK)
            spec = {"script": "scripts/main_checks/t.py", "timeout": 30,
                    "sha256": hashlib.sha256(PASS_CHECK.encode()).hexdigest()}
            return self.imc.run_check(root, "t", spec)

    def _stub(self, directory: str, name: str, body: str) -> str:
        fake = Path(directory) / name
        fake.write_text("#!/bin/sh\n" + body)
        fake.chmod(0o755)
        self.imc._PROC_MOUNT.pop(str(fake), None)
        return str(fake)

    def test_a_passing_check_passes_even_when_a_fresh_procfs_is_refused(self):
        self.assertEqual(self._check(), (0, "check-pass"))

    def test_proc_choice_matches_what_bwrap_can_mount(self):
        args = self.imc.proc_mount_args(self.bwrap)
        if _fresh_proc_works(self.bwrap):
            self.assertEqual(args, ["--proc", "/proc"])
        else:
            self.assertEqual(args, ["--ro-bind", "/proc", "/proc"])
        argv = self.imc.sandbox_argv(self.bwrap, Path(os.path.realpath(tempfile.gettempdir())),
                                     str(Path(tempfile.gettempdir()) / "no-such-cache"), "none", [])
        i = argv.index("--dev")
        self.assertEqual(argv[i + 2:i + 2 + len(args)], args)

    def test_a_refused_fresh_procfs_falls_back_to_a_read_only_bind(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = self._stub(tmp, "bwrap", f"echo \"{LOCKED_PROC}\" >&2\nexit 1\n")
            self.assertEqual(self.imc.proc_mount_args(fake), ["--ro-bind", "/proc", "/proc"])
            ok = self._stub(tmp, "bwrap-ok", "exit 0\n")
            self.assertEqual(self.imc.proc_mount_args(ok), ["--proc", "/proc"])

    def test_unrelated_probe_failures_keep_the_fresh_procfs(self):
        cases = {
            "empty-stderr": "exit 1\n",
            "invalid-flag": "echo 'bwrap: Unknown option --proc' >&2\nexit 1\n",
            "userns-error": "echo 'bwrap: No permissions to create a new namespace' >&2\nexit 1\n",
            "only-mount-phrase": "echo \"Can't mount proc on /proc: No such file or directory\" >&2\nexit 1\n",
            "only-permission-phrase": "echo 'bwrap: setting up uid map: Operation not permitted' >&2\nexit 1\n",
            "crash": "kill -SEGV $$\n",
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, body in cases.items():
                with self.subTest(name):
                    fake = self._stub(tmp, "bwrap-" + name, body)
                    self.assertEqual(self.imc.proc_mount_args(fake), ["--proc", "/proc"])

    def test_a_probe_timeout_keeps_the_fresh_procfs_kills_the_group_and_is_not_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "calls"
            child = Path(tmp) / "child.pid"
            body = (
                f"n=$(cat '{marker}' 2>/dev/null || echo 0)\n"
                f"n=$((n + 1))\n"
                f"echo \"$n\" > '{marker}'\n"
                "if [ \"$n\" -eq 1 ]; then\n"
                "  sleep 60 &\n"
                f"  echo $! > '{child}'\n"
                "  wait\n"
                "fi\n"
                f"echo \"{LOCKED_PROC}\" >&2\n"
                "exit 1\n"
            )
            fake = self._stub(tmp, "bwrap-slow", body)
            started = time.monotonic()
            self.assertEqual(self.imc.proc_mount_args(fake), ["--proc", "/proc"])
            self.assertLess(time.monotonic() - started, 40)
            self.assertNotIn(fake, self.imc._PROC_MOUNT)
            grandchild = int(child.read_text().strip())
            deadline = time.monotonic() + 5
            while _alive(grandchild) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(_alive(grandchild), "probe grandchild survived the timeout")
            # Not cached: the next call probes again and adapts to the refusal.
            self.assertEqual(self.imc.proc_mount_args(fake), ["--ro-bind", "/proc", "/proc"])
            self.assertEqual(marker.read_text().strip(), "2")


if __name__ == "__main__":
    unittest.main()
