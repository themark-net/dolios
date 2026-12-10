"""A skipped cloud-build test leaves nothing in its scratch.

Fail: a SkipTest raised in setUp after the fixture repo exists skips tearDown, so
tmp/cloud-build-tests kept a nested .git repo and its side dir. catalog lanes then
parked as stale-worktree-nested-repo. Recover: the skip comes before the fixture is
made (tests/test_agentlint_build_guard.py RealAgentLintBuildTests.setUp).

The child runs only RealAgentLintBuildTests. Those tests skip when the pinned
agentlint is absent, and a skip creates no fixture, so no pool module shares
their scratch names while this runs.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests.test_agentlint_build_guard import REAL_BIN
from tests.test_dolios_build_cloud import SCRATCH

ROOT = Path(__file__).resolve().parents[1]


def _mine() -> set[str]:
    if not SCRATCH.is_dir():
        return set()
    return {p.name for p in SCRATCH.iterdir() if "RealAgentLintBuildTests" in p.name}


@unittest.skipIf(REAL_BIN.is_file(), "agentlint is installed, so these tests run instead of skipping")
class SkippedSetupLeavesNoFixture(unittest.TestCase):
    def test_skipped_real_agentlint_tests_leave_no_fixture_repo(self) -> None:
        before = _mine()
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", "tests.test_agentlint_build_guard.RealAgentLintBuildTests"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False,
        )
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        self.assertIn("skipped", text)
        leaked = sorted(_mine() - before)
        self.addCleanup(lambda: [__import__("shutil").rmtree(SCRATCH / n, True) for n in leaked])
        self.assertEqual(leaked, [], "skipped setUp left fixture dirs: %s" % leaked)


if __name__ == "__main__":
    unittest.main()
