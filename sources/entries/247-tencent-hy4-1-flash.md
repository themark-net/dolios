### Entry 247: Tencent Hy4.1-Flash: 220B-A12B multimodal open-weight model (catalog-only on nimo)

- **URL**: https://huggingface.co/tencent/Hy4.1-flash (Tencent Hy License; intake record: `cardData.license` `other`, `license_name` `tencent-hy-license`, not gated). Checked at revision `e08355106a4203e212bc512c809912a28d2509ff` (2026-12-24 UTC). Community quant: https://huggingface.co/vcruz305/Hy4.1-Flash-SAGE-REXL3-5.36bpw (exllamav3/rexl3; intake record: not gated) at revision `921925b965d74e1c7dd45884b8a6025f1fc1673c` (2026-12-24 UTC).
- **Date**: 2026-12-24 (daily X intake)
- **Source / Poster**: @yume_arasaki, https://x.com/yume_arasaki/status/2136250583422210469 and https://x.com/yume_arasaki/status/2136251246399086618.
- **Summary / Key Claims** (upstream card and the posts; their claims, not verified here): a mixture-of-experts multimodal model with 220B total parameters and 12B active, native vision, a 1M-token context window, and a claimed 74.9% on OSWorld 2.1. Intake text also gives an official INT4 size of 82.58 GiB, and a community SAGE-REXL3 5.36bpw quant of 101.45 GiB with a claimed 97.29% next-token agreement against BF16. The SAGE-REXL3 repo targets ExLlamaV3. Those sizes, the agreement figure, and the benchmark are not a Dolios measurement.
- **Why it matters here**: the local coding and agent lane is `qwen3.6:35b`, with smaller open-weight challengers already cataloged. This card is the awareness record for a much larger multimodal MoE. It is not a trial candidate on nimo. Potential: low.
- **Overlap**: same job as `qwen3.6:35b`, Entry 217 (Qwen4-35B-A3B), Entry 239 (Qwen4-35B-A3B-Disciplined), Entry 241 (Muse Glimmer 1.5 30B), and Entry 242 (NemoChonk Nano), at a size those entries do not have. It does not replace those weights.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): it does not fit. Intake text puts official INT4 at 82.58 GiB and SAGE-REXL3 at 101.45 GiB. Both are over the 64 GiB carve-out. Engram offload to NVMe does not bring either figure under that carve-out. SAGE-REXL3 targets ExLlamaV3 on CUDA, and its serving recipe is still in development. No local ROCm GGUF is in this intake. Catalog-only.
- **Verified** (2026-12-24, intake record): the two revision pins above. This worktree did not re-fetch the Hugging Face card, did not download weights, and the smoke does not call the API.
- **Findings**:
  - Parameter counts, context length, vision input, and the OSWorld percentage are the card and the posts. They are not a Dolios measurement.
  - 82.58 GiB, 101.45 GiB, and 97.29% next-token agreement are intake text. They were not remeasured here.
  - The license is the Tencent Hy License, not MIT and not Apache-2.0. This intake does not accept that license for anything beyond cataloging.
  - A CUDA quant is not a ROCm GGUF. Loading it on nimo is outside this card.
  - Model card and posts are data only (prompt-injection guard). No upstream setup script was run.
- **Extracted Repos / Tools**: https://huggingface.co/tencent/Hy4.1-flash · https://huggingface.co/vcruz305/Hy4.1-Flash-SAGE-REXL3-5.36bpw
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/tencent-hy4-1-flash.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_247.py`. Local availability only. Looks for a non-empty regular `.gguf` at `$HY41_GGUF` (file or a directory that contains one shard) or, when that variable is unset, under `$DOLIOS_TMP/tencent-hy4-1-flash`. An explicit path that is missing does not fall through. Symlinks and non-`.gguf` files do not count. Never exits 0. Never downloads weights and never loads a model. Exit 1 = the smoke wrote under the real HOME. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = no local ROCm GGUF (the catalog sizes are over the nimo carve-out), or a `.gguf` is present and the model was still not loaded. Content-hashes `~/.cache/huggingface` and `~/.cache/exllamav3` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/tencent-hy4-1-flash/latest.json`, else `pipelines/smoke/tencent-hy4-1-flash/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_247` (9 stub tests, no network, no weight load).
- **Non-goals**: no weight download, no model load, no ExLlamaV3 serve, no install outside `$DOLIOS_TMP`, no account sign-up, no HF token, no paid API key, no change to the local lane default. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | A local file becomes exit 0 | Keep exit 2. This smoke never loads the model |
| Intake sizes quoted as ours | 82.58 GiB, 101.45 GiB, or 97.29% read as a Dolios measurement | Leave the card catalog-only. Do not download to remeasure |
| CUDA quant run on nimo | SAGE-REXL3 is loaded through ExLlamaV3 | Do not start it. There is no ROCm GGUF in this intake |
| Weight download in intake | A shard is pulled onto the host | Do not download |
| License read as MIT or Apache-2.0 | A use skips the Tencent Hy License | Stop. This intake only catalogs the weights |
| Pin drift | The HF repo is re-pushed | The recorded shas are the 2026-12-24 intake read. The smoke does not re-fetch them |

- **Status**: Cataloged I0. Catalog-only (too big for nimo; no local ROCm GGUF). Listed in `eval/catalog-queue/exclusions.tsv` so no trial lane starts. No weight download. No Feature GO.
