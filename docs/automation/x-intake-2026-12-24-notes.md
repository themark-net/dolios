# X intake 2026-12-24: entries 245, 246, 247

Public catalog notes for this intake batch. Operator records stay in the private ops repo.
Date: 2026-12-24. Three keepers, all I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/245-gepa.md`, I0, stage card `data/stages/gepa.json`. GEPA
  (`gepa-ai/gepa`, MIT, `license.spdx_id` MIT, Python, PyPI `gepa` 0.1.4,
  `requires-python` `>=3.10, <3.16`, core dependencies empty, package root `src/gepa`,
  revision `a1c0d0339aaac1b547448c3b7f0aa7eab63ecc47`, committer 2026-12-09T20:28:11Z).
  Skill file at the pin: `.claude/skills/gepa-optimize-anything/SKILL.md`. Source:
  @_avichawla https://x.com/_avichawla/status/2136066901579345962.
- Entry `sources/entries/246-hindsight.md`, I0, stage card `data/stages/hindsight.json`.
  Hindsight (`hindsightai/hindsight`, MIT, `license.spdx_id` MIT, formerly
  `vectorize-io/hindsight`, revision `fc7ea87f381ddba852e4038da6d8fb1539415ec7`,
  committer 2026-12-23T21:02:23Z). PyPI `hindsight-api`, `hindsight-client` 1.4.1, and
  `hindsight-embed` 1.4.1 (`requires-python` `>=3.11`). The embed README footer says
  Apache-2.0; this intake catalogs the SPDX id. Source: @DanKornas
  https://x.com/DanKornas/status/2136034720211509745, reposting @hindsightdotai
  https://x.com/hindsightdotai/status/2135767402709397743 (v2.1 Hermes plugin).
- Entry `sources/entries/247-tencent-hy4-1-flash.md`, I0, stage card
  `data/stages/tencent-hy4-1-flash.json`. Tencent Hy4.1-Flash
  (`tencent/Hy4.1-flash`, Tencent Hy License, `cardData.license` `other`,
  `license_name` `tencent-hy-license`, not gated, revision
  `e08355106a4203e212bc512c809912a28d2509ff`). Community quant
  `vcruz305/Hy4.1-Flash-SAGE-REXL3-5.36bpw` (exllamav3/rexl3, not gated, revision
  `921925b965d74e1c7dd45884b8a6025f1fc1673c`). Both revisions are the 2026-12-24
  intake record. This worktree did not re-fetch the cards and did not download
  weights. Source: @yume_arasaki
  https://x.com/yume_arasaki/status/2136250583422210469 and
  https://x.com/yume_arasaki/status/2136251246399086618.
- Smokes `examples/x-intake-local/smoke_245.py` (9 stub tests), `smoke_246.py` (10),
  and `smoke_247.py` (9). No network. Nothing was installed. No weights were loaded.

## Why these passed triage

- 245: public MIT repo. Pure Python library. A later trial can use a local
  OpenAI-compatible endpoint or a custom evaluator callable. No NVIDIA stack and no
  paid key for that shape. Not installed here.
- 246: public MIT repo. Local Python embed or a self-hosted server, with a local LLM
  endpoint. No NVIDIA stack, no paid key, and no Hindsight Cloud are required for
  that local mode. Not installed and not started here. The embed CLI's first command
  can download dependencies and start a daemon, so the smoke does not call it.
- 247: public weights, not gated, no paid key to read the card. Too big for nimo.
  Official INT4 82.58 GiB and SAGE-REXL3 101.45 GiB are intake text and both exceed
  the 64 GiB VRAM carve-out. SAGE-REXL3 targets ExLlamaV3 on CUDA. No local ROCm
  GGUF. License is the Tencent Hy License, not MIT and not Apache-2.0. Catalog-only.

## Nimo fit

- 245 GEPA: pure Python. Runs with a local evaluator. The `full` extra pulls litellm
  and other third-party packages and was not installed. Poster claims about the omni
  meta-optimizer (GEPA, AutoResearch, and Meta-Harness) are not a Dolios measurement.
- 246 Hindsight: local embed or self-hosted server. Embed docs name ollama and an
  OpenAI-compatible endpoint. Upstream text also names lmstudio and llamacpp; those
  two names were not re-checked here. Not started here.
- 247 Hy4.1-Flash: 220B total / 12B active, native vision, 1M context, and a claimed
  74.9% OSWorld 2.1 are upstream claims, not a Dolios measurement. SAGE-REXL3 claims
  97.29% next-token agreement versus BF16. That figure was not remeasured. Even with
  Engram offload, the intake sizes stay over the carve-out. Weights were not
  downloaded and the model was not loaded.

## Queue mode

Regenerated queue: 193 data rows, excluded 12. Slug order of the previous rows is
unchanged. `gepa` and `hindsight` were inserted in order, and later `n` values
shifted. `tencent-hy4-1-flash` is omitted.

- 245 `gepa`: row n=30, mode `trial`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional keyless trial on nimo under
  `$DOLIOS_TMP` of `optimize_anything` with a local evaluator, `max_evals` set, and
  `output_dir` under that temp dir. No install in this intake. No Feature GO.
- 246 `hindsight`: row n=36, mode `trial`. Not excluded. Optional keyless trial on
  nimo under `$DOLIOS_TMP` of `hindsight-embed` against one local OpenAI-compatible
  endpoint, with `HOME` pointed at that temp dir. No install in this intake. No
  Feature GO.
- 247 `tencent-hy4-1-flash`: excluded. Reason: official INT4 82.58 GiB and SAGE-REXL3
  101.45 GiB both exceed the nimo 64 GiB VRAM carve-out. SAGE-REXL3 targets
  ExLlamaV3/CUDA. No local ROCm GGUF. Catalog-only 2026-12-24. No trial row. No
  Feature GO.

## Other candidates this run

This batch catalogs the three named entries only. No other candidate was added.
Catalog HOLD 70-75 was not edited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_245 tests.test_x_intake_smoke_246 tests.test_x_intake_smoke_247
python3 examples/x-intake-local/smoke_245.py   # exit 2 until gepa is present
python3 examples/x-intake-local/smoke_246.py   # exit 2 until hindsight-embed is present
python3 examples/x-intake-local/smoke_247.py   # exit 2, catalog-only, never loads weights
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

## Smoke and test results (2026-12-24)

- Stub tests inside `scripts/run_tests.py`: `tests.test_x_intake_smoke_245` 9 tests,
  `tests.test_x_intake_smoke_246` 10, `tests.test_x_intake_smoke_247` 9. All PASS,
  skips=0. No network. No weight load. No package install.
- Host smokes, packages and weights absent, receipts outside the repo:
  - `smoke_245.py` exit 2, `FAIL_CANNOT_RUN_HERE`: gepa is not installed locally.
  - `smoke_246.py` exit 2: hindsight-embed is not installed locally.
  - `smoke_247.py` exit 2: Tencent Hy4.1-Flash is too big for nimo; no local ROCm
    GGUF (official INT4 82.58 GiB and SAGE-REXL3 101.45 GiB exceed the 64 GiB VRAM
    carve-out).
- `scripts/catalog_check.py` PASS. Stage cards 56, stage-only 149, including GEPA,
  Hindsight, and Tencent Hy4.1-Flash. No TOOLS.md row and no `data/tools.json` row.
- `scripts/check_untrusted_text.py` on the stage cards and entries:
  untrusted-text lint ok (388 files). The note was linted on its own and passed.
  `scripts/check_legacy_names.py` PASS. `scripts/check_public_paths.py --paths` on
  the changed files, including this note, PASS.
- Counts regenerated from the stage cards: 205 tools registered (was 202). I0 108
  (was 105). Awareness 97 (was 94). `gepa` and `hindsight` are `trial`.
  `tencent-hy4-1-flash` is excluded.
- Affected tests: `scripts/test_select.py` on every changed path except the two
  `.tsv` files selected 19 modules (`mode=affected`). A `.tsv` path is an unknown
  file to the selector and forces `mode=full` by itself. The run added the modules
  that name `queue.tsv` and were not already in that 19
  (`tests.test_check_public_paths`, `tests.test_catalog_eval_queue_exclusions`,
  `tests.test_catalog_eval_queue_order`, `tests.test_catalog_eval_queue_determinism`,
  `tests.test_catalog_eval_queue_fail_recover`) and the two modules that read the
  live exclusions file (`tests.test_catalog_exclusion_hold`,
  `tests.test_catalog_needs_mark_scope`). `scripts/run_tests.py` on those 26
  modules: failed=0, skips=0, seconds=33.55, jobs=16. The full `tests/test_*.py`
  suite was not run.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- 245: optional keyless trial of `optimize_anything` with a local evaluator under
  `$DOLIOS_TMP`. Exit 0 on that smoke means the `gepa` engine is registered. It is
  not a measured search.
- 246: optional keyless trial of `hindsight-embed` with `HOME` under `$DOLIOS_TMP`.
  Exit 0 means the embed interface is present. It does not mean a daemon started.
- 247: stay catalog-only. Do not download weights. Do not start ExLlamaV3.
