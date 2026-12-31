# X intake 2026-12-30: entries 254, 255, 256

Public catalog notes for this intake. Operator records stay in the private ops repo.
2026-12-30 daily X intake. Three keepers, I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/254-project-maya.md`, I0, stage card
  `data/stages/project-maya.json`. Project Maya. Code repo `mw00/project-maya`.
  License MIT in `LICENSE`. GitHub API `license.spdx_id` is `MIT`. Default
  branch `main`. Pin `580ba5b5aeb9c1d21c952ab5e4ce896f2374d0a8` (HEAD of
  `main` at intake). Primary language C++. About 4.6k stars on this read.
  Source: @yume_arasaki watch list,
  https://x.com/yume_arasaki/status/2138304120792773046.
- Entry `sources/entries/255-horizonkv.md`, I0, stage card
  `data/stages/horizonkv.json`. HorizonKV. Code repo `ashhart/HKV` (repository
  name HKV, project name HorizonKV). License MIT in `LICENSE`. GitHub API
  `license.spdx_id` is `MIT`. Default branch `main`. Version v0.9.0 on this
  read. Primary language Python. Pin
  `9e08461fee4a88f48292170f832b155ad542dc96` (HEAD of `main` at intake).
  Source: @yume_arasaki,
  https://x.com/yume_arasaki/status/2138151730571555128. Explainer:
  https://x.com/yume_arasaki/status/2138122917049217482.
- Entry `sources/entries/256-spool.md`, I0, stage card `data/stages/spool.json`.
  Spool. Code repo `matt-quant-heads-io/spool`. License MIT in `LICENSE`.
  GitHub API `license.spdx_id` is `MIT`. Default branch `main`. Pin
  `fefc97f012ae3e1a982fc38b30dda246983c21ab` (HEAD of `main` at intake).
  Source: @MatthewSiper, saved bookmarks,
  https://x.com/MatthewSiper/status/2138102359720906985.
- Smokes `examples/x-intake-local/smoke_254.py`, `smoke_255.py`, and
  `smoke_256.py` (16 stub tests each). The stub tests use no network.
  Nothing was installed. No upstream program was executed.

## Why this passed triage

- The three repos are public. No paid key to read them. The API SPDX id is
  MIT on each pin. The code repos are not weight files. Nothing was
  downloaded. Pack sizes for Project Maya were not measured, so a later
  trial has to check the 25 GB pull hard stop before any GGUF download.
  Model licenses and GGUF pack licenses were not checked. The code license
  is not a weight license.
- Project Maya is a later trial candidate beside the GGUF path the launcher
  already starts. Upstream claims about 26B-748B MoE serving, a browser UI,
  and compatible APIs are not a Dolios measurement. gfx1151 support is
  unverified. The 748B end of that range does not fit the 64 GiB carve-out.
- HorizonKV is a later trial candidate for long-context memory. The upstream
  README's AMD receipt is an RX 9070 XT on ROCm 7.2. That is not gfx1151.
  The vLLM connector is not the path Dolios starts.
- Spool is a later trial candidate for an offline swarm run. The first run
  needs no GPU, no model download, and no API key. That was not run here.
  The upstream Polymarket demo and any market connection are non-goals.
- None of the three was installed or run.

## Nimo fit

- AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no
  NVIDIA.
- Project Maya: plausible, not proven. Unified memory matches the shape of
  the upstream claim. Whether the AMD path covers gfx1151 / Radeon 8060S is
  unverified. This intake did not install it and did not download a pack.
- HorizonKV: possible, not proven. The only AMD report in the intake is
  RX 9070 XT. gfx1151 / Radeon 8060S is not stated.
- Spool: good on paper. The first run is offline and needs no GPU. Later
  runs can use a local model. Not installed and not run here.

## Eval trial

- Project Maya. Compare one MoE GGUF at one context length with the
  `llama-server` start in `scripts/dolios`. Measures: prompt speed, generation
  speed, time to first token, memory use, output quality, and cost (speed,
  memory footprint, local compute versus API spend). This intake spent
  nothing. Confirm gfx1151 before a timed run. Potential: medium.
- What Dolios uses for local serving, from the launcher, not from the
  TOOLS.md "default backend" sentence. `scripts/detect-local-runtime.sh` and
  `scripts/dolios` detect FreeToken (`ft`, :1919), then llama-swap (:9292),
  then llama-server (:8080), then Ollama (:11434), then Shimmy (:11435).
  `data/harnesses.json` `inference_detect_order` is that same list.
  `ensure_llama_server` starts `llama-server -m "$model" --port 8080 --host
  127.0.0.1` when the binary is on PATH, :8080 is down, and
  `DOLIOS_LLAMA_MODEL` or `LOCAL_CODER_MODEL` is an existing file. That argv
  sets no KV-cache type and no offload flag. ADR-0014 prefers FreeToken for
  MoE, keeps llama-server plus llama-swap as the GGUF path, keeps Ollama as
  the adapter, and rejects vLLM as the laptop default. The same ADR says a
  FreeToken-only spine is NVIDIA-oriented. This host has no NVIDIA.
  `config/model-choice.json` commits the local model name `qwen3.6:35b`
  (fallback `qwen2.5:14b`). That is an Ollama-style tag, not a GGUF path.
- Cataloged tools are a different fact from that launcher order. Ollama has
  a TOOLS.md row whose cell still says "Default local backend", and
  `data/stages/ollama.json` is I3, intent `host_runtime`, with evidence
  `make:smoke-litellm-ollama` and `receipt:eval/integrate/ollama/receipt.json`.
  Its non-goal is "preferred over FreeToken". That row is the active adapter
  and the I3 host runtime. The "default" sentence is older than ADR-0014.
  llama.cpp (server mode) has a TOOLS.md row, and
  `data/stages/llama-cpp-server-mode.json` is I1, intent `catalog_default`,
  tier ceiling I1, evidence list empty. The launcher code is active. The
  catalog stage is I1. llama.cpp ngram-mod has a TOOLS.md row and stage I3.
  That card is the speculative-decoding probe, not a MoE server. Kolibri-1
  has a TOOLS.md row and stage I0. Its serving note is vLLM, which is not
  the nimo path. Laguna S 2.1 (entry 073, TOOLS.md row, stage I1) is a
  cataloged MoE weight, not a server. This intake does not edit entry 073.
  FreeToken, llama-swap, and Shimmy are harness slots in
  `data/harnesses.json` and in `scripts/dolios`. They have no TOOLS.md row
  and no stage card. vLLM has no TOOLS.md row and is not in the detect
  order. `dolioslib/lane_graph.py` lists `vllm` as a tracing provider name.
  `docs/ops/local-cloud-split.md` is behind the launcher: its table lists
  llama-swap or llama-server first, both toward :8080, then Shimmy, then
  Ollama, and the quick start still shows `ollama serve`. It does not list
  FreeToken first. The live ports are llama-swap :9292 and llama-server
  :8080.
- HorizonKV. A later trial compares long-context memory use, speed, and
  retrieval quality with the KV cache of that `llama-server` start. There
  is no Dolios-owned KV offload to replace. Related to entry 254 only as
  another local-inference candidate. Potential: medium.
- Spool. A later trial is the offline first run, or a later run on the
  local llama.cpp path, under `$DOLIOS_TMP`, with no market connection and
  no Polymarket demo. Do not stand up vLLM for that trial. Entry 253
  msgboard is the nearest cataloged board. Its stage card
  `data/stages/msgboard.json` is I1 now. The uses line records a keyless
  local trial, and the card does not adopt msgboard in place of handoff
  documents or the decision queue. The entry file's Status line still says
  I0. This intake does not edit entry 253 or that stage card. The live
  handoff path stays first-party: AGENTS.md worksheets, `./dolios decision
  queue put|next` (`scripts/dolios_jev_230.py`), and the handoff files
  `dolioslib/toolsets.py` writes. Related context only, with no description
  added here: https://x.com/Letta_AI/status/2137912782268068219. Potential:
  medium.

## Queue mode

Regenerated queue: 202 data rows (was 199), excluded 12. Slug order of the
previous rows is unchanged. The three slugs were inserted in order, and
later `n` values shifted. No shared row changed except its `n`.

- 254 `project-maya`: row n=62, mode `trial`, between
  `ponytail-skills-pack` and `project-process-bootstrap`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional isolated trial under
  `$DOLIOS_TMP` after a gfx1151 check, on one MoE GGUF and one context
  length, beside the `llama-server` start. No install in this intake. No
  Feature GO.
- 255 `horizonkv`: row n=38, mode `trial`, between `hiroute` and `jcode`.
  Not excluded. Optional isolated trial under `$DOLIOS_TMP` of long-context
  memory, speed, and retrieval quality against the `llama-server` KV cache.
  No install in this intake. No Feature GO.
- 256 `spool`: row n=72, mode `trial`, between `sponsio` and `squadra`.
  Not excluded. Optional isolated trial under `$DOLIOS_TMP` of the offline
  first run, or a local llama.cpp run, with no market connection. No
  install in this intake. No Feature GO.

## Other candidates this run

This batch catalogs the three named entries only. Catalog HOLD 70-75 was not edited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_254 tests.test_x_intake_smoke_255 tests.test_x_intake_smoke_256
python3 examples/x-intake-local/smoke_254.py   # exit 2; metadata only; not installed
python3 examples/x-intake-local/smoke_255.py   # exit 2; metadata only; not installed
python3 examples/x-intake-local/smoke_256.py   # exit 2; metadata only; not installed
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

`python3 -m pytest` is not installed on this interpreter. The unittest module
is the same file.

## Smoke and test results (2026-12-30)

- `python3 -m unittest tests.test_x_intake_smoke_254 tests.test_x_intake_smoke_255 tests.test_x_intake_smoke_256`:
  48 tests (16 each), all PASS, skips=0, seconds=17.345. No network. No
  install. No upstream program.
- The same three modules inside `scripts/run_tests.py`, with the 19 modules
  `scripts/test_select.py` selected for this diff (`mode=affected`, queue
  file left out so the selector did not switch to full) plus the seven
  modules the 2026-12-24 intake ran for a `queue.tsv` change: 26 modules,
  failed=0, skips=0, seconds=30.84, jobs=16. The full `tests/test_*.py` suite
  was not run.
- Host smokes, once each, receipt and `HOME` and `DOLIOS_TMP` under this
  worktree's `tmp/`:
  - `smoke_254.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `580ba5b5aeb9c1d21c952ab5e4ce896f2374d0a8` (`MIT`, branch `main`)
    matched; not installed and not run. The fetch recorded commit type
    `commit`, repo `mw00/project-maya`, and default branch `main`.
    `installed` false. `ran` false.
  - `smoke_255.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `9e08461fee4a88f48292170f832b155ad542dc96` (`MIT`, branch `main`)
    matched; not installed and not run. The fetch recorded commit type
    `commit`, repo `ashhart/HKV`, and default branch `main`. `installed`
    false. `ran` false. The smoke does not re-check the v0.9.0 tag.
  - `smoke_256.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `fefc97f012ae3e1a982fc38b30dda246983c21ab` (`MIT`, branch `main`)
    matched; not installed and not run. The fetch recorded commit type
    `commit`, repo `matt-quant-heads-io/spool`, and default branch `main`.
    `installed` false. `ran` false.
  - No upstream program was executed. The empty temp HOME was still empty
    after the three runs.
- `scripts/catalog_check.py` PASS. TOOLS.md stage cards 56, stage-only 158
  (155 before these three cards), including project-maya, horizonkv, and
  spool. No TOOLS.md row and no `data/tools.json` row for any of the three.
- `scripts/check_untrusted_text.py` on the stage cards, the entries, the
  smokes, the README, and the stub tests: untrusted-text lint ok (13 files).
  The note was linted on its own and passed. `scripts/check_legacy_names.py`
  PASS. `scripts/check_public_paths.py --paths` on the changed files,
  including this note, PASS.
- Counts regenerated from the stage cards: 214 tools registered (was 211).
  I0 97 (was 94). Awareness 106 (was 103). The three new slugs are `trial`.
  They are not excluded. The new cards have no `tier_ceiling`, so the
  missing-field count for that field went from 66 to 69. No ceiling was
  written.
- `catalog_auto_raise.py --slug project-maya --dry-run` printed `skip` with
  `R-modularity-gate: no verdict` and wrote nothing. A card with no scored
  verdict cannot pass that gate. The same command on `quipu` printed the
  same skip today.
- `catalog_auto_raise.py --slug horizonkv --dry-run` printed `refuse` with
  `HS-gpu-unapproved`: the card text names HIP and CUDA (prose fallback; no
  structured GPU field; no gpu row in approvals.tsv for I3). It wrote
  nothing.
- `catalog_auto_raise.py --slug spool --dry-run` printed `refuse` with
  `HS-gpu-unapproved`: the card text contains the token `gpu` because the
  offline first run needs no GPU. It wrote nothing.
- All three cards stayed `integration_stage` I0, with no ceiling and no
  promotion history. Do not apply a raise in a catalog pass.
- Checked on 2026-12-30 with no token: the GitHub API for
  `mw00/project-maya`, `ashhart/HKV`, and `matt-quant-heads-io/spool` (each
  pin commit reachable, type `commit`, SPDX `MIT`, default branch `main`).
  Nothing was installed.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- Stay at I0 until a later trial. Do not treat a metadata match as that trial.
- Project Maya: under `$DOLIOS_TMP`, confirm gfx1151 / Radeon 8060S support
  before a timed run. Then one MoE GGUF and one context length against the
  `llama-server` start in `scripts/dolios`. Read the pack license before any
  download. Do not treat a model pack as MIT because the code is MIT.
- HorizonKV: under `$DOLIOS_TMP`, compare long-context memory, speed, and
  retrieval quality with the KV cache of that same `llama-server` start,
  which sets no cache-type flag. The RX 9070 XT receipt is a different GPU.
- Spool: under `$DOLIOS_TMP`, the offline first run, or a local llama.cpp
  run. No Polymarket demo. No market connection. No vLLM install. Do not
  edit entry 253. Handoff docs and the decision queue stay the live path.
- Do not apply `catalog_auto_raise.py` to these cards in a catalog pass.
