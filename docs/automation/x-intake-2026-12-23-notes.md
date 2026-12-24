# X intake 2026-12-23: entries 242, 243, 244

Public catalog notes for this intake batch. Operator records stay in the private ops repo.
Date: 2026-12-23. Three keepers, all I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/242-nemochonk-nano-95b-a7b.md`, I0, stage card
  `data/stages/nemochonk-nano-95b-a7b.json`. NemoChonk Nano (Mistral 5 Nano 95B-A7B Preview).
  Hugging Face `mistralai/NemoChonk-Nano-95B-A7B-Preview`, Mistral 5 Ecosystem Open-Weight
  License (modified MIT with a 2026 attribution notice and a commercial-scale condition; not
  plain MIT; not gated), revision `001e8a39c5a0559a4da5683056bcc5547f0a2a18`. Unsloth GGUF
  revision `230bd63684ec5070de38c6feecec8ce2767de429`. AMD Strix Halo ROCmFP4 GGUF revision
  `a5226e067fbf7b00aa96520c5e974f2bcf2fc8dd`. Benchmark page
  https://gufo.blog/benchmarks/nemochonk-nano (timings there are not a Dolios measurement).
  Source: @yume_arasaki
  https://x.com/yume_arasaki/status/2135888184860950943 and
  https://x.com/yume_arasaki/status/2135889250394714320.
- Entry `sources/entries/243-tameru-compaction-system.md`, I0, stage card
  `data/stages/tameru-compaction-system.json`. Tameru
  (`0xWhiteMage/tameru-compaction-system`, Apache-2.0, Python 3.10+, standard-library core,
  revision `ae1a20820d14cdd7bef044172297d91ad36492f0`). Related Hermes plugin is a separate
  repo and is not part of this pin. Source: @yume_arasaki
  https://x.com/yume_arasaki/status/2135710709564781015 and
  https://x.com/yume_arasaki/status/2135710830746595535, roundup
  https://x.com/yume_arasaki/status/2135526641531294045.
- Entry `sources/entries/244-headroom.md`, I0, stage card `data/stages/headroom.json`.
  Headroom (`headroomlabs-ai/headroom`, Apache-2.0, Python, PyPI `headroom-ai`, revision
  `28b03933cebde35596cd806410e61ea5d577f54a`). Source: @yume_arasaki
  https://x.com/yume_arasaki/status/2135526641531294045 and @alex_verem
  https://x.com/alex_verem/status/2135465182478647653.
- Smokes `examples/x-intake-local/smoke_242.py` (11 stub tests), `smoke_243.py` (10), and
  `smoke_244.py` (9). No network. Nothing was installed.

## Why these passed triage

- 242: public weights, not gated, no paid key. GGUF and an ROCmFP4 build exist for a local path
  with no NVIDIA stack. Same job as the local coding and agent lane (`qwen3.6:35b`, Entries
  217, 239, and 241). License is cataloged as the Mistral ecosystem license, not plain MIT.
- 243: public Apache-2.0 repo. Default extract path is local Python with an empty dependency
  list and no extra model call. CPU only.
- 244: public Apache-2.0 repo. Local library, proxy, and MCP server. No NVIDIA stack and no
  paid key for a local `compress` call. Heavier than Tameru (Python 3.11+ and third-party
  packages). Not started as a proxy or MCP server in this intake.

## Nimo fit

- 242 NemoChonk Nano: the upstream size class (95.2B total / 6.7B active, card claims) fits
  the about 64 GiB VRAM carve-out plus 61 GB RAM when a 4-bit, Compact, Ultra, or ROCmFP4
  GGUF is already local. Strata Compact 38.15 GB (94.58% next-token agreement) and Ultra
  50.7 GB (98.25%) are intake text. They were not on the Gufo page and are not a Dolios
  measurement. Weights were not downloaded and the model was not loaded.
- 243 Tameru: pure Python 3.10+ standard-library core. Runs on CPU. No GPU, no account, no
  paid key for the default extract path. Not installed here.
- 244 Headroom: local Python library. Upstream claims about 20% fewer tokens for coding
  agents and 60-95% fewer for JSON. Those figures are not a Dolios measurement. Not
  installed here.

## Queue mode

All three are `trial`. Not listed in `eval/catalog-queue/exclusions.tsv`. No exclusion row
added. Regenerated queue: 191 data rows, 11 excluded (unchanged exclusion file).

- 242 `nemochonk-nano-95b-a7b`: row n=51. Optional keyless trial on nimo under `$DOLIOS_TMP`
  of one already-local GGUF quant beside `qwen3.6:35b` on one small coding task. No weight
  download in this intake. No Feature GO.
- 243 `tameru-compaction-system`: row n=71. Optional keyless trial on nimo under
  `$DOLIOS_TMP` of `compress_context` on one local tool log, with recovery storage left
  off. No install in this intake. No Feature GO.
- 244 `headroom`: row n=31. Optional keyless trial on nimo under `$DOLIOS_TMP` of
  `headroom.compress` on one local JSON tool log. No install in this intake. No Feature GO.

## Other candidates this run

This batch catalogs the three named entries only. No other candidate was added. Catalog
HOLD 70-75 was not edited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_242 tests.test_x_intake_smoke_243 tests.test_x_intake_smoke_244
python3 examples/x-intake-local/smoke_242.py   # exit 2 until a local GGUF is present
python3 examples/x-intake-local/smoke_243.py   # exit 2 until tameru is present
python3 examples/x-intake-local/smoke_244.py   # exit 2 until headroom-ai is present
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

## Smoke and test results (2026-12-23)

- Stub tests inside `scripts/run_tests.py`: `tests.test_x_intake_smoke_242` 11 tests,
  `tests.test_x_intake_smoke_243` 10, `tests.test_x_intake_smoke_244` 9. All PASS, skips=0.
  No network. No weight load. No package install.
- Host smokes, weights and packages absent, receipts outside the repo:
  - `smoke_242.py` exit 2, `FAIL_CANNOT_RUN_HERE`: NemoChonk GGUF weights are not
    downloaded locally; llama-server found at `/usr/bin/llama-server` and not started.
  - `smoke_243.py` exit 2: tameru package/checkout is not installed locally.
  - `smoke_244.py` exit 2: headroom-ai is not installed locally.
- `scripts/catalog_check.py` PASS. Stage cards 56, stage-only 146, including Headroom,
  NemoChonk Nano 95B-A7B, and Tameru Compaction System. No TOOLS.md row and no
  `data/tools.json` row.
- `scripts/check_untrusted_text.py` on the 12 new entry, card, smoke, and test files:
  untrusted-text lint ok (the note was linted on its own and passed).
  `scripts/check_legacy_names.py` PASS. `scripts/check_public_paths.py --paths` on the
  changed files, including this note, PASS.
- Counts regenerated from the stage cards: 202 tools registered (was 199). I0 105 (was
  102). Awareness 94 (was 91). Queue rows for the three slugs are `trial`.
- Affected tests: `scripts/test_select.py` on every changed path except
  `eval/catalog-queue/queue.tsv` selected 19 modules (`mode=affected`). The `.tsv` suffix
  is an unknown file to the selector and would force `mode=full` by itself. The run added
  the modules that name `queue.tsv` and was not already in that 19
  (`tests.test_check_public_paths`, `tests.test_catalog_eval_queue_exclusions`,
  `tests.test_catalog_eval_queue_order`, `tests.test_catalog_eval_queue_determinism`,
  `tests.test_catalog_eval_queue_fail_recover`). `scripts/run_tests.py` on those 24
  modules: failed=0, skips=0, seconds=38.11, jobs=16. The full `tests/test_*.py` suite
  was not run.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- 242: optional keyless trial of one already-local GGUF beside `qwen3.6:35b`. Do not download
  weights in catalog work.
- 243: optional keyless trial of `compress_context` with recovery storage left off.
- 244: optional keyless trial of `headroom.compress` on one local JSON tool log. Exit 0 on
  that smoke means the evidence marker survived. It is not a measured token saving.
