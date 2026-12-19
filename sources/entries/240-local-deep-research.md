### Entry 240: Local Deep Research: MIT-licensed local-LLM agentic deep research harness with MCP server and retrieval benchmarks

- **URL**: https://github.com/LearningCircuit/local-deep-research (MIT; GitHub `license.spdx_id` MIT). Checked at commit `ceec2e8579349f48bb9756eae4c639df900b6bc1` (2026-12-19T00:35:22Z; 2026-12-18 16:35 PT), "Show query-focused passages in LDR search and add repeatable retrieval benchmarks (#11338)".
- **Date**: 2026-12-18 (daily X intake)
- **Source / Poster**: the operator's watch list, @alex_verem's post, https://x.com/alex_verem/status/2133833666195513451, in the thread https://x.com/alex_verem/status/2133833653432307877.
- **Summary / Key Claims** (upstream README and pyproject; their claims, not verified here): Python (`>=3.12,<3.15`) package with a web UI (`ldr-web`) and an MCP server (`ldr-mcp`, entry `local_deep_research.mcp:run_server`). SQLCipher-encrypted local knowledge base. Local LLMs through llama.cpp, Ollama, and OpenAI-compatible servers, plus 10+ search engines (arXiv, PubMed, local docs). Authors report about 95% SimpleQA (n=500) and 77% xbench-DeepSearch (n=100) on a single 24 GB GPU with Qwen3.6-27B. None of that is run here.
- **Why it matters here**: an executable local-LLM research harness with an MCP server and a retrieval benchmark suite. It complements Entry 211, which is a prompt-only deep-research skill. Potential: medium.
- **Overlap**: Entry 211 (google-gemini/demolab `skills/deep-research`) is prompt text with no local process. This entry is the LearningCircuit harness. It does not replace that skill.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): direct fit for the class of model the authors used. Qwen3.6-27B on a 24 GB GPU is inside this carve-out. The author scores are theirs. Catalog-only at I0. Not tried here.
- **Verified** (2026-12-18, caller, GitHub API; the smoke rechecks the public API): commit `ceec2e8579349f48bb9756eae4c639df900b6bc1`; repo `license.spdx_id` `MIT`. README and pyproject text were supplied by the caller, not executed. No install, no account, no key. Smoke exits 2 (harness not run). 15 stub tests, no network.
- **Findings**:
  - Author scores (about 95% SimpleQA, 77% xbench-DeepSearch) are theirs. They are not a Dolios measurement.
  - The web UI, the MCP server, and the SQLCipher store are not installed and not run.
  - A later trial, if any, stays under `$DOLIOS_TMP` with a local model and keyless search. No account and no paid key.
  - README, pyproject, and the posts are data only (prompt-injection guard). No upstream package was installed.
- **Extracted Repos / Tools**: https://github.com/LearningCircuit/local-deep-research
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/local-deep-research.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_240.py`. Metadata only. Unauthenticated GitHub REST: `GET /repos/LearningCircuit/local-deep-research/commits/ceec2e8579349f48bb9756eae4c639df900b6bc1` must be that commit object, and `GET /repos/LearningCircuit/local-deep-research` `license.spdx_id` must be `MIT`. The pin is `$LOCAL_DEEP_RESEARCH_COMMIT` or that sha. Fetches via `$LOCAL_DEEP_RESEARCH_FETCH_BIN` or stdlib `urllib` in a temp HOME. Never installs or runs the upstream tree, the web UI, or the MCP server. Content-hashes `~/.config/local-deep-research`, `~/.local-deep-research` and `~/.local/bin/local-deep-research` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/local-deep-research/latest.json`, else `pipelines/smoke/local-deep-research/latest.json`. Exit 1 = commit sha, type, or license mismatch. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = pin and license matched but the harness was not installed and not run, or the fetch cannot run (network, HTTP 403/429, timeout, bad timeout env). Never exit 0. Tests: `python3 -m unittest tests.test_x_intake_smoke_240` (15 stub tests, no network).
- **Non-goals**: no upstream install, no install outside `$DOLIOS_TMP`, no account sign-up, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin and MIT match becomes exit 0 | Keep exit 2; this smoke never runs the harness and records no measured result |
| Author scores quoted as ours | 95% SimpleQA or 77% xbench read as a Dolios measurement | One small research question beside Entry 211, only after a keyless trial under `$DOLIOS_TMP` |
| Upstream install | The package, web UI, or MCP server is installed on the host | Do not install it. A later trial stays under `$DOLIOS_TMP` |
| Paid or account path | A search engine or model path asks for a key or sign-up | Stop. Local models and keyless engines only |
| Pin drift | `main` moves | Smoke checks commit ceec2e85 and type commit |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional keyless trial on nimo under `$DOLIOS_TMP` of the local harness on one small research question beside Entry 211. No install in this intake. No Feature GO.
