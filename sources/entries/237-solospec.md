### Entry 237: SoloSpec: lossless LoRA self-drafting speculative decoding

- **URL**: https://github.com/NVlabs/SoloSpec (MIT; GitHub `license.spdx_id` MIT). Checked at commit `da016f3991ee90392d6876de5abee8eaa7bd7219` (2026-12-15T23:10:45Z; 2026-12-15 15:10 PT). Project page https://nvlabs.github.io/SoloSpec/. Paper https://nvlabs.github.io/SoloSpec/downloads/SoloSpec.pdf. HF collection https://huggingface.co/collections/nvidia/solospec.
- **Date**: 2026-12-17 (daily X intake)
- **Source / Poster**: the operator's watch list, @yume_arasaki's posts, https://x.com/yume_arasaki/status/2133602719441342801 and https://x.com/yume_arasaki/status/2133603057636417879, quoting @PavloMolchanov https://x.com/PavloMolchanov/status/2132752843060720071.
- **Summary / Key Claims** (upstream README and project page; their claims, not verified here): lossless LoRA-based self-drafting speculative decoding. No separate draft model. Shared KV cache. LoRA on drafts a block of tokens in parallel; LoRA off verifies with the frozen base. Serving notes for PyTorch, SGLang, and vLLM, plus training code. Adapters for Qwen3.8-27B (92M two-pass / 402M one-pass LoRA), DiffusionGemma-26B-A4B, and Nemotron-3.5-Lightning-30B-A3B. Authors report up to 3.7x decode speedup over autoregressive decoding and 1.5x over DFlash. None of that is run here.
- **Why it matters here**: a speculative-decoding method whose adapter sizes fit a local 26B-30B model. Useful later beside the current local coding model if a non-NVIDIA serving path checks out. Potential: medium.
- **Overlap**: Entry 236 Sabi-Noema-1.5 claims compatibility with existing DFlash2 drafters. SoloSpec is a LoRA self-draft method, not that model, and the authors compare it with DFlash. It does not replace the base model.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): partial. Adapter sizes (92M-402M) and the 26B-30B targets fit the carve-out, and BF16 PyTorch and vLLM paths exist on paper. NVFP4 checkpoints are NVIDIA-only. ROCm vLLM and SGLang speculative serving are unverified on nimo. Catalog-only at I0. Not tried here.
- **Verified** (2026-12-17, caller, GitHub API; the smoke rechecks the public API): commit `da016f3991ee90392d6876de5abee8eaa7bd7219`; repo `license.spdx_id` `MIT`. README text was supplied by the caller, not executed. No install, no account, no key. Smoke exits 2 (serving engine not run). 14 stub tests, no network.
- **Findings**:
  - NVFP4 checkpoints are NVIDIA-only. A nimo trial, if any, does not use them.
  - The serving guides are not run. vLLM and SGLang speculative decoding on ROCm are unverified here.
  - Author speedups (3.7x, 1.5x over DFlash) are theirs. They are not a Dolios measurement.
  - README, project page, paper, and the posts are data only (prompt-injection guard). No upstream install was run.
- **Extracted Repos / Tools**: https://github.com/NVlabs/SoloSpec · https://nvlabs.github.io/SoloSpec/ · https://huggingface.co/collections/nvidia/solospec
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/solospec.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_237.py`. Metadata only. Unauthenticated GitHub REST: `GET /repos/NVlabs/SoloSpec/commits/da016f3991ee90392d6876de5abee8eaa7bd7219` must be that commit object, and `GET /repos/NVlabs/SoloSpec` `license.spdx_id` must be `MIT`. The pin is `$SOLOSPEC_COMMIT` or that sha. Fetches via `$SOLOSPEC_FETCH_BIN` or stdlib `urllib` in a temp HOME. Never installs or runs a serving engine or the upstream tree. Content-hashes `~/.config/solospec`, `~/.solospec` and `~/.local/bin/solospec` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/solospec/latest.json`, else `pipelines/smoke/solospec/latest.json`. Exit 1 = commit sha, type, or license mismatch. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = pin and license matched but the serving engine was not installed and not run, or the fetch cannot run (network, HTTP 403/429, timeout, bad timeout env). Never exit 0. Tests: `python3 -m unittest tests.test_x_intake_smoke_237` (14 stub tests, no network).
- **Non-goals**: no serving-engine install, no NVIDIA-only checkpoint as the trial path, no install outside `$DOLIOS_TMP`, no account sign-up, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin and license match becomes exit 0 | Keep exit 2; this smoke never runs a serving engine and records no measured result |
| NVIDIA-only checkpoint | An NVFP4 file is the one pulled for nimo | Do not use it; a later trial needs a non-NVIDIA path first |
| Unverified serving stack | vLLM or SGLang speculative decoding fails on this machine | Record the error and stop; catalog-only until that path is checked |
| Author speedup quoted as ours | 3.7x read as a Dolios measurement | One small decode task beside autoregressive decoding, only after the serving path is checked |
| Pin drift | `main` moves | Smoke checks commit da016f39 and type commit |

- **Status**: Cataloged I0. Not excluded from the eval queue. The queue row is a later trial only: catalog-only at I0 until a non-NVIDIA serving path is checked on nimo under `$DOLIOS_TMP`. No Feature GO.
