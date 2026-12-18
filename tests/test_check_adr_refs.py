"""scripts/check_adr_refs.py: ADR status is enforced by machine.

Fail: a superseded ADR cited without its successor passes, an index/file status
mismatch passes, or an ADR-cited ceiling below the rule ceiling passes with no
scope reason. Recovery: citing the successor, matching statuses, and a
ceiling_scope or ceiling_reason make the same tree pass.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_adr_refs.py"


def _tree(base: Path, *, index_status: str = "Superseded by 0013", file_status: str = "Superseded by ADR-0013") -> None:
    adr = base / "docs" / "adr"
    adr.mkdir(parents=True)
    (adr / "0010-old.md").write_text("# ADR-0010\n\n- **Status:** %s\n" % file_status, encoding="utf-8")
    (adr / "0013-new.md").write_text("# ADR-0013\n\n- **Status:** Accepted\n", encoding="utf-8")
    (adr / "README.md").write_text(
        "| ID | Title | Status | Date |\n|----|----|----|----|\n"
        "| [0010](0010-old.md) | old | %s | 2026-07-12 |\n"
        "| [0013](0013-new.md) | new | Accepted | 2026-07-27 |\n" % index_status,
        encoding="utf-8",
    )
    (base / "data" / "stages").mkdir(parents=True)


def _run(base: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(base)],
        capture_output=True, text=True, check=False,
    )


class CheckAdrRefsTests(unittest.TestCase):
    def test_repo_passes(self):
        res = _run(ROOT)
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_superseded_citation_needs_successor(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _tree(base)
            card = base / "data" / "stages" / "tool.json"
            card.write_text(json.dumps({"name": "tool", "intent": "demoted_adr0010"}), encoding="utf-8")
            res = _run(base)
            self.assertEqual(res.returncode, 1, res.stdout)
            self.assertIn("cites superseded ADR-0010 without its successor ADR-0013", res.stdout)
            card.write_text(json.dumps({"name": "tool", "intent": "watch", "uses": "ADR-0010, ADR-0013"}), encoding="utf-8")
            res = _run(base)
            self.assertEqual(res.returncode, 0, res.stdout)

    def test_doc_and_tools_row_need_successor(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _tree(base)
            (base / "TOOLS.md").write_text("| X | not primary (ADR-0010) |\n", encoding="utf-8")
            (base / "docs" / "note.md").write_text("See ADR-0010.\n", encoding="utf-8")
            res = _run(base)
            self.assertEqual(res.returncode, 1, res.stdout)
            self.assertIn("TOOLS.md", res.stdout)
            self.assertIn("docs/note.md", res.stdout)
            (base / "TOOLS.md").write_text("| X | not default (ADR-0010, ADR-0013) |\n", encoding="utf-8")
            (base / "docs" / "note.md").write_text("See ADR-0010 and ADR-0013.\n", encoding="utf-8")
            self.assertEqual(_run(base).returncode, 0)

    def test_index_and_file_status_must_agree(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _tree(base, index_status="Superseded by 0013", file_status="Accepted")
            res = _run(base)
            self.assertEqual(res.returncode, 1, res.stdout)
            self.assertIn("disagrees with file status", res.stdout)

    def test_adr_cited_ceiling_below_rule_needs_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _tree(base)
            card = base / "data" / "stages" / "tool.json"
            data = {"name": "tool", "catalog_tier": "B", "tier_ceiling": "I0", "uses": "ADR-0013 optional"}
            card.write_text(json.dumps(data), encoding="utf-8")
            res = _run(base)
            self.assertEqual(res.returncode, 1, res.stdout)
            self.assertIn("below the rule ceiling I1", res.stdout)
            data["ceiling_scope"] = {"adr": "ADR-0013", "scope": "not default runtime", "caps": "I0"}
            card.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(_run(base).returncode, 0)
            del data["ceiling_scope"]
            data["ceiling_reason"] = "ADR-0013 caps nothing; kept I0 by evidence"
            card.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(_run(base).returncode, 0)


if __name__ == "__main__":
    unittest.main()
