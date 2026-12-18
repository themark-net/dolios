# Catalog-fit is advisory queue ordering (2026-12-18)

## Problem

`R-catalog-fit` treated the local pre-eval triage as a hard gate: a confident
`skip_install`, `redundant`, or `awareness` in `eval/catalog-fit/<slug>.json`
capped the card at I1, blocked `--launch-check`, and made
`catalog_eval_queue.py` drop the row. 99 of 102 stored fit files were negative
(80 `skip_install`, 19 `awareness`, 3 `fit`), and 99 rows were missing from
`queue.tsv`. The triage model also read normal I0 bookkeeping (`next_gate`:
trial, `non_goals`: install outside `$DOLIOS_TMP`) as a reason to skip, as in
the `qwen4-35b-a3b` reason text. The rubric `data/decision-gates/catalog-fit.v0.json`
is still `"mode": "shadow"`.

## Change

- `scripts/promotion_rules.py` `c_catalog_fit`: always passes for a readable
  file. A confident negative reports `advisory: catalog-fit <verdict>`. A
  malformed file still fails closed.
- `scripts/catalog_apply_verdict.py` `_loop_block`: a confident negative no
  longer refuses a move up. Malformed still refuses. Exclusions unchanged.
- `scripts/catalog_eval_queue.py`: no row is dropped for catalog-fit. Sort key
  is now (mode rank, catalog-fit rank, slug): confident `fit` = 0, no file or
  low confidence = 1, confident negative = 2. Columns unchanged.
- `scripts/catalog_fit_triage.py`: `project_card` no longer sends `next_gate`
  or `non_goals` (with `intent`, `posture`, `integration_stage`,
  `tier_ceiling`, `notes` still left out). Stored fit files were not re-run.
- `data/promotion-rules.json`, `docs/ops/promotion-rules.md`, and the
  catalog-fit / catalog-apply-and-ceiling skills describe the advisory rule.

Real evidence (`VERDICT.json`), exclusions, and hard stops (including
operator approvals in the ops `approvals.tsv`) still govern promotion and
launch. Catalog-fit never overrides them.

## Result

- `qwen4-35b-a3b`: `catalog_apply_verdict.py` with
  `eval/strata-qwen4-1218/qwen4-35b-a3b/VERDICT.json` promoted I0 -> I2
  (modularity pass; value gate fail keeps it below I3).
- `queue.tsv`: 87 -> 186 rows (11 excluded, unchanged). Rows whose
  `--launch-check` says `launch`: 72 -> 154. Top of queue: `commit-check`,
  `kolibri-1`, `pipecat` (the three confident `fit` cards).
- `catalog_auto_raise.py --dry-run` would raise the `agentlint` ceiling
  (stored fit `awareness` 0.95 no longer caps it). Not applied here.
- Stage counts: I0 104 -> 103, I1 69, I2 3 -> 4, I3 21.

## Follow-ups

- Stored fit files still carry the old boilerplate-influenced verdicts. They
  now only affect order. Re-running triage with the trimmed payload is optional.
- Many newly queued rows were already evaluated and stayed put; the loop will
  re-check them under the normal lane rules and hard stops.
