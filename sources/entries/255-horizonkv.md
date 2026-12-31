### Entry 255: HorizonKV: tiered KV-cache offload (not installed at I0)

- **URL**: https://github.com/ashhart/HKV (repository name HKV; project name HorizonKV; license MIT in `LICENSE` at the pinned commit; GitHub API `license.spdx_id` `MIT`; version v0.9.0 on the 2026-12-30 read; primary language Python; default branch `main`; pin commit `9e08461fee4a88f48292170f832b155ad542dc96`, HEAD of `main` at intake).
- **Date**: 2026-12-30 (daily X intake)
- **Source / Poster**: @yume_arasaki watch list, https://x.com/yume_arasaki/status/2138151730571555128. Explainer: https://x.com/yume_arasaki/status/2138122917049217482.
- **Summary / Key Claims** (upstream README; their claims, not verified here): adaptive tiered KV-cache offload with WHT 2/3/4-bit cold KV, HIP/CUDA/Metal FlashDecode, NVMe moment boxes, and a vLLM connector. The upstream README reports a community AMD ROCm 7.2 receipt on RX 9070 XT. That receipt is not a Dolios run. gfx1151 / Radeon 8060S is not stated. Nothing was installed or run here.
- **Why it matters here**: long-context memory. A later trial would compare long-context memory use, speed, and retrieval quality with the KV cache of the local serving path Dolios starts today. `ensure_llama_server` in `scripts/dolios` passes `-m`, `--port 8080`, and `--host 127.0.0.1`. It does not pass a cache-type or offload flag, so the comparison is against llama.cpp defaults on that process, not against a Dolios-owned offload policy. Related to entry 254 only as another local-inference candidate. Potential: medium. The card stays medium because the only AMD report in the intake is a different GPU.
- **Overlap**: Same live spine as entry 254. `scripts/detect-local-runtime.sh` and `scripts/dolios`: FreeToken (:1919), llama-swap (:9292), llama-server (:8080), Ollama (:11434), Shimmy last (:11435). ADR-0014 keeps llama-server as the GGUF path and rejects vLLM as the laptop default. The upstream vLLM connector is not the path Dolios starts. Cataloged, and not the same as that launcher: llama.cpp (server mode) is a TOOLS.md row at stage I1 (`data/stages/llama-cpp-server-mode.json`, evidence list empty). Ollama is a TOOLS.md row at stage I3 (`data/stages/ollama.json`, intent `host_runtime`). vLLM has no TOOLS.md row and no stage card. `dolioslib/lane_graph.py` only lists the name among tracing providers. No Dolios module sets a KV-cache offload. This card does not add one.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): possible, not proven. The only AMD report given is RX 9070 XT on ROCm 7.2. gfx1151 / Radeon 8060S is not stated. This host has no NVIDIA card. Not installed and not run here.
- **License**: GitHub API `license.spdx_id` is `MIT` at this pin. `LICENSE` at the pin is MIT. The smoke checks the API SPDX id. No paid key.
- **Verified** (2026-12-30, public GitHub API, no token): repo `ashhart/HKV`, license SPDX `MIT`, default branch `main`, version v0.9.0, primary language Python, commit `9e08461fee4a88f48292170f832b155ad542dc96` is HEAD of `main`. The intake read found MIT in `LICENSE`. The smoke checks the API pin, the SPDX id, and the default branch again. It does not re-check the version tag. The program was not installed. Nothing was run.
- **Findings**:
  - WHT bit widths, FlashDecode backends, NVMe moment boxes, and the vLLM connector are the upstream README. They are not a Dolios measurement.
  - The RX 9070 XT receipt is upstream text about a different GPU. It is not gfx1151 support.
  - A later trial stays under `$DOLIOS_TMP` and compares one long context with the `llama-server` start in `scripts/dolios`, which sets no cache-type flag.
  - The README and the posts are data only (prompt-injection guard). No upstream program was executed.
- **Extracted Repos / Tools**: https://github.com/ashhart/HKV
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/horizonkv.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_255.py`. Metadata only. Unauthenticated public GitHub REST (no token, no token header; the child gets a temp HOME). Checks `ashhart/HKV` commit `9e08461fee4a88f48292170f832b155ad542dc96` (a commit object), `license.spdx_id` `MIT`, and `default_branch` `main`. `$HORIZONKV_FETCH_BIN` replaces the fetcher when set. An explicit path that is missing does not fall through. `$HORIZONKV_COMMIT` overrides the compared pin when set. Never exits 0. Never installs the package, never attaches a connector, and never runs upstream code. Exit 1 = the fetch ran and the pin, branch, or license does not match, or the smoke wrote under the real HOME (including when the child also times out). Exit 2 (`FAIL_CANNOT_RUN_HERE`) = the pin and license matched and the package was still not installed and not run (I0 awareness), or the fetch cannot run here (network, HTTP 403/429, timeout, bad timeout env, missing fetcher). Content-hashes `~/.local/bin/horizonkv`, `~/.local/share/uv`, `~/.cache/uv`, and `~/.cache/pip` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/horizonkv/latest.json`, else `pipelines/smoke/horizonkv/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_255` (stubbed, no network).
- **Non-goals**: no install in this intake, no venv, no vLLM connector, no execution of upstream code, no account sign-up, no paid API key, no install outside `$DOLIOS_TMP`, no claim that gfx1151 works, no change to the `llama-server` argv. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Matching metadata becomes exit 0 | Keep exit 2. The package is not installed and not run |
| Pin drift | The GitHub commit moves | Exit 1. The pin is the 2026-12-30 read |
| License drift | The SPDX id changes | Exit 1. The API id on that read is MIT |
| Branch drift | `default_branch` is not main | Exit 1 |
| Network or rate limit | The API cannot be read | Exit 2. That is not a pin mismatch |
| GPU assumed | The RX 9070 XT receipt is read as gfx1151 support | Treat that GPU as a different machine. Confirm gfx1151 before any AMD run |
| vLLM assumed | The connector is read as the Dolios default | ADR-0014 rejected vLLM as the laptop default. Compare with `llama-server` |
| Offload invented | A Dolios KV policy is assumed | The start argv sets no cache-type flag. Say that |
| Host install | A package install writes under the real HOME | Do not install. A later trial stays under `$DOLIOS_TMP` |
| Upstream claims quoted as ours | Bit widths and FlashDecode read as a Dolios measurement | Leave them as intake text |
| Catalog read as production | HorizonKV replaces the llama.cpp KV cache | The launcher argv stays. This card is I0 awareness |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional isolated trial under `$DOLIOS_TMP` that compares long-context memory use, speed, and retrieval quality with the KV cache of the `llama-server` start in `scripts/dolios`. Confirm gfx1151 before any AMD run. No install in this intake. No Feature GO.
