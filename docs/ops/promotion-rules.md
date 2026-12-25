# Promotion rules

Source of truth: `data/promotion-rules.json`. Engine: `scripts/promotion_rules.py`.

Operator decision, 2026-11-10 7:04am PT: rules move cards through the pipeline, nobody signs off. Every stage move from I0 to I4 and every `tier_ceiling` raise is decided by machine-checked rules. Only a hard stop waits for a person. This replaces the security full gate (GATE.json with a Tester and Reviewer PASS) from 2026-11-10 12:08am PT.

## How a decision is made

1. The card's track is `security` when it is a scanner or guard (`risk_class: security`, or the security words in `scripts/catalog_auto_raise.py`). Otherwise `default`.
2. For a target stage the engine runs every rule listed for each step up to that stage on that track, in the modes the rule names (`apply`, `scan`, `ceiling`, `launch`).
3. The allowed stage is the highest step whose rules all pass. A verdict is applied only when every rule for its `proposed_stage` passes.
4. Each promotion, demotion, raise, and refusal writes one `promotion_history` entry on the card: the passed rule IDs, the failed rule IDs with the exact detail, the rules version, the verdict path, and the date.
5. A refusal with no hard stop and no failed verdict gate is re-applied by `catalog_apply_verdict.py --retry-refused` on the next tick once eval-structural is green on origin/main.

## Stage steps

| Step | Default track | Security track adds |
| --- | --- | --- |
| I1 | R-not-excluded, R-evidence, R-tier-ceiling | |
| I2 | R-modularity-gate, R-catalog-fit (the six hard stops are listed here but pass for a target of I2; they apply from I3) | S-sandlock-verdict |
| I3 | R-value-gate, R-main-receipt, R-self-pipeline | S-sandlock-trial-clean, S-profile-readonly, S-wiring, S-ci-green |
| I4 | R-embed | |

## Ceiling raise (auto-raise)

| Track | Raise to | Rules |
| --- | --- | --- |
| default | I3 | R-not-excluded, hard stops, R-classifiable, R-modularity-gate, R-value-gate (latest verdict), R-catalog-fit |
| security | I2 | R-not-excluded, hard stops, R-classifiable, R-catalog-fit |
| security | I3 | the I2 rules plus R-modularity-gate, R-value-gate, S-sandlock-trial-clean, S-profile-readonly, S-wiring |

## Rules

- `R-not-excluded`: the slug is not in `eval/catalog-queue/exclusions.tsv`.
- `R-classifiable`: `risk_class` is valid, or the card text has words to classify.
- `R-evidence`: the evidence list supports the target up to I2 (I1 any artifact; I2 a measured probe, `make:`, or `path:`).
- `R-tier-ceiling`: the target is at or below `tier_ceiling`.
- `R-modularity-gate`, `R-value-gate`: the verdict gate is `pass`.
- `R-main-receipt`: a `receipt:` item is a valid main-run receipt (`run_kind` pipeline or gate) whose `main_sha` is on origin/main.
- `R-self-pipeline`: a CI, testing, or review tool passes the `catalog_check.py` self_pipeline check.
- `R-embed`: a `submodule:` or `subtree:` item.
- `S-sandlock-verdict`: the verdict records `"sandbox": "sandlock"`.
- `S-sandlock-trial-clean`: `eval/integrate/<slug>/sandbox-trial.json` has `run_kind` sandbox-trial, `sandbox` sandlock, `outcome` ok, `exit_code` 0, `unsandboxed_lines` 0, and `scan_verdict` CLEAN when present.
- `S-profile-readonly`: that trial's `profile` (written by `scripts/integrations/sandlock/confine.py`) writes only under `./tmp/`, `/tmp/` or `$TMPDIR` (plus `/dev/null`, which reaches no file), has network `deny` or a pinned fetch list, `sudo` false, a clean env, and no read of the home root or a secrets path (`.ssh`, `.gnupg`, `.aws`, `.grok`, `.config`, `.netrc`, `.dev.vars`, `auth.json`, `.docker`, `.kube`).
- `S-wiring`: the card's `wiring` is `advisory` or `non-blocking` (a CI step with the comment `# dolios-advisory: <slug>` and `continue-on-error: true`), or `deny-only` with an existing `fail_open_test`.
- `S-ci-green`: eval-structural concluded success on origin/main (public API, no token; `DOLIOS_MAIN_GREEN=1` or `0` overrides in tests).
- `R-catalog-fit`: advisory. Reports the stored `eval/catalog-fit/<slug>.json` verdict and never fails on it, so a confident `skip_install`, `redundant`, or `awareness` neither caps the stage nor blocks launch. A malformed file fails closed.

## Catalog-fit

`R-catalog-fit` is not a hard stop. It runs in apply, ceiling, and launch, after the hard stops.

Since 2026-12-18 catalog-fit is advisory and only orders the eval queue. It is a pre-eval guess by a local model from the card text, so it cannot decide redundancy; a real eval verdict (`VERDICT.json`) and operator approvals govern promotion and hard stops, and catalog-fit never overrides them.

`scripts/catalog_eval_queue.py` sorts within each mode: a confident `fit` (confidence at or above the Jev gate, `scripts/dolios_jev_230.py`, default 0.85) first, then no file or a confidence under the gate, then a confident `skip_install`, `redundant`, or `awareness` at the back. No row is dropped for its catalog-fit verdict. `R-catalog-fit` passes with `advisory: catalog-fit <verdict>` for a confident negative, `verdict fit`, `conf low`, or `no catalog-fit file`. A malformed file fails closed. Hard stops are unchanged and are still evaluated first.

The triage prompt leaves out `next_gate` and `non_goals` along with `intent`, `posture`, `integration_stage`, and `tier_ceiling`, so normal I0 wording ("next gate: trial", "install under $DOLIOS_TMP") is not read as a reason to skip.

`scripts/catalog_fit_triage.py --write` writes the file. The rubric is `data/decision-gates/catalog-fit.v0.json`.

## Hard stops

The only rules that stop host promotion and write a needs-mark row (kind `hard-stop`, the reason starts with the rule ID):

- `HS-live-money`: `risk_class` live-money, or `planned_actions` / observed findings name live-money.
- `HS-release-deploy`: `planned_actions`, `host_actions`, or observed findings name release-deploy.
- `HS-secrets`: `risk_class` secrets, or planned or observed actions name secrets.
- `HS-runtime-takeover`: `risk_class` runtime-takeover, or planned or observed actions name runtime-takeover.
- `HS-gpu-unapproved`: an explicit GPU request (`requires_gpu`, `gpu_device`, `device_passthrough`, or `host_model_lock` true, or a planned `gpu` action) with no `gpu` row in the ops `approvals.tsv` for that stage.
- `HS-pull-over-25gb-unapproved`: a structured or measured download over 25 GB (`download_gb`, `download_gib`, `download_bytes`, `artifact_bytes`, the byte size of a repo-relative `artifact_path`, or the same keys inside `resources`, `resource_manifest`, or `measured`) with no `pull-over-25gb` row there for that stage.

Observed findings are read from `observed_effects`, `observed_findings`, `sandbox_findings`, and `resources.actions`. Each accepts a string, a list of category names, or an object of category to true.

**Structured inputs first, prose fallback at host promotion (2026-12-25).** Hard stops read structured card fields (`risk_class`, planned or observed actions, explicit GPU requests, measured download sizes). Card prose (`uses`, `features`, `tags`, `catalog_tags`, `next_gate`) never blocks a sandboxed eval launch (an I0 or I1 card) or a move to I1 or I2. At host promotion (a stage target of I3 or I4, a ceiling raise to I3, or an integrate launch of an I2+ card), a category whose structured field is absent on the card falls back to the prose keyword and size hits (`prose_fallback_stops` in `scripts/catalog_auto_raise.py`), so cards not yet migrated to structured fields still stop and still get a needs-mark row. A declared `risk_class` (any enum value) ends the prose scan for live-money, runtime-takeover, and secrets; declared action fields end the release-deploy prose scan; a structured GPU field, even `false`, ends the GPU prose scan; and a structured or measured size ends the size prose scan. Once a card carries the structured field, that field decides the category.

**Stage scope.** Hard stops apply to host promotion: a stage target of I3 or I4, a ceiling raise to I3, and an integrate launch of an I2+ card. A sandboxed eval launch (an I0 or I1 card) and a move to I1 or I2 are contained by the lane cage (`--network=none`, capabilities dropped, no GPU device, 512 MiB prefetch cap, throwaway HOME), so no hard stop blocks them. `--launch-check` still prints `skip <slug> gpu-driver` for a slug with a `gpu` or `pull-over-25gb` approval, because `scripts/gpu_lane_driver.sh` runs those lanes one at a time.

**`hard_stop_scope` is enforced.** A scope that says `real install only` (or host install only, install only, host promotion) limits the stop to host promotion. Besides the I0 and I1 launches, such a card also launches at I2 while that launch is an eval lane (ceiling below I3, or a receipt already exists). An integrate launch (I2, ceiling I3 or I4, no receipt) and any I3 or I4 launch stay blocked. magpie (`risk_class: runtime-takeover`, scope real install only) keeps its needs-mark row for a real install and launches its sandboxed eval.

**Approvals.** `approvals.tsv` accepts all six categories: `gpu`, `pull-over-25gb`, `live-money`, `release-deploy`, `runtime-takeover`, `secrets`. Legacy rows `slug, block, decided, note` (or `slug, block`) approve the category at every stage. An optional `stage` column (header `slug block decided note stage`), a third column `slug, block, stage`, or a fifth column approves the category from that stage on. `--launch-check` checks a stage-scoped approval against the stage a host-promotion launch installs (I3 for an I2 integrate launch, or the card stage when it is I4), not I1. A bad block or stage fails closed. When the header has a `stage` column, a blank or missing stage cell also fails closed; only an explicit stage or `*` is accepted.

**Closed slugs.** A slug in `eval/catalog-queue/exclusions.tsv` is closed: it never launches and gets no hard-stop approval row. `catalog_needs_mark.py` still records two non-approval kinds so nothing is hidden:
- `capacity-exclusion`: the exclusion reason is a host memory or VRAM limit (clef-2, tencent-hy4-1-flash, deepseek-v4-1-flash-1017-gguf). It is not a `pull-over-25gb` approval ask.
- `closed-hard-stop`: the closed card carries a structured live-money, release-deploy, secrets, or runtime-takeover stop (antigravity-manager, `risk_class: secrets`).

**`since`.** The UTC date the row first appeared. Regenerating keeps the `since` of a row already in the file; a new row, or an old row with `-`, gets today's UTC date.

**Disk check.** `scripts/gpu_lane_driver.sh` sizes a pull from the structured or measured artifact size (`catalog_auto_raise.py --disk-need <slug>`), and uses 40 GB when the card has none. It does not read GB figures from card prose.

## Inspect one card

```bash
python3 scripts/promotion_rules.py --slug bumblebee --mode apply --target I3
python3 scripts/promotion_rules.py --slug bumblebee --mode ceiling --target I3
```

Each line is `pass` or `fail`, the rule ID, and the detail. Exit 3 when a rule fails.

## Changing a rule

Edit `data/promotion-rules.json` and, for a new rule ID, add its check to `CHECKS` in `scripts/promotion_rules.py`. Loading fails closed when the file and the checks disagree. A rule change is a pipeline change: its own commit, a test, and the catalog-first note.

## Unscored gates and value_criteria (2026-12-17)

- `value_gate` and `modularity_gate` may be `pass`, `fail`, or `unscored`.
- `unscored` means nobody scored the gate. The batch converter `catalog_evq_verdicts.py` writes `unscored` for both gates, because a one-line `STAY In` note scored neither. Before this, it wrote `value_gate: fail` and `modularity_gate: pass`.
- `unscored` never passes a gate, so I2+ (modularity) and I3+ (value) still need a real `pass`. It is not a scored fail: it never demotes a card or lowers a ceiling. `catalog_auto_raise.py --launch-check` adds `needs-scored-eval` for such a card. Launch can still be blocked by other rules, such as R-not-excluded. Hard stops apply to host promotion, not to a sandboxed eval launch.
- Optional `value_criteria` on a verdict: `gap_fill`, `operator_leverage`, `evidence`, `blast_radius`, each `{"met": bool, "note": str}`, matching the Value gate in integration-stages.md. `value_gate` is `pass` only when at least 3 are true. A writer may also require its trial to have run (`"trial_ok": false` turns a 3-of-4 into `fail`); it can never turn fewer than 3 into `pass`.
- A `pass` or `fail` must be backed by `value_criteria` or by a real lane metric. A synthesized `batch_report_verdict` that says `pass` or `fail` without `value_criteria` is malformed.
- Regenerate the synthesized verdicts with `python3 scripts/catalog_evq_verdicts.py --batch evq1107 --regenerate`. Same inputs, same bytes.
