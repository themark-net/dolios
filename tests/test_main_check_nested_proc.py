"""Main-check sandbox still runs where a fresh procfs cannot be mounted.

Inside the lane cage the runtime masks paths under /proc with locked mounts,
so bwrap cannot mount a fresh procfs in its nested PID namespace and every
main check exited 1 (check-exit-1). That parked the eval lanes on
test_integrate_land_card_conflict, test_integrate_hardening2 and
test_catalog_i1_path. The sandbox now binds the caller's own /proc read-only
only when a fresh procfs is refused.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_integrate_main_check_export import _imc

PASS_CHECK = 'import json\nprint(json.dumps({"outcome": "pass"}))\n'


def _fresh_proc_works(bwrap: str) -> bool:
    proc = subprocess.run([bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
                           "--dev", "/dev", "--proc", "/proc", "/bin/true"],
                          capture_output=True, timeout=20, stdin=subprocess.DEVNULL)
    return proc.returncode == 0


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
            fake = Path(tmp) / "bwrap"
            fake.write_text("#!/bin/sh\nexit 1\n")
            fake.chmod(0o755)
            self.imc._PROC_MOUNT.pop(str(fake), None)
            self.assertEqual(self.imc.proc_mount_args(str(fake)), ["--ro-bind", "/proc", "/proc"])
            ok = Path(tmp) / "bwrap-ok"
            ok.write_text("#!/bin/sh\nexit 0\n")
            ok.chmod(0o755)
            self.imc._PROC_MOUNT.pop(str(ok), None)
            self.assertEqual(self.imc.proc_mount_args(str(ok)), ["--proc", "/proc"])


if __name__ == "__main__":
    unittest.main()
