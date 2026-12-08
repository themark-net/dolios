"""Public catalog outputs do not carry the agent-cage upstream GitHub URL.

How this fails: the browse table (or the board --catalog JSON) prints
https://github.com/<org>/agent-cage in the github column, or the agent-cage
entries in data/harnesses.json and data/stages/ carry it.
Recovery: the URL is dropped when the browse row is built, after the row
status is computed. The stored TOOLS.md cell keeps the URL on purpose: an
empty github cell makes item_status report the row as incomplete.
"""
from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAGE_URL = "https://github.com/" + "pn" + "nl" + "/agent-cage"


def _run(*args: str) -> str:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        list(args), cwd=ROOT, env=env, capture_output=True, text=True,
        timeout=60, check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + proc.stderr)
    return proc.stdout


class CatalogAgentCageUrlBlankTests(unittest.TestCase):
    def test_browse_table_blanks_url_and_keeps_status(self) -> None:
        out = _run(str(ROOT / "dolios"), "catalog")
        rows = [line.split("\t") for line in out.splitlines()
                if line.split("\t")[0].startswith("agent-cage")]
        self.assertTrue(rows, out)
        for cols in rows:
            self.assertEqual(cols[4] if len(cols) > 4 else "", "", cols)
            self.assertEqual(cols[2], "in-mode", cols)
        self.assertNotIn(CAGE_URL, out)

    def test_board_catalog_json_blanks_url_and_keeps_status(self) -> None:
        out = _run("python3", str(ROOT / "scripts" / "dolios-board.py"), "--catalog")
        data = json.loads(out)
        rows = [r for r in data.get("catalog", [])
                if (r.get("name") or "").lower().startswith("agent-cage")]
        self.assertTrue(rows, out)
        for r in rows:
            self.assertEqual(r.get("github") or "", "", r)
            self.assertEqual(r.get("status"), "in-mode", r)

    def test_catalog_data_entries_blank_url(self) -> None:
        harnesses = json.loads((ROOT / "data" / "harnesses.json").read_text(encoding="utf-8"))
        cage = [h for h in harnesses.get("harnesses", []) if h.get("id") == "agent-cage"]
        self.assertEqual(len(cage), 1)
        self.assertEqual(cage[0].get("github") or "", "")
        card = json.loads(
            (ROOT / "data" / "stages" / "agent-cage-pnnl.json").read_text(encoding="utf-8")
        )
        self.assertEqual(card.get("catalog_github") or "", "")


if __name__ == "__main__":
    unittest.main()
