# Unscored value-gate verdicts and AgenC ceiling, 2026-12-17

Public catalog note.

## What changed

- `scripts/catalog_evq_verdicts.py` now writes `value_gate: unscored` and `modularity_gate: unscored` for one-line `STAY In` notes. `--regenerate` rewrites existing synthesized verdicts from their line and keeps the recorded pin. Same inputs, same bytes.
- The 38 `batch_report_verdict` files under `eval/evq1107/` were regenerated. Only the two gate fields changed.
- `catalog_apply_verdict.py` accepts `unscored`. Optional `value_criteria` (gap_fill, operator_leverage, evidence, blast_radius; each `{met, note}`) backs the value gate: `pass` only at 3 of 4. A synthesized verdict that says pass or fail without `value_criteria` is malformed.
- `promotion_rules.py`: `unscored` never passes a gate and is reported as `needs scored eval`.
- `catalog_auto_raise.py --launch-check` adds `needs-scored-eval` when the latest verdict left a gate unscored.
- `gpu_lane_driver.sh` writes `unscored` gates when the GPU stayed busy past the wait bound. `litellm_verdict_writer.py` records `value_criteria`.
- `catalog_stage_eval.py`: a `reference only` / `not primary` note caps at I2, not I0. `catalog_stage_eval.py --apply` was not run: it would rewrite judgment fields from the stale handoff.
- AgenC card: intent `staged_evaluation`, `tier_ceiling` I2, `ceiling_reason` cites ADR-0013, which supersedes ADR-0010's catalog-only posture. Stage stays I0.

## Re-run over every card (scratch copy)

Applying each card's latest verdict and running auto-raise changed no stage or ceiling because of this change. The only move was hiroute I2 to I3, which also happens on unchanged origin/main. The queue is byte-identical. All 38 cards now show `needs-scored-eval` in launch-check, but each is still skipped by R-catalog-fit (skip_install) or a hard stop (hal0, sysknife), so none entered the queue.

## AgenC

- Fit triage after the card update: `skip_install`, confidence 0.95. The reason cites the card's `uses` text ("no gap that beats Grok plus cage") and `daemon_install` in non_goals.
- Launch-check: `skip R-catalog-fit; needs-scored-eval`.
- Auto-raise: `skip R-modularity-gate: modularity_gate unscored: needs scored eval`.
- Apply: `STAY I0`, gates unscored.

## Gates

catalog_check, check_catalog_scores, check_untrusted_text, check_public_paths pass. run_tests.py: 519 modules, 0 failed.
