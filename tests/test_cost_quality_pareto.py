
"""Pareto cost-efficiency clause: cost_quality blocks are validated when present."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.catalog_apply_verdict import cost_quality_problem, value_gate_backing_problem  # noqa: E402


def criteria(pareto=True, met=True):
    lev = {"met": met, "note": "faster decode at equal quality"}
    if pareto:
        lev["via"] = "pareto"
    return {
        "gap_fill": {"met": False, "note": "ties incumbent"},
        "operator_leverage": lev,
        "evidence": {"met": True, "note": "suite run"},
        "blast_radius": {"met": True, "note": "approved pull"},
    }


CQ = {
    "incumbent": "qwen3.6:35b",
    "quality_delta_pts": 0.0,
    "decode_speedup_x": 1.55,
    "footprint_ratio": 2.5,
    "local_zero_dollar": True,
    "tool_calls_ok": True,
    "basis": "harder set 19/24 vs 19/24",
}


def verdict(**kw):
    v = {"metric": "median_decode_tok_s", "threshold": 0, "value_gate": "pass",
         "modularity_gate": "pass", "proposed_stage": "I3", "value_criteria": criteria()}
    v.update(kw)
    return v


class CostQualityTest(unittest.TestCase):
    def test_valid_pareto_claim_passes(self):
        self.assertIsNone(value_gate_backing_problem(verdict(cost_quality=dict(CQ))))

    def test_pareto_claim_needs_block(self):
        self.assertIn("needs a cost_quality block", value_gate_backing_problem(verdict()))

    def test_missing_field_rejected(self):
        cq = dict(CQ)
        del cq["basis"]
        self.assertIn("missing basis", cost_quality_problem(verdict(cost_quality=cq)))

    def test_wrong_type_rejected(self):
        cq = dict(CQ, tool_calls_ok="yes")
        self.assertIn("tool_calls_ok", cost_quality_problem(verdict(cost_quality=cq)))
        cq = dict(CQ, decode_speedup_x=True)
        self.assertIn("decode_speedup_x", cost_quality_problem(verdict(cost_quality=cq)))

    def test_below_quality_floor_rejected(self):
        cq = dict(CQ, quality_delta_pts=-8.3)
        self.assertIn("floor", cost_quality_problem(verdict(cost_quality=cq)))

    def test_one_grade_on_24_is_inside_floor(self):
        cq = dict(CQ, quality_delta_pts=-4.17, decode_speedup_x=1.68)
        self.assertIsNone(cost_quality_problem(verdict(cost_quality=cq)))

    def test_tool_call_regression_rejected(self):
        cq = dict(CQ, tool_calls_ok=False)
        self.assertIn("tool_calls_ok is false", cost_quality_problem(verdict(cost_quality=cq)))

    def test_no_material_cost_win_rejected(self):
        cq = dict(CQ, decode_speedup_x=1.1, footprint_ratio=0.9, local_zero_dollar=False)
        self.assertIn("no material cost win", cost_quality_problem(verdict(cost_quality=cq)))

    def test_footprint_win_alone_counts(self):
        cq = dict(CQ, decode_speedup_x=1.0, footprint_ratio=0.49, local_zero_dollar=False)
        self.assertIsNone(cost_quality_problem(verdict(cost_quality=cq)))

    def test_block_without_pareto_claim_only_shape_checked(self):
        v = verdict(value_criteria=criteria(pareto=False), cost_quality=dict(CQ, quality_delta_pts=-20))
        self.assertIsNone(cost_quality_problem(v))

    def test_pareto_via_requires_met(self):
        v = verdict(value_criteria=criteria(met=False), value_gate="fail", cost_quality=dict(CQ))
        self.assertIn("must be met", cost_quality_problem(v))

    def test_rules_file_records_clause_and_triggers(self):
        import json
        d = json.loads((ROOT / "data" / "promotion-rules.json").read_text())
        self.assertIn("cost_quality", d["rules"]["R-value-gate"]["check"])
        rt = d["review_triggers"]
        self.assertEqual(rt["time_backstop"]["next_due"], "2027-03-18")
        self.assertEqual(len(rt["events"]), 4)


if __name__ == "__main__":
    unittest.main()
