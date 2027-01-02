# X intake 2027-01-01: entries 257, 258

Public catalog notes for this intake. Operator records stay in the private ops repo.
Window 2026-12-31T01:32Z..2027-01-02T01:45Z. One new bookmark (off-topic fellowship promo, not cataloged). 87 new watch posts. Two keepers, I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/257-unsloth-studio.md`, I0, stage card
  `data/stages/unsloth-studio.json`. Unsloth Studio. Code repo
  `unslothai/unsloth`. Repo license Apache-2.0 in `LICENSE` and in
  `pyproject.toml`. GitHub API `license.spdx_id` is `Apache-2.0`. The
  `studio/` directory is AGPL-3.0 (`studio/LICENSE.AGPL-3.0`). Default
  branch `main`. Pin `364199c2eee65a8acae1249980c38d9d84bf4988` (a commit
  object, committer date 2027-01-02T01:24:32Z). It is not `main` HEAD on
  this read. `main` HEAD was `f57b48b22ca43c0916c5a8d9ae8a979596abc7f1`
  (2027-01-02T01:46:24Z). Primary language Python. 86622 stars on this
  read. Console script `unsloth = "unsloth_cli:app"`. Source: @yume_arasaki
  watch list, https://x.com/yume_arasaki/status/2138500043426709785 and
  https://x.com/yume_arasaki/status/2138485297251779067. Docs page named
  by the intake, not re-fetched: https://unsloth.ai/docs/basics/api .
- Entry `sources/entries/258-xing4-1-flash.md`, I0, stage card
  `data/stages/xing4-1-flash.json`. Xing4.1-Flash. Model repo
  `XingChen-AGI/Xing4.1-Flash`. `cardData.license` is `apache-2.0`. Not
  gated. Pin revision `52e468606a97542f6811c282a0d0f72f2fb18c17` (created
  2026-12-30T07:27:12Z, lastModified 2027-01-01T15:59:06Z). Source:
  @alex_verem, https://x.com/alex_verem/status/2139059354418692436.
- Smokes `examples/x-intake-local/smoke_257.py` (20 stub tests) and
  `smoke_258.py` (17 stub tests). The stub tests use no network. Nothing
  was installed. No upstream program was executed. No model file was
  downloaded.
- No TOOLS.md row and no `data/tools.json` row for either slug. Same as
  entries 254-256. The entry files say "None yet."

## Why this passed triage

- Both repos are public. No paid key and no HF token to read them. The
  Unsloth API SPDX id is Apache-2.0. The Xing card license is apache-2.0.
  The Unsloth code repo is not a model file. The Xing revision was not
  downloaded. `usedStorage` at that revision is 572308123784 bytes (about
  572 GB). That size is recorded in the entry and in this note. The stage
  card's scanned fields do not contain it, and they do not contain the
  tokens that the raise scan treats as a device run.
- Unsloth Studio is a later trial candidate beside the local serving stack
  the launcher already starts. Upstream files at the pin register
  `/v1/chat/completions`, `/v1/responses`, and `/v1/messages`, and they
  default tool-call repair on for the GGUF path when the request omits the
  flag. Those are not a Dolios measurement. gfx1151 support for Studio
  tool calls is not a Dolios measurement.
- Xing4.1-Flash does not fit nimo. The model card says 285B total
  parameters and 17B activated per token. Hugging Face `safetensors.total`
  at this revision is 286106822656. Config `num_experts_per_tok` is 8.
  There is no `.gguf` sibling. The model card names SGLang and vLLM, not
  llama.cpp. Catalog-only.
- Neither was installed or run.

## Nimo fit

- AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no
  NVIDIA.
- Unsloth Studio: plausible, not proven. At this pin,
  `docker/DOCKERHUB-ROCM.md` names image `unsloth/unsloth-rocm`. Tag
  `latest` is a training image. Tag `studio` adds Studio and a Vulkan
  llama.cpp for GGUF chat. The file's Radeon 8060S (`gfx1151`) table is
  that training image (a short QLoRA run, an image generation, and a short
  video generation), not a Studio tool-call run. It also names a
  `_grouped_mm` segfault on `gfx1151` during training on the generic
  wheels. `studio/ROCM_RDNA2_APU.md` is about `gfx1033`, where that file
  prefers Vulkan, and it says the Linux Vulkan branch accepts any AMD
  device with no usable ROCm. `studio/install_lemonade_prebuilt.py` is the
  NPU prebuilt path, not a gfx1151 measurement. This intake did not install
  Studio and did not download a GGUF.
- Xing4.1-Flash: no. About 572 GB of files does not fit a usable quant in
  the carve-out, and this revision has no llama.cpp GGUF. Revisit when a
  llama.cpp-supported GGUF is at most about 60 GiB.

## Eval trial

- Unsloth Studio. Compare tool-call validity rate and latency with the
  launcher detect order, on the same local Qwen model. Measures do not
  exist yet. Confirm gfx1151 for the Studio path before a timed run.
  Potential: medium.
- What Dolios uses for local serving, from the launcher, not from the
  TOOLS.md "Default local backend" sentence. `scripts/detect-local-runtime.sh`
  and `scripts/dolios` detect FreeToken (`ft`, :1919), then llama-swap
  (:9292), then llama-server (:8080), then Ollama (:11434), then Shimmy
  (:11435). `data/harnesses.json` `inference_detect_order` is freetoken,
  llama-swap, llama.cpp, ollama, shimmy. `ensure_llama_server` starts
  `llama-server -m "$model" --port 8080 --host 127.0.0.1` when the binary
  is on PATH, :8080 is down, and `DOLIOS_LLAMA_MODEL` or `LOCAL_CODER_MODEL`
  is an existing file. That argv sets no KV-cache type and no offload flag.
  ADR-0014 prefers FreeToken for MoE, keeps llama-server plus llama-swap as
  the GGUF path, keeps Ollama as the adapter, and rejects vLLM as the
  laptop default. The same ADR says a FreeToken-only spine is
  NVIDIA-oriented. This host has no NVIDIA. `config/model-choice.json`
  commits the local model name `qwen3.6:35b` (fallback `qwen2.5:14b`).
  That is an Ollama-style tag, not a GGUF path. The comparison target is
  that detect order on `qwen3.6:35b`. This intake does not change the
  detect order.
- Xing4.1-Flash. No trial. Stay catalog-only until a llama.cpp-supported
  GGUF at most about 60 GiB exists. The open oMLX pull request
  (https://github.com/jundot/omlx/pull/7335, state open, not merged, head
  `03b2b0f3f2fc4d11b7d5cab583a7e3735bcf596e` on this read) is a Mac port,
  not a nimo path. Potential: low.

## Queue mode

Regenerated queue: 205 data rows (was 203), excluded 12. Slug order of the
previous rows is unchanged. The two slugs were inserted, and later `n`
values shifted. No shared row changed except its `n`.

- 257 `unsloth-studio`: row n=76, mode `trial`, between
  `tree-sitter-analyzer` and `write-guard-mcp`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional isolated trial under
  `$DOLIOS_TMP` after a gfx1151 check, tool-call validity rate and latency
  against the launcher detect order on `qwen3.6:35b`. No install in this
  intake. No Feature GO.
- 258 `xing4-1-flash`: row n=78, mode `trial`, between `write-guard-mcp`
  and `agenc`. Not excluded. Stay catalog-only. No download in this
  intake. No Feature GO.

## Other candidates this run

This batch catalogs the two named entries only. Catalog HOLD 70-75 was not edited.

- Duplicate, already cataloged: Orca is entry 229. Tencent Hy4.1-Flash is
  entry 247. This intake does not edit either entry.
- Previously skipped: MiniMax H3 (`Comfy-Org/MiniMax-H3`, video generation,
  off scope), recorded in `docs/automation/x-intake-2026-12-25-notes.md`.
  Still skipped.
- NOTE only, not cataloged: @mattpocockuk on spec-driven development and
  property-testing against spec drift,
  https://x.com/mattpocockuk/status/2138921198729719829.
- NOTE only, not cataloged: a nightly one-change-per-bot self-improvement
  pass that rolls back on regression,
  https://x.com/alex_verem/status/2139055545978098099. Recorded as support
  for the loop this repo already runs (a gate, and no raise when the gate
  has no verdict). This intake does not add a bot.
- TRADING, log only, not cataloged: @ch3nweiii claims about a Grok Bot
  trading setup. No procedure is recorded here.
- SKIP: TRELLIS 3 (not open). MoGe-4D (NVIDIA-only). Fulcra (referral or
  sign-up). Not cataloged.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_257 tests.test_x_intake_smoke_258
python3 examples/x-intake-local/smoke_257.py   # exit 2; metadata only; CLI not run
python3 examples/x-intake-local/smoke_258.py   # exit 2; catalog-only; not downloaded
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

`python3 -m pytest` is not installed on this interpreter. The unittest module
is the same file.

## Smoke and test results (2027-01-01)

- `python3 -m unittest tests.test_x_intake_smoke_257 tests.test_x_intake_smoke_258`:
  37 tests (20 and 17), all PASS, skips=0, seconds=10.052. No network. No
  install. No upstream program.
- `scripts/test_select.py` on the new entry, card, smoke, test, and README
  paths: `mode=affected`, modules `tests.test_stage_registry`,
  `tests.test_x_intake_smoke_257`, `tests.test_x_intake_smoke_258`. The
  queue file was left out so the selector did not switch to full.
  `scripts/run_tests.py` on those three modules: failed=0, skips=0,
  seconds=5.17, jobs=16. `tests.test_stage_registry` alone is 7 tests, all
  PASS, seconds=0.120. The full `tests/test_*.py` suite was not run.
- Host smokes, once each, receipt under this worktree's `tmp/` (gitignored).
  The parent HOME was the real HOME so the console-script search could see
  lane virtualenvs. The fetch child got a temp HOME. `DOLIOS_TMP` was unset.
  - `smoke_257.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `364199c2eee65a8acae1249980c38d9d84bf4988` (`Apache-2.0`, branch `main`)
    matched; the `unsloth` console script is not installed in a lane
    virtualenv and was not run. The fetch recorded commit type `commit`,
    repo `unslothai/unsloth`, and default branch `main`. `installed` false.
    `ran` false. `cli_count` 0.
  - `smoke_258.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `52e468606a97542f6811c282a0d0f72f2fb18c17` (`apache-2.0`; `LICENSE`,
    `config.json`, and `modeling_xing4_1_flash.py` listed; no GGUF sibling)
    matched; catalog-only, too large for nimo at a usable quant, no
    llama.cpp GGUF yet. Revisit when a llama.cpp-supported GGUF fits the
    local carve-out (at most about 60 GiB). `downloaded` false. `inferred`
    false. `ran` false. `has_gguf` false.
  - No upstream program was executed. Nothing was installed. No model file
    was downloaded.
- `scripts/catalog_check.py` PASS. TOOLS.md stage cards 56, stage-only 161
  (159 before these two cards), including unsloth-studio and xing4-1-flash.
  No TOOLS.md row and no `data/tools.json` row for either.
- `scripts/check_untrusted_text.py` on the stage cards, the entries, the
  smokes, the README, and the stub tests: untrusted-text lint ok (9 files).
  The note was linted on its own and passed. `scripts/check_legacy_names.py`
  PASS. `scripts/check_public_paths.py --paths` on the changed files,
  including this note, PASS.
- Counts regenerated from the stage cards: 217 tools registered (was 215).
  I0 96 (was 94). Awareness 109 (was 107). Both new slugs are `trial`.
  They are not excluded. The new cards have no `tier_ceiling`, so the
  missing-field count for that field went from 70 to 72. No ceiling was
  written.
- `catalog_auto_raise.py --slug unsloth-studio --dry-run` printed `skip`
  with `R-modularity-gate: no verdict` and wrote nothing. The same command
  on `xing4-1-flash` printed the same skip. A card with no scored verdict
  cannot pass that gate. The scanned card fields do not name a device run
  and do not name a size over 25 GB, so this dry-run did not refuse on
  those stops. Both cards stayed `integration_stage` I0, with no ceiling
  and no promotion history. Do not apply a raise in a catalog pass.
- Checked on 2027-01-01 with no token: the GitHub API for `unslothai/unsloth`
  (pin commit reachable, type `commit`, SPDX `Apache-2.0`, default branch
  `main`) and the Hugging Face model API for `XingChen-AGI/Xing4.1-Flash`
  (revision sha matched, card license `apache-2.0`, no GGUF sibling).
  Nothing was installed.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- Stay at I0 until a later trial. Do not treat a metadata match as that trial.
- Unsloth Studio: under `$DOLIOS_TMP`, confirm gfx1151 / Radeon 8060S
  support for the Studio path before a timed run. Then compare tool-call
  validity rate and latency with the launcher detect order on `qwen3.6:35b`.
  Do not treat `studio/` as Apache-2.0. Do not execute the `unsloth`
  console script in this intake.
- Xing4.1-Flash: no download. Revisit only when a llama.cpp-supported GGUF
  is at most about 60 GiB. Read that file's license and size before any
  pull. Do not stand up vLLM for this card. The oMLX pull request is not
  the nimo path.
- Do not apply `catalog_auto_raise.py` to these cards in a catalog pass.
