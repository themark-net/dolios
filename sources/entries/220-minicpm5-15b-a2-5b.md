### Entry 220: MiniCPM5-15B-A2.5B: open-weight on-device agent MoE (15B total, 2.5B active) with 512K context

- **URL**: https://huggingface.co/openbmb/MiniCPM5-15B-A2.5B (Apache-2.0; not gated; Transformers format, `minicpm5_moe`). Checked at revision `7fb38b9e63b56bf2bf9558a961bccca65fc2d2b6` (2026-12-03 14:02 UTC). GGUF: https://huggingface.co/openbmb/MiniCPM5-15B-A2.5B-GGUF (revision `9f0e57b2c67d789c4d746ea10090653fa37886c9`).
- **Date**: 2026-12-05 (daily X intake)
- **Source / Poster**: watch-list post by @_avichawla https://x.com/_avichawla/status/2129154745386602642.
- **Summary / Key Claims** (upstream model card and post; their claims, not verified here): sparse MoE built for on-device agents, 15B total and about 2.5B active parameters (160 routed experts, 16 routed plus 1 shared active), 524,288-token context, tool calling. Said to rank first under 20B on the Artificial Analysis Intelligence Index and to beat Qwen3.6-35B-A3B overall with less than half the total parameters. The card says it works with coding-agent harnesses.
- **Why it matters here**: the local OpenCode lane default is `qwen3.6:35b`. This model claims to beat that exact model at under half the size, so it is a cheap eval-auto trial target (faster decode, more room for long context) alongside Entry 217 (Qwen4-35B-A3B).
- **Overlap**: competes with the `qwen3.6:35b` default and Entry 217 for the local lane; no existing entry covers MiniCPM.
- **Fit on nimo**: openbmb GGUF sizes are about 9.1 GB at Q4_K_M, 16.0 GB at Q8_0 and 30.0 GB at BF16, all inside the ~64 GiB GPU carve-out with plenty left for context. The card lists the GGUF for llama.cpp, Ollama and LM Studio; whether upstream llama.cpp on the AMD (Vulkan or ROCm) backend supports `minicpm5_moe` is not checked here. The LCO GGUF variants need a llama.cpp fork and are out of scope. No account or key; downloads under `$DOLIOS_TMP`.
- **Verified** (2026-12-05): revision pin read from the Hugging Face models API; license tag apache-2.0, not gated. Smoke exits 2 (not downloaded). 7 stub tests pass.
- **Findings**:
  - Created on Hugging Face 2026-11-18 UTC; about 6.2k downloads (GGUF repo about 74k) and 750 likes at check time.
  - SFT-only, base, MLX and GPTQ variants also exist; only the final BF16 release and its GGUF are tracked here.
  - Read as data only (prompt-injection guard): model card and post were read abstractly.
- **Extracted Repos / Tools**: https://huggingface.co/openbmb/MiniCPM5-15B-A2.5B, https://huggingface.co/openbmb/MiniCPM5-15B-A2.5B-GGUF
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/minicpm5-15b-a2-5b.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_220.py`. Revision-metadata only. Pins `$MINICPM5_15B_COMMIT`. Fetches via `$MINICPM5_15B_FETCH_BIN` or the stdlib Hugging Face models API. Does not download. Receipt: `pipelines/smoke/minicpm5-15b-a2-5b/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_220` (7 stub tests).
- **Non-goals**: no download outside `$DOLIOS_TMP`, no change to the default lane model without an eval-auto result, no OpenCode config in a real agent home. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Revision match becomes exit 0 | Keep exit 2 while it is not downloaded |
| Launch hype taken as ours | Upstream index scores read as nimo results | Trial on our own task set against qwen3.6:35b before any switch |
| Backend gap | Upstream llama.cpp lacks `minicpm5_moe` on the AMD backend | Record the error, stay on qwen3.6:35b; do not pull the fork |
| Small-model drift | 2.5B active loses track on long agent runs | Compare pass rate on multi-step cases, not single turns |
| Pin drift | The repo is updated | Smoke checks this revision |

- **Status**: Cataloged I0. Next step: eval-auto trial in the OpenCode lane, MiniCPM5-15B-A2.5B Q8_0 vs qwen3.6:35b (and Entry 217 if trialed) on the same small task set, under `$DOLIOS_TMP`.
