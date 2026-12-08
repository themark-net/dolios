"""The launcher restore must not write pre-Dolios bytes into scripts/dolios.

How this fails: a truncated scripts/dolios is replaced from the old raw URL
(scripts/pfy at the pre-rebrand pin) and the old names come back.
Recovery: fetch scripts/dolios from a dolios commit that has that path, and
refuse to write the bytes when they still contain a legacy name.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "restore-operator-launcher.py"
PIN = "4cdb82420647adde825ce66fa499435fbd41aa11"

CLEAN = """#!/bin/sh
print_live_models
cmd_status() { :; }
main "$@"
echo documentation
"""

DIRTY = CLEAN + "exec pfy \"$@\"\n"


class RestoreLauncherTests(unittest.TestCase):
    def test_pin_is_scripts_dolios_at_a_dolios_commit(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(PIN, text)
        self.assertIn("/scripts/dolios", text)
        self.assertNotIn("/scripts/pfy", text)

    def _run(self, payload: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        dest_dir = root / "scripts"
        dest_dir.mkdir()
        dest = dest_dir / "dolios"
        dest.write_text("truncated\n", encoding="utf-8")
        blob = root / "payload.sh"
        blob.write_text(payload, encoding="utf-8")
        env = os.environ.copy()
        env["DOLIOS_RESTORE_BYTES_FILE"] = str(blob)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return proc, dest

    def test_legacy_bytes_are_refused_and_dest_stays(self) -> None:
        proc, dest = self._run(DIRTY)
        blob = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, blob)
        self.assertEqual(dest.read_text(encoding="utf-8"), "truncated\n")
        self.assertIn("legacy name", blob.lower())

    def test_clean_dolios_bytes_are_written(self) -> None:
        proc, dest = self._run(CLEAN)
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        text = dest.read_text(encoding="utf-8")
        self.assertIn("print_live_models", text)
        self.assertNotIn("pfy", text.lower())
        self.assertNotIn("deanery", text.lower())
