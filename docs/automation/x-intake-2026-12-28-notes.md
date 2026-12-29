# X intake 2026-12-28: entries 251 and 252

Public catalog notes for this intake. Operator records stay in the private ops repo.
2026-12-28 daily X intake. Two keepers, both I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/251-quipu.md`, I0, stage card `data/stages/quipu.json`.
  Quipu. Code repo `limeflash/quipu`. README license is MIT OR Apache-2.0
  (`LICENSE-MIT` and `LICENSE-APACHE`). GitHub API `license.spdx_id` is
  `Apache-2.0`. Default branch `main`. Pin
  `ae722275418da5cd6cfd739ffc910d47a4b6be1e` (committed 2026-12-28T17:32:59Z;
  repo created 2026-12-09; 19 stars at intake). Source: X bookmark of
  @limeflas, https://x.com/limeflas/status/2137346668588654758.
- Entry `sources/entries/252-loyal-6gb.md`, I0, stage card
  `data/stages/loyal-6gb.json`. Loyal 6GB. Model repo `LoyalAI/loyal-6gb`,
  license `apache-2.0`, not gated, sha
  `5a1e0aadca6e25468146e0ef18e1f191102de693` (created 2026-12-16T02:51:33Z,
  lastModified 2026-12-18T14:37:42Z). Weight file `loyal-6gb.gguf`,
  6,163,839,520 bytes, SHA-256
  `fd6c4ab8bad7bd626b70c14fe139818b2501c54ced96130672afc01aed8ec079`.
  Source: @alex_verem watch list,
  https://x.com/alex_verem/status/2137595202059850105.
- Smoke `examples/x-intake-local/smoke_251.py` (16 stub tests) and
  `examples/x-intake-local/smoke_252.py` (17 stub tests). The stub tests use
  no network. Nothing was installed. Quipu was not built and wrote no memory.
  Loyal weights were not downloaded and no inference ran.

## Why these passed triage

- Both are public and ungated. No paid key to read either. Quipu's API SPDX
  id is Apache-2.0 (the README also offers MIT). Loyal's license is
  `apache-2.0`. Neither file is over the 25 GB pull hard stop. The Loyal
  file is about 6.16 GB and was not downloaded.
- Quipu is a daemon-free coding-agent memory tool (one Rust binary, secret
  redaction, permission gating) and a later trial candidate beside cataloged
  agent-memory tools. It is not the active code-graph path. Upstream size
  and latency figures are not a Dolios measurement.
- Loyal is a ternary Qwen3.8-27B GGUF with thinking and tool calls, and a
  later trial candidate beside entry 209 and the small local tool-calling
  model named in `docs/ops/local-tools-split.md`. Vendor benchmark figures
  are not a Dolios measurement, and the model card ties the recommended
  presence penalty to ternary weights expanded to BF16.
- Neither artifact was built or run here. The Quipu upstream installer was
  not run. The Loyal patch was not applied.

## Nimo fit

- AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no
  NVIDIA.
- Quipu: strong fit. CPU-only Rust on Linux x86-64. No GPU and no NVIDIA
  stack. Upstream also supports macOS and Windows. The default store is
  `~/.quipu`, and the agent install edits agent configs, so a trial stays
  under `$DOLIOS_TMP` and does not run the upstream installer. This intake
  did not build the binary.
- Loyal: the 6.16 GB file fits. Upstream documents a CPU build (drop
  `-DGGML_CUDA=ON`, `--gpu-layers 0`). The patch adds GPU kernels only for
  CUDA. HIP and Vulkan on the Radeon 8060S are unverified, so this intake
  does not claim AMD acceleration. A later trial needs a context far below
  262,144 tokens because the KV cache is extra memory. This intake did not
  download the file.

## Eval trial

- Quipu against entry 246 Hindsight. The Hindsight card records
  https://github.com/hindsightai/hindsight (formerly
  https://github.com/vectorize-io/hindsight) and is I0 with no TOOLS.md row.
  Hindsight's embed CLI can start a daemon. Quipu claims no daemon. Other
  cataloged memory tools, not the production path: MemPalace (149, I1),
  cass-memory (108, I0), MegaMemory (213, I0), ai-memory (132, I1), brain.md
  (184, I0), and Memvid (044, I1, a TOOLS.md row). `opencode-mem` is I3 with
  a TOOLS.md row and an ad hoc probe. The recommended stack does not name it
  as the memory role. The active code memory is codebase-memory-mcp (I3)
  plus repowise (I3): a code graph, not session notes. Catalog rows are not
  production use. Potential: medium.
- Loyal against entry 209 Ternary Bonsai 2.5 27B
  (https://huggingface.co/prism-ml/Ternary-Bonsai-2.5-27B-GGUF). That card is
  the catalog's ternary Qwen3.8-27B GGUF. There is no second stage card for a
  ternary Qwen3.8-27B, and no stage card stores
  https://huggingface.co/Qwen/Qwen3.8-27B. Entry 045 in `sources/x-posts.md`
  is an older 1-bit Bonsai note, not this file. The small local tool-calling
  model the repo identifies is `LOCAL_TOOLS_MODEL` in
  `docs/ops/local-tools-split.md`: `qwen2.5-coder:7b-instruct` when the tools
  probe accepts it. That doc is an active split, not a catalog-only card.
  The same doc says `deepseek-coder:6.7b` (`LOCAL_CODER_MODEL`) answers
  completions and rejects tool schemas. Later stage cards name `qwen3.6:35b`
  as the OpenCode lane default. That tag is larger than this file. Ollama is
  the active local backend in TOOLS.md. Loyal does not replace any of those.
  Potential: medium.

## Queue mode

Regenerated queue: 198 data rows, excluded 12. Slug order of the previous rows
is unchanged. `loyal-6gb` and `quipu` were inserted in order, and later `n`
values shifted. No shared row changed except its `n`.

- 251 `quipu`: row n=62, mode `trial`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional keyless trial on nimo under
  `$DOLIOS_TMP` of a local build beside entry 246, with HOME and the store
  pointed at that temp dir. No installer in this intake. No Feature GO.
- 252 `loyal-6gb`: row n=47, mode `trial`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional keyless trial on nimo under
  `$DOLIOS_TMP` of the pinned GGUF on a CPU llama.cpp build beside entry 209
  and `qwen2.5-coder:7b-instruct` on one small tool-calling task. No weight
  download in this intake. No Feature GO.

## Other candidates this run

This batch catalogs the two named entries only. Catalog HOLD 70-75 was not edited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_251 tests.test_x_intake_smoke_252
python3 examples/x-intake-local/smoke_251.py   # exit 2; metadata only; binary not built
python3 examples/x-intake-local/smoke_252.py   # exit 2; metadata only; no weights, no inference
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

`python3 -m pytest` is not installed on this interpreter. The unittest module
is the same file.

## Smoke and test results (2026-12-28)

- `python3 -m unittest tests.test_x_intake_smoke_251 tests.test_x_intake_smoke_252`:
  33 tests (16 + 17), all PASS, skips=0. No network. No build. No memory
  write. No weight download. No inference. No package install.
- The same modules inside `scripts/run_tests.py`, with the 18 modules
  `scripts/test_select.py` selected for this diff (`mode=affected`, queue
  file left out so the selector did not switch to full) plus the seven
  modules the 2026-12-24 intake ran for a `queue.tsv` change: 25 modules,
  failed=0, skips=0, seconds=32.16, jobs=16. The full `tests/test_*.py` suite
  was not run.
- Host smokes, receipts outside the repo tree under this worktree's `tmp/`,
  `HOME` and `DOLIOS_TMP` pointed at empty temp dirs:
  - `smoke_251.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `ae722275418da5cd6cfd739ffc910d47a4b6be1e` (`Apache-2.0`, branch `main`)
    matched; binary not built and no memory written. The fetch recorded
    commit type `commit` and default branch `main`. `built` false.
    `memory_written` false.
  - `smoke_252.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `5a1e0aadca6e25468146e0ef18e1f191102de693` (`apache-2.0`; `LICENSE`,
    `loyal-6gb.gguf`, and `runtime/llama-cpp-explicit-post.patch` listed)
    matched; no weights downloaded and no inference. `downloaded` false.
    `inferred` false.
  - No upstream program was executed.
- `scripts/catalog_check.py` PASS. TOOLS.md stage cards 56, stage-only 154,
  including Quipu and Loyal 6GB. No TOOLS.md row and no `data/tools.json`
  row for either.
- `scripts/check_untrusted_text.py` on the stage cards, the entries, the
  smokes, the README, and the stub tests: untrusted-text lint ok (9 files).
  `scripts/check_legacy_names.py` PASS. `scripts/check_public_paths.py --paths`
  on the changed files, including this note, PASS. The note was linted on its
  own and passed.
- Counts regenerated from the stage cards: 210 tools registered (was 208).
  I0 94 (was 92). Awareness 102 (was 100). Both new slugs are `trial`.
  Neither is excluded. Neither new card has `tier_ceiling`, so the
  missing-field count for that field went from 65 to 67. No ceiling was
  written.
- `catalog_auto_raise.py --slug quipu --dry-run` printed `raise` with rules
  passed for an I2 ceiling (`R-not-excluded`, `HS-live-money`,
  `HS-release-deploy`, `HS-secrets`, `HS-runtime-takeover`,
  `HS-gpu-unapproved`, `HS-pull-over-25gb-unapproved`, `R-classifiable`,
  `R-catalog-fit`) and wrote nothing. `catalog_auto_raise.py --slug
  loyal-6gb --dry-run` printed `refuse` on `HS-gpu-unapproved` (the card
  text names a CUDA GPU path; no gpu row in `approvals.tsv`) and wrote
  nothing. Both cards stayed `integration_stage` I0, with no ceiling and no
  promotion history. Do not apply that raise in a catalog pass.
- Checked on 2026-12-28 with no token: the GitHub API for `limeflash/quipu`
  (pin commit reachable, SPDX `Apache-2.0`, default branch `main`) and the
  Hugging Face model API for `LoyalAI/loyal-6gb` at the pinned revision
  (sha, license `apache-2.0`, and the three siblings). Weights were not
  downloaded.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- Stay at I0 until a later trial. Do not treat a metadata match as that trial.
- Quipu: a later trial builds under `$DOLIOS_TMP` with HOME and the store
  pointed at that temp dir, beside entry 246. Do not run the upstream
  installer. Do not edit live agent configs.
- Loyal: a later trial uses the CPU build under `$DOLIOS_TMP`, beside entry
  209 and `qwen2.5-coder:7b-instruct`, on one small tool-calling task, with
  a context far below 262,144 tokens. Do not claim AMD acceleration. Do not
  download weights in a catalog pass.
- Do not apply `catalog_auto_raise.py` to these cards in a catalog pass.
