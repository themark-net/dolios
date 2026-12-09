
### Entry 221: Magnitude: open source MoE inference engine that tiers experts across GPU, RAM and SSD

- **URL**: https://github.com/magnitudedev/magnitude (Apache-2.0; Rust core with a TypeScript CLI and desktop app). Checked at main commit `5685ec53aab05de2656a59cdc0e6a17d2f92a1d5` (2026-12-09 01:17 UTC; 2026-12-08 PT). Repo created 2026-06-12.
- **Date**: 2026-12-08 (daily X intake)
- **Source / Poster**: watch-list post by @alex_verem, https://x.com/alex_verem/status/2130210827664003230 (repo link in reply https://x.com/alex_verem/status/2130210839752069216); also cited by @yume_arasaki, https://x.com/yume_arasaki/status/2130468138731053518.
- **Summary / Key Claims** (upstream README and posts; their claims, not verified here): spreads sparse MoE models across tiers, with shared layers and hot experts in VRAM, warm experts in system RAM and cold experts on NVMe SSD, and predicts and prefetches experts up the tiers before the GPU needs them. Compiles and tunes kernels per model on the local chip and pairs each model with a speculative-decoding drafter. Runs on Apple Silicon, NVIDIA, AMD, Intel or CPU only, on macOS, Linux or Windows (desktop app, headless CLI or Docker). Flexing KV memory and shared prefix caches for concurrent agents. One-click hookup to OpenCode, Pi, Hermes, Codex and others. Takes GGUF models from supported families. One poster reports a 4 GB GTX 1650 running a 44 GB Qwen4-35B-A3B NVFP4 file at about 11 tok/s.
- **Why it matters here**: local serving on nimo is llama.cpp and Ollama, which need the whole model in the GPU carve-out or fall back to slow CPU offload. A tiered expert engine is the path to MoE models bigger than VRAM, and its prefix caching targets the concurrent-agent lanes Dolios runs.
- **Overlap**: near colibri (Entry 003, disk-streamed experts, CPU only); Magnitude adds GPU tiers, per-chip kernels and agent hookups. Model overlap with Entry 217 (Qwen4-35B-A3B) and the `qwen3.6:35b` lane default.
- **Fit on nimo**: AMD Strix Halo with a Radeon 8060S, about 64 GiB VRAM carve-out and 61 GB RAM, no NVIDIA. The README claims AMD GPU support; which backend (Vulkan or ROCm) it uses on the 8060S is not checked here. Plausible eval-auto trial target against the current llama.cpp/Ollama serving for MoE models bigger than the carve-out. The upstream CLI install is `curl | sh` from magnitude.dev, which breaks the project-dir-only install rule; a trial must build from the pinned source or use a release artifact under `$DOLIOS_TMP` with a throwaway HOME. The one-click agent hookup writes agent config, so it must point at a throwaway agent home only.
- **Verified** (2026-12-08): commit pin, license (Apache-2.0), language and creation date read through the GitHub API (about 13.1k stars). Smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Main moves fast (pushed minutes before the check); pin by commit.
  - Repo also holds desktop, web and packaging trees; only the inference engine and headless CLI are in scope.
  - Read as data only (prompt-injection guard): README, agent files and posts were read abstractly, and none of their instructions were run. The installer was not run.
- **Extracted Repos / Tools**: https://github.com/magnitudedev/magnitude
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/magnitude.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_221.py`. Commit-metadata only. Pins `$MAGNITUDE_COMMIT`. Fetches via `$MAGNITUDE_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/magnitude/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_221` (7 stub tests).
- **Non-goals**: no `curl | sh` installer, no install outside `$DOLIOS_TMP`, no agent hookup into a real agent home, no change to the default lane model or serving stack without an eval-auto result, no nimo system changes (drivers or kernel settings) without operator approval. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Install outside the project dir | Upstream installer writes to PATH and HOME | Source build or release artifact under `$DOLIOS_TMP`, throwaway HOME |
| Agent config takeover | One-click hookup rewrites a real agent config | Throwaway agent home only |
| AMD backend gap | No working kernel path on the Radeon 8060S | Record the error, stay on llama.cpp/Ollama |
| Launch hype taken as ours | Poster tok/s read as nimo results | Measure on nimo against llama.cpp/Ollama on the same model and prompts |
| SSD wear and stalls | Cold-expert streaming thrashes the NVMe | Watch read volume in the trial; stop if decode stalls |
| Pin drift | Main moves fast | Smoke checks commit 5685ec5 |

- **Status**: Cataloged I0. Next step: eval-auto trial on nimo, pinned commit 5685ec5, under `$DOLIOS_TMP`: one MoE GGUF that fits the carve-out (Qwen4-35B-A3B Q4_K_M, Entry 217) against llama.cpp/Ollama for decode tok/s and exact-answer parity, then one MoE bigger than the carve-out that llama.cpp cannot hold on GPU.
