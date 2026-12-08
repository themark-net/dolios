"""dolios install warns about pre-Dolios launchers and does not delete them.

How this fails: ~/.local/bin still has the old launchers and install stays silent,
so the operator keeps running the old entrypoint. Recovery: one warning line per
stale path, telling the operator to move it aside. The file stays.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "dolios"
REAL_BIN = Path.home() / ".local" / "bin"
STALE = ("pfy", "deanery", "mentat")


def _snapshot(path: Path) -> tuple:
    if not path.exists():
        return ("missing",)
    rows = []
    for child in sorted(path.iterdir(), key=lambda item: item.name):
        st = child.lstat()
        rows.append((child.name, st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode))
    return tuple(rows)


class StaleLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self._real = _snapshot(REAL_BIN)

    def tearDown(self) -> None:
        self.assertEqual(_snapshot(REAL_BIN), self._real, "install touched the real ~/.local/bin")

    def test_install_warns_and_leaves_stale_launchers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            prefix = Path(tmp) / "prefix"
            home.mkdir()
            prefix.mkdir()
            bodies = {}
            for name in STALE:
                path = prefix / name
                path.write_text("old %s\n" % name, encoding="utf-8")
                path.chmod(path.stat().st_mode | stat.S_IEXEC)
                bodies[name] = path.read_bytes()
            env = os.environ.copy()
            env["HOME"] = str(home)
            env["DOLIOS_SKIP_WINDOW"] = "1"
            proc = subprocess.run(
                [str(CLI), "install", "--prefix", str(prefix)],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            for name in STALE:
                path = prefix / name
                self.assertTrue(path.is_file(), blob)
                self.assertEqual(path.read_bytes(), bodies[name])
                self.assertIn("warn: stale launcher %s; move it aside" % path, proc.stderr)
            self.assertTrue((prefix / "dolios").is_file(), blob)
            self.assertEqual(proc.stderr.count("stale launcher"), 3)
