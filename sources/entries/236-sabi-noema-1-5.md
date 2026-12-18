### Entry 236: Sabi-Noema-1.5: 27B open-weight agentic coding model with LoopRes

- **URL**: https://huggingface.co/sabicap/sabi-noema-1.5-GGUF (Apache-2.0; Hugging Face `cardData.license` `apache-2.0`). GGUF repo commit `87a26989f9ece8fe9fbecc7ebd5d74d12e40f6d0` (lastModified 2026-12-16T19:29:16.000Z; 2026-12-16 11:29 PT). Files at that revision include `sabi-noema-1.5-Q4_K_M.gguf`, `sabi-noema-1.5-Q8_0.gguf`, `sabi-noema-1.5-BF16.gguf`, `mmproj-sabi-noema-1.5-F16.gguf`, `llama_cpp_loopres.patch`, `setup_llamacpp.sh`, and `SHA256SUMS`. BF16 repo: https://huggingface.co/sabicap/sabi-noema-1.5 commit `5124b31c9d04218c82623a0bd963a4db5e16ef99` (lastModified 2026-12-16T19:29:14.000Z; 2026-12-16 11:29 PT), Apache-2.0. Release blog: https://www.sabi.com/blog/sabi-noema-1-5 (text supplied by the caller, not executed).
- **Date**: 2026-12-17 (daily X intake)
- **Source / Poster**: the operator's watch list, @alex_verem's post, https://x.com/alex_verem/status/2133504436139856008, quoting @sabi https://x.com/sabi/status/2133358778930385115.
- **Summary / Key Claims** (upstream model card and blog; their claims, not verified here): 27B open-weight agentic coding model built on Qwen3.8-27B using LoopRes (arxiv:2611.31094). It loops the middle 32 layers twice, so each token gets 96 layers of compute at a 27B footprint. Authors report 34% to 57% fewer reasoning tokens than competing open models, and compatibility with existing DFlash2 drafters without retraining. The GGUF repo ships `llama_cpp_loopres.patch` so llama.cpp keeps 23 LoopRes router tensors in FP32. `setup_llamacpp.sh` is not run.
- **Why it matters here**: a local agentic coding model the authors timed on the same class of machine as nimo. High-priority trial candidate against the current local coding model. Potential: high.
- **Overlap**: Entries 206 and 212 are Qwen3.8-27B adapters (different artifacts). Entry 209 Ternary Bonsai 2.5 27B is another 27B local coding candidate. Sabi-Noema-1.5 is a LoopRes base model, not those adapters.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): direct fit. Authors specifically benchmarked AMD Strix Halo at 12-13 tok/s base and 36-40 tok/s with DFlash2 drafters. Those speeds are the authors' claims. A trial needs `llama_cpp_loopres.patch` applied to llama.cpp (23 LoopRes router tensors kept in FP32). Not tried here.
- **Verified** (2026-12-17, caller, Hugging Face API; the smoke rechecks the public API): GGUF repo sha `87a26989f9ece8fe9fbecc7ebd5d74d12e40f6d0`; `cardData.license` `apache-2.0`; sibling `llama_cpp_loopres.patch` present. BF16 repo sha `5124b31c9d04218c82623a0bd963a4db5e16ef99`. No weight download, no patch applied, no model run. Smoke exits 2 (model not run). 14 stub tests, no network.
- **Findings**:
  - The useful local path is a patched llama.cpp, not stock. The patch and `setup_llamacpp.sh` are not run at I0.
  - Author tok/s figures, including the Strix Halo numbers, are theirs. They are not a Dolios measurement.
  - Two repos: the smoke pins the GGUF repo. The BF16 repo is recorded and not downloaded.
  - Model card, blog, and the posts are data only (prompt-injection guard). No upstream setup script was run.
- **Extracted Repos / Tools**: https://huggingface.co/sabicap/sabi-noema-1.5-GGUF · https://huggingface.co/sabicap/sabi-noema-1.5 · https://www.sabi.com/blog/sabi-noema-1-5
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/sabi-noema-1-5.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_236.py`. Metadata only. Unauthenticated Hugging Face REST: `GET /api/models/sabicap/sabi-noema-1.5-GGUF` must report sha `$SABI_NOEMA_COMMIT` or the pinned sha, `cardData.license` `apache-2.0`, and sibling `llama_cpp_loopres.patch`. Fetches via `$SABI_NOEMA_FETCH_BIN` or stdlib `urllib` in a temp HOME. Never downloads files, never applies the patch, and never runs the model. Content-hashes the Hugging Face hub dirs for both sabicap repos, `~/.cache/huggingface/token`, and `~/.huggingface` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/sabi-noema-1-5/latest.json`, else `pipelines/smoke/sabi-noema-1-5/latest.json`. Exit 1 = sha, license, or patch mismatch. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = pin, license, and patch matched but weights were not downloaded and the model was not run, or the fetch cannot run (network, HTTP 403/429, timeout, bad timeout env). Never exit 0. Tests: `python3 -m unittest tests.test_x_intake_smoke_236` (14 stub tests, no network).
- **Non-goals**: no weight download, no LoopRes patch applied in this intake, no install outside `$DOLIOS_TMP`, no account sign-up, no HF token, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin, license, and patch match becomes exit 0 | Keep exit 2; this smoke never runs the model and records no measured result |
| Stock llama.cpp | The GGUF build refuses the LoopRes tensors | A trial applies `llama_cpp_loopres.patch` inside `$DOLIOS_TMP` and keeps the 23 router tensors in FP32 |
| Author speeds quoted as ours | 12-13 tok/s or 36-40 tok/s read as a Dolios measurement | One small task beside the current local coding model; author timings stay unverified |
| Both repos pulled | The BF16 repo and the GGUF repo are both downloaded | The smoke pins the GGUF repo only; a trial picks one quant after checksums in `SHA256SUMS` |
| Pin drift | The HF repo is re-pushed | Smoke checks sha 87a26989 and the patch filename |
| Setup script | `setup_llamacpp.sh` runs on the host | Do not run it |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional keyless trial on nimo under `$DOLIOS_TMP` against the current local coding model on one small task, after llama.cpp in that tree has the LoopRes patch. No file download in this intake. No Feature GO.
