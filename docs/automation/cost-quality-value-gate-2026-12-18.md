# Cost-vs-quality value gate (2026-12-18)

The operator approved trying the Pareto cost-efficiency clause and asked for a trigger to re-test the rules later.

## What changed

- docs/ops/integration-stages.md: "Pareto cost-efficiency clause (criterion 2)" under the value gate, and "Re-testing rules & assumptions".
- data/promotion-rules.json: R-value-gate check text describes the clause; new top-level review_triggers block.
- scripts/catalog_apply_verdict.py: cost_quality_problem(), called from value_gate_backing_problem(). A cost_quality block, when present, must give incumbent, quality_delta_pts, decode_speedup_x, footprint_ratio, local_zero_dollar, tool_calls_ok, basis. When operator_leverage has "via": "pareto", the block is required and must show quality_delta_pts >= -5, tool_calls_ok true, and at least one of decode_speedup_x >= 1.4, footprint_ratio <= 0.7, local_zero_dollar true.
- tests/test_cost_quality_pareto.py: behavior tests for the block and the clause.

The 3-of-4 threshold, hard stops, and main-run receipt requirement are unchanged. Verdicts without cost_quality behave as before.

## Applied

Both verdicts use the Dec 18 Strata task-quality comparison against qwen3.6:35b (harder set, 24 grades, Dec 7 harness).

| Card | Before | After | Harder set | Decode vs qwen3.6:35b | cost_quality |
|---|---|---|---|---|---|
| qwen4-35b-a3b | I2 | I3 | 19/24 vs 19/24 (0 pts) | 1.55x | recorded |
| qwen4-35b-a3b-disciplined | I0 | I3 | 18/24 vs 19/24 (-4.17 pts) | 1.68x | recorded |

Both pass the value gate 3 of 4: gap_fill false, operator_leverage true via pareto, evidence true, blast_radius true. catalog_apply_verdict.py linked eval/integrate/<slug>/receipt.json and promoted; catalog_auto_raise.py raised tier_ceiling to I3. The local lane default is not changed.

## Review triggers

Time backstop every 90 days, next due 2027-03-18. Events, whichever first: 3 or more promotions used cost_quality, or a Pareto-promoted tool is demoted or reverted for quality; a new frontier model tier or a 25 percent change in frontier cost per shipped change; a new host or GPU, major runtime or ROCm update, or a new local incumbent replacing qwen3.6:35b; 3 or more local candidates at 22/24 or better on the harder set.
