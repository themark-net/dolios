"""install_units.sh copies user unit templates and does not need sudo.

How this fails: the loop unit still names the old runtime script, the env file
is not under the new config dir, or a second run rewrites a matching unit.
Recovery: copy the template again, print wrote or unchanged, and leave enable
to the operator.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_units.sh"


class InstallUnitsTests(unittest.TestCase):
    def test_dest_gets_loop_unit_and_second_run_is_unchanged(self) -> None:
        """Fail: the copied unit points at the old runtime or config path, or a second run says wrote.
        Recovery: write the template bytes, then print unchanged."""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "user"
            env = os.environ.copy()
            first = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = first.stdout + first.stderr
            self.assertEqual(first.returncode, 0, blob)
            unit = dest / "dolios-catalog-loop.service"
            self.assertTrue(unit.is_file(), blob)
            text = unit.read_text(encoding="utf-8")
            self.assertIn("%t/dolios-loop-worktree.sh", text)
            self.assertIn("EnvironmentFile=-%h/.config/dolios/loop.env", text)
            self.assertIn("Environment=DOLIOS_LOOP_REPO=%h/DEVELOP/dolios", text)
            self.assertIn("Environment=DOLIOS_OPS_ROOT=%h/DEVELOP/dolios-ops", text)
            self.assertNotIn("sudo", text)
            self.assertNotIn("sudo", blob)
            self.assertIn("wrote %s" % unit, first.stdout)
            mode = SCRIPT.stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR)
            second = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("unchanged %s" % unit, second.stdout)
            self.assertNotIn("wrote ", second.stdout)

    def test_doc_only_units_are_not_installed(self) -> None:
        """Fail: catalog-i3-recheck.service and .timer are copied into the user unit dir.
        Recovery: skip a unit whose header is marked doc-only, print skipped, and still copy the dolios units.
        A unit that was copied by an older run stays until the operator removes it.
        """
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "user"
            first = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=os.environ.copy(),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = first.stdout + first.stderr
            self.assertEqual(first.returncode, 0, blob)
            names = sorted(p.name for p in dest.iterdir())
            self.assertNotIn("catalog-i3-recheck.service", names, blob)
            self.assertNotIn("catalog-i3-recheck.timer", names, blob)
            for kept in (
                "dolios-catalog-loop.service",
                "dolios-catalog-loop.timer",
                "dolios-catalog-counts.service",
                "dolios-catalog-counts.timer",
            ):
                self.assertTrue((dest / kept).is_file(), blob)
            self.assertIn("skipped catalog-i3-recheck.service (doc-only)", first.stdout)
            self.assertIn("skipped catalog-i3-recheck.timer (doc-only)", first.stdout)
