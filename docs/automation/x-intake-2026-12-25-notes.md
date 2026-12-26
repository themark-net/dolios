# X intake 2026-12-25: entry 248

Public catalog notes for this intake. Operator records stay in the private ops repo.
Window: 2026-12-25T01:39:55Z through 2026-12-26T01:36:00Z. Four new bookmarks and 39 new watchlist posts. One keeper, I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/248-dory2-0-4b.md`, I0, stage card `data/stages/dory2-0-4b.json`.
  NVIDIA-Nemotron-Labs-Dory2.0-4B. GGUF repo
  `nvidia/NVIDIA-Nemotron-Labs-Dory2.0-4B-GGUF`, not gated, revision
  `a08b6fd522cfca5b2a5d63cb075073da944125c9` (lastModified 2026-12-22T17:52:49Z).
  Hugging Face stores `cardData.license` `other`, `license_name` `openmdw-1.1`,
  `license_link` https://openmdw.ai/license/1-1/. File
  `NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf`, 8,243,634,912 bytes (7.68 GiB),
  LFS sha256 `9cbc59e3100d768affe4372fb0cc5cbc2ed28c3e19529171aadd254f344ccd17`.
  Base BF16 repo `nvidia/NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16`, not gated,
  revision `d6a003a0790b0bf3b9b03a3b3f9e452b4b50d5be` (lastModified
  2026-12-22T17:51:58Z). Blog https://research.nvidia.com/labs/nemotron/dory2.0/ .
  Paper https://arxiv.org/abs/2610.12582 . Source: @alex_verem
  https://x.com/alex_verem/status/2136507532940361983 and
  https://x.com/alex_verem/status/2136507545422582259.
- Smoke `examples/x-intake-local/smoke_248.py` (18 stub tests). No network.
  Nothing was installed. No weights were loaded.

## Why this passed triage

- Public weights, not gated, no paid key to read the card. The BF16 GGUF is
  7.68 GiB, under the nimo 64 GiB VRAM carve-out and under the 25 GB pull
  hard stop. License is OpenMDW-1.1, not MIT and not Apache-2.0.
- It is a 4B looped hybrid (Gated DeltaProduct plus attention, Elastic Latent
  Recurrence) and a later trial candidate beside `qwen3.6:35b` and the smaller
  local decision and coding models. Upstream benchmark figures are not a Dolios
  measurement.
- llama.cpp support is not in the stock binary. ggml-org/llama.cpp#32766 was
  still an open draft on 2026-12-25. The fork is `shan18/llama.cpp` branch
  `nemotron-academia`. The intake pin `c7a2009584dce855eb7dece379010e89f1ceb521`
  is on that branch. The PR head that day was
  `957aeb2e512bf105175ef5992d61d4e1842c9755`, 568 commits ahead of the pin.
  vllm-project/vllm#69214 was open and not merged. vLLM is not the nimo path.
  Not built here.

## Nimo fit

- AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no
  NVIDIA. The 7.68 GiB file fits that carve-out and fits in RAM.
- A trial needs a llama.cpp build that contains the `dory2` architecture, then
  one already-local GGUF under `$DOLIOS_TMP` beside `qwen3.6:35b` on one small
  task. ROCm or Vulkan is the host path once that build exists. A CPU build
  also fits. This intake did not build the fork and did not download the GGUF.
- Claimed loop counts (K=1..4, default K=2), 256K context, SWE-bench Verified
  47.1 to 65.5, IFBench 67.0 to 76.0, AA-LCR 57.0 to 73.0, AIME25 74.8 to 94.6,
  Terminal-Bench 2.1 14.5 to 30.8 at K=3, and about 34-44% fewer output tokens
  at K=2..4 versus K=1 are upstream text. They were not remeasured.

## Queue mode

Regenerated queue: 194 data rows, excluded 12. Slug order of the previous rows
is unchanged. `dory2-0-4b` was inserted in order, and later `n` values shifted.
No shared row changed except its `n`.

- 248 `dory2-0-4b`: row n=26, mode `trial`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional keyless trial on nimo under
  `$DOLIOS_TMP` of one already-local GGUF beside `qwen3.6:35b` on one small
  task, after llama.cpp in that tree recognizes the `dory2` architecture. No
  file download in this intake. No Feature GO.

## Other candidates this run

This batch catalogs the one named entry only. Catalog HOLD 70-75 was not edited.

- Log only, trading-tagged, not a catalog entry: @ch3nweiii on ChatGPT Astra 6.3.
- Skipped: `vixhal-baraiya/microgpt-blood` (toy demo).
- Skipped: `NousResearch/slop-sans-extension` (novelty font, already covered by
  entries 105 and 114).
- Skipped: `Comfy-Org/MiniMax-H3` (video generation, off scope).
- Skipped: NebulaAI (closed cloud).
- Skipped: gap.how/suby and NeoVikingsCloud (off scope).

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_248
python3 examples/x-intake-local/smoke_248.py   # exit 2 until a local GGUF and a Dory2.0 llama-server exist; never loads weights
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

`python3 -m pytest` is not installed on this interpreter. The unittest module
is the same file.

## Smoke and test results (2026-12-25)

- `python3 -m unittest tests.test_x_intake_smoke_248`: 18 tests, all PASS,
  skips=0. No network. No weight load. No package install.
- The same module inside `scripts/run_tests.py`, with the 17 modules
  `scripts/test_select.py` selected for this diff (`mode=affected`) plus the
  seven modules the 2026-12-24 intake ran for a `queue.tsv` change: 24 modules,
  failed=0, skips=0, seconds=35.19, jobs=16. The full `tests/test_*.py` suite
  was not run.
- Host smoke, GGUF absent, receipt outside the repo, `HOME` and `DOLIOS_TMP`
  pointed at an empty temp dir: `smoke_248.py` exit 2,
  `FAIL_CANNOT_RUN_HERE`. Reason: Dory2.0-4B GGUF is not on this machine;
  llama-server found at `/usr/bin/llama-server` and not started. The smoke did
  not execute that binary. A separate read of the file (3,965,072 bytes) found
  no `dory2` architecture string.
- `scripts/catalog_check.py` PASS. Stage cards 56, stage-only 150, including
  Dory2.0-4B. No TOOLS.md row and no `data/tools.json` row.
- `scripts/check_untrusted_text.py` on the stage card, the entry, the smoke,
  the README section, and the stub tests: untrusted-text lint ok (5 files).
  `scripts/check_legacy_names.py` PASS. `scripts/check_public_paths.py --paths`
  on the changed files, including this note, PASS. The note was linted on its
  own and passed.
- Counts regenerated from the stage cards: 206 tools registered (was 205). I0
  108 (was 107). Awareness 98 (was 97). `dory2-0-4b` is `trial`. It is not
  excluded. The new card has no `tier_ceiling`, so the missing-field count for
  that field went from 66 to 67. No ceiling was raised. `catalog_auto_raise.py
  --slug dory2-0-4b --dry-run` printed skip, no verdict, and wrote nothing.
- Checked on 2026-12-25 with no token: the Hugging Face model API for both
  repos (sha, gated false, license fields, GGUF size and LFS oid) and the
  GitHub API for llama.cpp PR 32766 and vLLM PR 69214. arXiv `2610.12582`
  title matches the paper name in the entry. The GGUF file was not downloaded.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- Stay at I0 until a llama.cpp build that contains the `dory2` architecture
  exists for this host. Do not treat `/usr/bin/llama-server` as that build.
- A later trial uses one GGUF that is already under `$DOLIOS_TMP`, on one small
  task beside `qwen3.6:35b`. Record the llama.cpp commit that was actually
  built. The intake pin is not the PR tip.
- Do not download the 7.68 GiB file in a catalog pass. Do not start vLLM.
