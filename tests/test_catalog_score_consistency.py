"""Catalog Overall scores equal the weighted S1-S4 sum, and tiers match their band.

How this fails: a TOOLS.md Overall cell (or its copy in data/stages/*.json or
data/tools.json) drifts from 35/25/25/15 of its own stage scores, or a Tier
cell does not match the band for its Overall (S 90+, A 80-89, B 65-79,
C 50-64, D below 50).
Recovery: recompute Overall half up from the stage scores and set the tier
from the band, unless CATEGORIZATION.md section 6 documents the adjustment.
"""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_catalog_scores", ROOT / "scripts" / "check_catalog_scores.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CatalogScoreConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load()

    def _copy_tree(self) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="catalog-scores-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copy(ROOT / "TOOLS.md", tmp / "TOOLS.md")
        shutil.copy(ROOT / "CATEGORIZATION.md", tmp / "CATEGORIZATION.md")
        shutil.copytree(ROOT / "data" / "stages", tmp / "data" / "stages")
        shutil.copy(ROOT / "data" / "tools.json", tmp / "data" / "tools.json")
        return tmp

    def test_repository_scores_and_tiers_are_consistent(self) -> None:
        self.assertEqual(self.mod.check(ROOT), [])

    def test_reverted_continue_overall_is_caught(self) -> None:
        tmp = self._copy_tree()
        text = (tmp / "TOOLS.md").read_text(encoding="utf-8")
        lines = text.split("\n")
        hit = 0
        for i, line in enumerate(lines):
            if line.startswith("| **Continue.dev**"):
                parts = line.split("|")
                self.assertEqual(parts[8].strip(), "88")
                parts[8] = parts[8].replace("88", "90")
                parts[9] = parts[9].replace("A", "S")
                lines[i] = "|".join(parts)
                hit += 1
        self.assertEqual(hit, 1)
        (tmp / "TOOLS.md").write_text("\n".join(lines), encoding="utf-8")
        problems = self.mod.check(tmp)
        self.assertTrue(any("Continue.dev" in p and "Overall 90" in p for p in problems), problems)

    def test_tier_outside_its_band_is_caught(self) -> None:
        tmp = self._copy_tree()
        text = (tmp / "TOOLS.md").read_text(encoding="utf-8")
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("| **Aider**"):
                parts = line.split("|")
                parts[9] = parts[9].replace("A", "S")
                lines[i] = "|".join(parts)
        (tmp / "TOOLS.md").write_text("\n".join(lines), encoding="utf-8")
        problems = self.mod.check(tmp)
        self.assertTrue(any("Aider" in p and "Tier S" in p for p in problems), problems)

    def test_documented_adjustment_is_allowed_only_when_it_matches(self) -> None:
        tmp = self._copy_tree()
        text = (tmp / "TOOLS.md").read_text(encoding="utf-8")
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("| **Aider**"):
                parts = line.split("|")
                parts[8] = parts[8].replace("86", "87")
                lines[i] = "|".join(parts)
        (tmp / "TOOLS.md").write_text("\n".join(lines), encoding="utf-8")
        self.assertTrue(any("Aider" in p for p in self.mod.check(tmp)))
        cat = tmp / "CATEGORIZATION.md"
        cat.write_text(
            cat.read_text(encoding="utf-8") + "| Aider | 87 | 86 | Maintainer raised it after a lab run. |\n",
            encoding="utf-8",
        )
        self.assertFalse(any("Aider" in p and "Overall" in p for p in self.mod.check(tmp)), self.mod.check(tmp))


if __name__ == "__main__":
    unittest.main()
