"""catalog_evq_verdicts.py: one-line batch VERDICT to VERDICT.json, no stage moves."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from tests._ledger import assert_only_ledger

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_evq_verdicts.py"
APPLY = ROOT / "scripts" / "catalog_apply_verdict.py"
SHA = "b" * 40


def make(root: Path, slug: str, stage: str, line: str | None, **extra) -> Path:
    card = {"name": slug, "integration_stage": stage, "tier_ceiling": "I1", "evidence": [f"eval/evq9/{slug}/VERDICT"], "risk_class": "none"}
    card.update(extra)
    stages = root / "data" / "stages"
    stages.mkdir(parents=True, exist_ok=True)
    path = stages / f"{slug}.json"
    path.write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")
    if line is not None:
        d = root / "eval" / "evq9" / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "VERDICT").write_text(line, encoding="utf-8")
    return path


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["python3", str(SCRIPT), "--root", str(root), "--batch", "evq9", *args], capture_output=True, text=True, timeout=30)


STAGES = ("I0", "I1", "I2", "I3", "I4")


def later_promotion_explains(root: Path, batch_verdict: Path, card: dict, proposed: str) -> bool:
    """True only when a later recorded stage promotion moved the card off the batch stage.

    The evq1107 batch verdicts are a historical archive. A card may sit above the
    batch's proposed stage afterwards, but only when both of these hold:
    - the card's promotion_history chains kind=stage result=promote entries from
      the batch's proposed stage up to the card's current integration_stage;
    - another eval/<lane>/<slug>/VERDICT.json proposes that current stage.
    Any other mismatch (no ledger entry, a broken chain, a demotion, or no later
    verdict proposing the current stage) stays a failure.
    """
    current = card.get("integration_stage")
    if current not in STAGES or proposed not in STAGES:
        return False
    if STAGES.index(current) <= STAGES.index(proposed):
        return False
    reached = proposed
    for entry in card.get("promotion_history") or []:
        if not isinstance(entry, dict) or entry.get("kind") != "stage" or entry.get("result") != "promote":
            continue
        if entry.get("from") == reached and entry.get("to") in STAGES and STAGES.index(entry["to"]) > STAGES.index(reached):
            reached = entry["to"]
    if reached != current:
        return False
    slug = batch_verdict.parent.name
    for other in sorted((root / "eval").glob(f"*/{slug}/VERDICT.json")):
        if other.resolve() == batch_verdict.resolve():
            continue
        try:
            data = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("proposed_stage") == current:
            return True
    return False


class EvqVerdictsTest(unittest.TestCase):
    def test_stay_lines_become_verdicts_and_apply_leaves_the_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stay = make(root, "stay", "I0", "STAY I0 reference: no gain here\n", pin=SHA)
            make(root, "promo", "I1", "PROMOTE I2 gain 3\n")
            make(root, "moved", "I1", "STAY I0 old line\n")
            make(root, "one", "I1", "STAY I1: fine\n")
            (root / "eval" / "evq9" / "ghost").mkdir(parents=True)
            (root / "eval" / "evq9" / "ghost" / "VERDICT").write_text("STAY I0 x\n", encoding="utf-8")
            out = run(root, "--stage", "I0")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(
                out.stdout.splitlines(),
                ["skip ghost no-card", "skip moved stage-differs", "skip one other-stage", "skip promo not-stay", "wrote stay"],
            )
            dest = root / "eval" / "evq9" / "stay" / "VERDICT.json"
            data = json.loads(dest.read_text(encoding="utf-8"))
            self.assertEqual(data["proposed_stage"], "I0")
            self.assertEqual(data["value_gate"], "unscored")
            self.assertEqual(data["pin"], SHA)
            self.assertEqual(data["why"], "reference: no gain here")
            self.assertEqual(data["source"], "eval/evq9/stay/VERDICT")
            before = stay.read_bytes()
            applied = subprocess.run(["python3", str(APPLY), "--card", str(stay), "--verdict", str(dest)], capture_output=True, text=True, timeout=30, cwd=root)
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertIn("STAY I0", applied.stdout)
            assert_only_ledger(self, stay, before)
            json_bytes = dest.read_bytes()
            again = run(root, "--stage", "I0")
            self.assertIn("skip stay has-json", again.stdout.splitlines())
            self.assertEqual(dest.read_bytes(), json_bytes)

    def test_dry_run_writes_nothing_and_bad_batch_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make(root, "stay", "I0", "STAY I0 x\n")
            out = run(root, "--dry-run")
            self.assertEqual(out.stdout.strip(), "wrote stay")
            self.assertFalse((root / "eval" / "evq9" / "stay" / "VERDICT.json").exists())
            bad = subprocess.run(["python3", str(SCRIPT), "--root", str(root), "--batch", "../x"], capture_output=True, text=True, timeout=30)
            self.assertEqual(bad.returncode, 2)

    def test_real_batch_stay_i0_verdicts_match_their_cards(self):
        base = ROOT / "eval" / "evq1107"
        if not base.is_dir():
            self.skipTest("no evq1107 batch")
        checked = 0
        for path in sorted(base.glob("*/VERDICT.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("metric") != "batch_report_verdict":
                continue
            card = json.loads((ROOT / "data" / "stages" / f"{path.parent.name}.json").read_text(encoding="utf-8"))
            if card["integration_stage"] != data["proposed_stage"]:
                self.assertTrue(later_promotion_explains(ROOT, path, card, data["proposed_stage"]), path)
            self.assertTrue((path.parent / "VERDICT").is_file(), path)
            checked += 1
        self.assertGreaterEqual(checked, 38)


    def _fixture(self, root: Path, stage: str, history: list, later: str | None) -> tuple[Path, dict]:
        batch = root / "eval" / "evq1107" / "tool"
        batch.mkdir(parents=True)
        verdict = batch / "VERDICT.json"
        verdict.write_text(json.dumps({"metric": "batch_report_verdict", "proposed_stage": "I0"}), encoding="utf-8")
        (batch / "VERDICT").write_text("STAY I0 x\n", encoding="utf-8")
        if later is not None:
            lane = root / "eval" / "evals" / "tool"
            lane.mkdir(parents=True)
            (lane / "VERDICT.json").write_text(json.dumps({"proposed_stage": later}), encoding="utf-8")
        card = {"name": "tool", "integration_stage": stage, "promotion_history": history}
        return verdict, card

    def test_later_promotion_needs_ledger_chain_and_later_verdict(self):
        promote = {"kind": "stage", "from": "I0", "to": "I1", "result": "promote"}
        cases = [
            ("recorded promotion with later I1 verdict", "I1", [promote], "I1", True),
            ("no ledger entry", "I1", [], "I1", False),
            ("ledger refusal only", "I1", [{"kind": "stage", "from": "I0", "to": "I1", "result": "refuse"}], "I1", False),
            ("ledger stops short of the card", "I2", [promote], "I2", False),
            ("no later verdict", "I1", [promote], None, False),
            ("later verdict proposes another stage", "I1", [promote], "I0", False),
            ("card below the batch stage", "I0", [promote], "I1", False),
        ]
        for label, stage, history, later, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                verdict, card = self._fixture(root, stage, history, later)
                self.assertEqual(later_promotion_explains(root, verdict, card, "I0"), expected)

    def test_real_trailofbits_card_was_promoted_after_the_batch(self):
        path = ROOT / "eval" / "evq1107" / "trailofbits-skills" / "VERDICT.json"
        if not path.is_file():
            self.skipTest("no evq1107 trailofbits-skills verdict")
        data = json.loads(path.read_text(encoding="utf-8"))
        card = json.loads((ROOT / "data" / "stages" / "trailofbits-skills.json").read_text(encoding="utf-8"))
        self.assertEqual(data["proposed_stage"], "I0")
        if card["integration_stage"] != "I0":
            self.assertTrue(later_promotion_explains(ROOT, path, card, data["proposed_stage"]))

if __name__ == "__main__":
    unittest.main()
