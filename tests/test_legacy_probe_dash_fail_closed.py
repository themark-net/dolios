"""Legacy probe fails closed under dash and bash when systemctl errors.

How this fails: list-unit-files works but each per-unit is-enabled/is-active
probe exits non-zero. Under dash with set -e, the guard's subshell can be
abandoned before it classifies the answer, so it prints nothing and the caller
reads that as "no legacy units" (fail open). The "|| true" guards in
scripts/legacy_user_units.sh (inside legacy_probe and at its two call sites in
legacy_hot_units) keep the probe answer flowing so the error is reported.
Recovery: legacy_hot_units prints legacy-probe-error, and install_units.sh
refuses and writes nothing.

Mutant this module must kill: G1, removing both the inner "|| true" in
legacy_probe and the two caller-side "|| true" in legacy_hot_units. The inner
one alone is an equivalent mutant; the combined removal is the real risk.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts" / "legacy_user_units.sh"
INSTALL = ROOT / "scripts" / "install_units.sh"
SHELLS = ("dash", "bash")

PROBE_ERROR_STUB = """#!/bin/sh
cmd=$2
case "$cmd" in
  list-unit-files) exit 0 ;;
  *) echo "Failed to connect to bus" >&2; exit 1 ;;
esac
"""


class DashFailClosedTests(unittest.TestCase):
    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.td = Path(work.name)
        self.stub = self.td / "systemctl"
        self.stub.write_text(PROBE_ERROR_STUB, encoding="utf-8")
        self.stub.chmod(self.stub.stat().st_mode | stat.S_IEXEC)

    def env(self) -> dict:
        return dict(os.environ, DOLIOS_SYSTEMCTL=str(self.stub))

    def test_probe_error_prints_legacy_probe_error_under_dash_and_bash(self) -> None:
        for shell in SHELLS:
            with self.subTest(shell=shell):
                proc = subprocess.run(
                    [shell, "-c", 'set -eu; . "$0"; legacy_hot_units all || true', str(LIB)],
                    env=self.env(), capture_output=True, text=True, timeout=30, check=False,
                )
                self.assertIn("legacy-probe-error", proc.stdout.splitlines(), proc.stdout + proc.stderr)

    def test_install_units_refuses_probe_error_under_dash_and_bash(self) -> None:
        for shell in SHELLS:
            with self.subTest(shell=shell):
                dest = self.td / ("dest-" + shell)
                proc = subprocess.run(
                    [shell, str(INSTALL), "--dest", str(dest)], cwd=ROOT,
                    env=self.env(), capture_output=True, text=True, timeout=60, check=False,
                )
                out = proc.stdout + proc.stderr
                self.assertEqual(proc.returncode, 1, out)
                self.assertIn("cannot tell whether legacy user units are enabled", out)
                self.assertEqual(list(dest.iterdir()) if dest.is_dir() else [], [], out)


if __name__ == "__main__":
    unittest.main()
