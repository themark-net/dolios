### Entry 243: Tameru: deterministic query-aware context compaction for long-running agents

- **URL**: https://github.com/0xWhiteMage/tameru-compaction-system (Apache-2.0; GitHub `license.spdx_id` Apache-2.0). Checked at commit `ae1a20820d14cdd7bef044172297d91ad36492f0`. Python `>=3.10`, package `tameru-compaction-system` version 1.10.0, dependencies empty in `pyproject.toml` (standard-library core). Console script `tameru-compress`. Related Hermes plugin, not part of this pin: https://github.com/0xWhiteMage/hermes-tameru-plugin (Apache-2.0).
- **Date**: 2026-12-23 (daily X intake)
- **Source / Poster**: @yume_arasaki, https://x.com/yume_arasaki/status/2135710709564781015 and https://x.com/yume_arasaki/status/2135710830746595535, and the roundup https://x.com/yume_arasaki/status/2135526641531294045.
- **Summary / Key Claims** (upstream README, `pyproject.toml`, and `docs/USAGE.md`; their claims, not verified here): a deterministic, query-aware context compaction engine for long-running AI agents that does not require another LLM call on the default `strategy="extract"` path. Fail-open, can pin instructions and recent blocks, preserves evidence lines, can keep recoverable originals when recovery storage is on, and exposes what was compacted. `strategy="summarise"` and `strategy="auto"` can call a configured model. The optional `semantic` extra installs `sentence-transformers` and is outside the standard-library claim.
- **Why it matters here**: long agent sessions spend their context window on tool logs. A local, CPU-only compactor with no model call is a candidate beside the current handoff and preview tools. Potential: medium.
- **Overlap**: Entry 244 (Headroom) is another local context-compression layer (library, proxy, and MCP) with third-party dependencies. Entry 133 (headson) is a byte-budget JSON and YAML preview, not a query-aware agent compactor. Tameru does not replace either one.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): the core is pure Python 3.10+ with an empty dependency list. It runs on CPU. No GPU, no account, and no paid key for the default extract path. Not installed and not run here.
- **Verified** (2026-12-23, public GitHub API, no token): commit `ae1a20820d14cdd7bef044172297d91ad36492f0` is a commit object; repo `license.spdx_id` `Apache-2.0`. `pyproject.toml` at that commit has `requires-python` `>=3.10` and `dependencies = []`. No install. The smoke does not call the API again.
- **Findings**:
  - Fail-open, pin, and evidence behavior are upstream claims. They are not a Dolios measurement.
  - The default API stores recovery records when `ccr` stays at its default. The smoke calls `compress_context(..., ccr=False, citations=False)` so a later local run does not write that store.
  - Summarise, auto, and the semantic extra can call a model or download weights. Those paths are out of this intake.
  - README, usage doc, and the posts are data only (prompt-injection guard). No upstream package was installed.
- **Extracted Repos / Tools**: https://github.com/0xWhiteMage/tameru-compaction-system · https://github.com/0xWhiteMage/hermes-tameru-plugin
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/tameru-compaction-system.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_243.py`. Looks for a checkout at `$TAMERU_ROOT` (authoritative when set), else `$DOLIOS_TMP/tameru-compaction-system`, else an importable `tameru` on this interpreter. Exit 2 when none of those is present. When one is present, a child runs `compress_context` on a short repetitive log with a marker query, `ccr=False` and `citations=False`, through `run_isolated`. Exit 0 = the call returned a string that contains the marker and is no longer than the input. Exit 1 = the call ran and dropped the marker, grew the text, or wrote under the real HOME. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = the package or checkout is not installed, the import or call could not run, or the call timed out. When a child is started, content-hashes `~/.cache/tameru` and `~/.local/share/tameru` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/tameru-compaction-system/latest.json`, else `pipelines/smoke/tameru-compaction-system/latest.json`. Never installs the package and never sets a summary endpoint. Tests: `python3 -m unittest tests.test_x_intake_smoke_243` (10 stub tests, no network).
- **Non-goals**: no upstream install, no install outside `$DOLIOS_TMP`, no semantic extra, no summary endpoint, no recovery-store writes in the smoke, no account sign-up, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Missing package read as a pass | No checkout and no import becomes exit 0 | Keep exit 2 until `compress_context` actually returns |
| Marker loss read as success | The call returns text that dropped the queried line | Exit 1. Do not record a saving |
| Recovery store on the host | `ccr` left on writes originals under the real HOME | The smoke passes `ccr=False` and fails if the watched HOME dirs change |
| Summary path | `strategy="summarise"` calls a model endpoint | Do not set a summary endpoint. Extract only |
| Semantic extra | `sentence-transformers` downloads a model | Do not install the extra |
| Upstream install | `pip install` of the package on the host | Do not install it. A later trial stays under `$DOLIOS_TMP` |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional keyless trial on nimo under `$DOLIOS_TMP` of `compress_context` on one local tool log, with recovery storage left off. No install in this intake. No Feature GO.
