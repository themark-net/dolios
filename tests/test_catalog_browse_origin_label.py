"""dolios catalog browse does not print the agent-cage origin label.

How this fails: the browse table prints the stored display name
"agent-cage (PNNL)", which tells readers where the tool came from.
Recovery: the label is stripped at print time only. The stored name and the
lookup keys (IN_MODE_NAMES, stage-eval maps) keep the full name.
"""
from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CatalogBrowseOriginLabelTests(unittest.TestCase):
    def _browse(self) -> str:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(
            [str(ROOT / "dolios"), "catalog"], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def test_browse_lists_agent_cage_without_origin_label(self) -> None:
        out = self._browse()
        rows = [line for line in out.splitlines() if line.split("\t")[0].startswith("agent-cage")]
        self.assertTrue(rows, out)
        for line in rows:
            self.assertEqual(line.split("\t")[0], "agent-cage", line)
        self.assertNotIn(" (" + "PN" + "NL)", out)


if __name__ == "__main__":
    unittest.main()
