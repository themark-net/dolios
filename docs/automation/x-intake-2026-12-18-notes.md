# X intake 2026-12-18 (daily run): entry 240

Public catalog notes for this intake batch. Operator records stay in the private ops repo.
Window: 2026-12-18T01:37:22Z through 2026-12-19T01:34:25Z. 2 new bookmarks, both off-scope.
45 watch posts. One keeper.

## What landed

- Entry `sources/entries/240-local-deep-research.md`, I0 awareness, stage card
  `data/stages/local-deep-research.json`. Local-LLM agentic deep research harness with a web UI
  (`ldr-web`), an MCP server (`ldr-mcp`), a SQLCipher-encrypted local knowledge base, and a
  retrieval benchmark suite (LearningCircuit/local-deep-research, MIT, commit ceec2e85,
  2026-12-19T00:35:22Z, 2026-12-18 16:35 PT). Source: @alex_verem's post
  https://x.com/alex_verem/status/2133833666195513451 in the thread
  https://x.com/alex_verem/status/2133833653432307877 (watch list). Author scores are theirs,
  not verified. Complements Entry 211, which is prompt-only.
- Smoke `examples/x-intake-local/smoke_240.py`, 15 stub tests (no network). GitHub metadata only
  (commit object at the pin, `license.spdx_id` MIT). Exit 2: the harness is not installed and
  not run. Never installs or runs upstream code.

## Why this one passed triage

- Public repo, MIT, no account, no key, no spend.
- The authors' model class (Qwen3.6-27B on a 24 GB GPU) fits the nimo memory class
  (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out).
- It is an executable local harness plus MCP server plus benchmark suite, beside Entry 211's
  prompt-only skill.

## Nimo fit

- 240 Local Deep Research: direct fit for that model class (Qwen3.6-27B on a 24 GB GPU sits
  inside the about 64 GiB carve-out). Author figures (about 95% SimpleQA, n=500; 77%
  xbench-DeepSearch, n=100) are theirs, not a Dolios measurement. Described local paths are
  llama.cpp, Ollama, and OpenAI-compatible servers. Not tried in this intake.

## Queue mode

- 240 Local Deep Research: `trial`. Optional keyless trial on nimo under `$DOLIOS_TMP` of the
  local harness on one small research question beside Entry 211. No install in this intake.
  No paid key, no account, no Feature GO. Not listed in `eval/catalog-queue/exclusions.tsv`.

## Other candidates this run

- 2 new bookmarks: both off-scope. Not cataloged.
- 45 watch posts. One keeper (Entry 240).
- 2 trading posts: logged only for the parked trading desks. Not cataloged here.
- Redis Iris Agent Memory: commercial/paid post. Not cataloged.
- QVAC Grid: skipped, NVIDIA-only.
- DeepSeek-V4.1-Flash-1214: skipped, larger than a single nimo.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_240
python3 examples/x-intake-local/smoke_240.py   # exit 2: metadata only, harness not run
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

## Smoke and test results (2026-12-18)

- Stub tests: `python3 -m unittest tests.test_x_intake_smoke_240` ran 15 tests, OK. No network.
- `smoke_240.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Commit ceec2e85 and MIT matched. Harness not
  installed and not run.
- `scripts/catalog_check.py` passed. `scripts/check_untrusted_text.py` passed (374 files).
- Catalog HOLD 70-75 untouched. Counts regenerated from the stage cards (198 tools). Queue row
  is `trial`. No exclusion row added.

## Next (240)

- Catalog HOLD 70-75 untouched. No Feature GO.
