"""A loop script copied into the user runtime dir must not use that dir as DOLIOS_TMP.

How this fails: the unit runs a copy of loop_worktree.sh from /run/user/<uid>,
dirname/.. becomes /run/user, and DOLIOS_TMP=/run/user/tmp is not writable.
Recovery: when the script directory is the runtime dir, DOLIOS_TMP is
${XDG_CACHE_HOME:-$HOME/.cache}/dolios/tmp.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from tests.test_catalog_loop_tick import cold_systemctl  # noqa: E402
SCRIPTS = ("loop_worktree.sh", "catalog_loop.sh", "lane_git_env.sh")


def _colon_values(stderr: str) -> list[str]:
    values = []
    for line in stderr.splitlines():
        if line.startswith("+ : "):
            values.append(line[len("+ : "):].strip())
    return values


class RuntimeCopyTmpTests(unittest.TestCase):
    def test_runtime_copy_resolves_tmp_under_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            runtime = root / "run" / "user" / "1000"
            runtime.mkdir(parents=True)
            home.mkdir()
            for name in SCRIPTS:
                shutil.copy2(ROOT / "scripts" / name, runtime / name)
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("DOLIOS_") and key != "XDG_CACHE_HOME"
            }
            env["HOME"] = str(home)
            env["PATH"] = os.environ.get("PATH", "/usr/bin:/bin")
            env["XDG_RUNTIME_DIR"] = str(runtime)
            env["GIT_TERMINAL_PROMPT"] = "0"
            env["DOLIOS_SYSTEMCTL"] = cold_systemctl(root)
            expected = str(home / ".cache" / "dolios" / "tmp")
            wrong = str(runtime.parent / "tmp")
            for name in ("catalog_loop.sh", "loop_worktree.sh"):
                proc = subprocess.run(
                    ["bash", "-x", str(runtime / name), "tick"],
                    cwd=root,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=25,
                    check=False,
                )
                values = _colon_values(proc.stderr)
                self.assertGreaterEqual(len(values), 2, proc.stderr[-2000:])
                self.assertEqual(values[1], expected, proc.stderr[-2000:])
                self.assertNotEqual(values[1], wrong)
                self.assertFalse(values[1].startswith(str(runtime)))
