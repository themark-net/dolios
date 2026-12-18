"""An unscored verdict neither passes nor caps; value_criteria 3 of 4 passes."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APPLY = ROOT / "scripts" / "catalog_apply_verdict.py"
RAISE = ROOT / "scripts" / "catalog_auto_raise.py"


def crit(flags):
    keys = ("gap_fill", "operator_leverage", "evidence", "blast_radius")
    return {k: {"met": bool(v), "note": k} for k, v in zip(keys, flags)}


def setup(root: Path, verdict: dict, stage="I1", ceiling="I3") -> tuple[Path, Path]:
    (root / "data" / "stages").mkdir(parents=True)
    (root / "eval" / "catalog-queue").mkdir(parents=True)
    (root / "eval" / "catalog-queue" / "exclusions.tsv").write_text("slug\treason\n", encoding="utf-8")
    card = {
        "name": "demo", "integration_stage": stage, "tier_ceiling": ceiling,
        "intent": "staged_evaluation", "uses": "demo tool for a local pipeline",
        "features": ["cli"], "risk_class": "none",
        "evidence": ["path:scripts", "probe:eval/evals/demo/results.json"],
    }
    cp = root / "data" / "stages" / "demo.json"
    cp.write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")
    (root / "eval" / "evals" / "demo").mkdir(parents=True)
    (root / "eval" / "evals" / "demo" / "results.json").write_text("{}", encoding="utf-8")
    vp = root / "eval" / "evals" / "demo" / "VERDICT.json"
    vp.write_text(json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
    return cp, vp


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["python3", *args], capture_output=True, text=True, timeout=60, cwd=root)


class UnscoredGateTest(unittest.TestCase):
    def test_unscored_does_not_pass_and_does_not_demote_or_cap(self):
        v = {"metric": "batch_report_verdict", "threshold": 1, "value": 0,
             "value_gate": "unscored", "modularity_gate": "unscored", "proposed_stage": "I0"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cp, vp = setup(root, v, stage="I1", ceiling="I2")
            before = cp.read_bytes()
            r = run(root, str(APPLY), "--card", str(cp), "--verdict", str(vp))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            card = json.loads(cp.read_text())
            self.assertEqual(card["integration_stage"], "I1")
            self.assertEqual(card["tier_ceiling"], "I2")
            run(root, str(RAISE), "--root", str(root), "--slug", "demo")
            card = json.loads(cp.read_text())
            self.assertEqual(card["integration_stage"], "I1")
            self.assertEqual(card["tier_ceiling"], "I2")
            lc = run(root, str(RAISE), "--root", str(root), "--launch-check", "demo")
            self.assertIn("needs-scored-eval", lc.stdout)
            self.assertNotEqual(before, cp.read_bytes())  # only a ledger row may be added

    def test_unscored_never_passes_i3(self):
        v = {"metric": "lane_metric", "threshold": 1, "value_gate": "unscored",
             "modularity_gate": "pass", "proposed_stage": "I3"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cp, vp = setup(root, v, stage="I1", ceiling="I3")
            run(root, str(APPLY), "--card", str(cp), "--verdict", str(vp))
            self.assertNotEqual(json.loads(cp.read_text())["integration_stage"], "I3")

    def test_synthesized_fail_is_rejected_as_unbacked(self):
        v = {"metric": "batch_report_verdict", "threshold": 1, "value_gate": "fail",
             "modularity_gate": "pass", "proposed_stage": "I0"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cp, vp = setup(root, v)
            r = run(root, str(APPLY), "--card", str(cp), "--verdict", str(vp))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("needs value_criteria", r.stdout + r.stderr)

    def test_value_criteria_three_of_four(self):
        from scripts.catalog_apply_verdict import value_gate_backing_problem
        base = {"metric": "lane_metric", "threshold": 1, "modularity_gate": "pass", "proposed_stage": "I3"}
        self.assertIsNone(value_gate_backing_problem({**base, "value_gate": "pass", "value_criteria": crit([1, 1, 1, 0])}))
        self.assertIsNone(value_gate_backing_problem({**base, "value_gate": "fail", "value_criteria": crit([1, 1, 0, 0])}))
        self.assertIsNotNone(value_gate_backing_problem({**base, "value_gate": "pass", "value_criteria": crit([1, 1, 0, 0])}))
        self.assertIsNotNone(value_gate_backing_problem({**base, "value_gate": "fail", "value_criteria": crit([1, 1, 1, 1])}))

    def test_scored_pass_with_criteria_raises_ceiling_path(self):
        v = {"metric": "lane_metric", "threshold": 1, "value_gate": "pass",
             "modularity_gate": "pass", "proposed_stage": "I3", "value_criteria": crit([1, 1, 1, 0])}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cp, vp = setup(root, v, stage="I1", ceiling="I1")
            run(root, str(RAISE), "--root", str(root), "--slug", "demo")
            self.assertEqual(json.loads(cp.read_text())["tier_ceiling"], "I3")


if __name__ == "__main__":
    unittest.main()
