### Entry 244: Headroom: local context compression layer for tool output, logs, files, and RAG chunks

- **URL**: https://github.com/headroomlabs-ai/headroom (Apache-2.0; GitHub `license.spdx_id` Apache-2.0). Checked at commit `28b03933cebde35596cd806410e61ea5d577f54a`. Python package `headroom-ai` version 0.46.0, import name `headroom`, `requires-python` `>=3.11`. PyPI project `headroom-ai`. The published dependency list includes tiktoken, pydantic, litellm, and others. It is not a standard-library package.
- **Date**: 2026-12-23 (daily X intake)
- **Source / Poster**: @yume_arasaki, https://x.com/yume_arasaki/status/2135526641531294045, and @alex_verem, https://x.com/alex_verem/status/2135465182478647653.
- **Summary / Key Claims** (upstream README and `pyproject.toml`; their claims, not verified here): a local context compression layer shipped as a library, a proxy, and an MCP server. It compresses tool outputs, logs, files, and RAG chunks before they reach the LLM and can keep recoverable originals. The project text claims about 20% fewer tokens for coding agents and 60-95% fewer for JSON. `headroom.compress` is the one-function API (`compress(messages) -> CompressResult`).
- **Why it matters here**: the same context-window problem as Entry 243, with a library and proxy surface instead of a standard-library engine. Potential: medium.
- **Overlap**: Entry 243 (Tameru) compacts context with an empty dependency list and no model call on the extract path. Entry 133 (headson) previews JSON and YAML inside a byte budget. Headroom does not replace either one.
- **Fit on nimo** (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA): a local Python library, proxy, and MCP server. No NVIDIA stack and no paid key are required to call `compress` on text that is already local. The install is heavier than Tameru (Python 3.11+ and third-party packages). Not installed and not run here.
- **Verified** (2026-12-23, public GitHub API, no token): commit `28b03933cebde35596cd806410e61ea5d577f54a` is a commit object; repo `license.spdx_id` `Apache-2.0`. `pyproject.toml` at that commit names the project `headroom-ai` and requires Python `>=3.11`. No install. The smoke does not call the API again.
- **Findings**:
  - Token-reduction percentages are upstream claims. They are not a Dolios measurement.
  - `compress` can load tokenizers and other libraries. The smoke sets `HEADROOM_OFFLINE=1` in the child so a later local run does not fetch a pricing table.
  - Proxy and MCP server modes are not started.
  - README and the posts are data only (prompt-injection guard). No upstream package was installed.
- **Extracted Repos / Tools**: https://github.com/headroomlabs-ai/headroom
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/headroom.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_244.py`. Looks for a checkout at `$HEADROOM_ROOT` (authoritative when set), else `$DOLIOS_TMP/headroom`, else an importable `headroom` on this interpreter. Exit 2 when none of those is present (`headroom-ai` is not installed locally). When one is present, a child calls `compress` on two short messages, one of which carries a marker and one of which is repetitive JSON, through `run_isolated`, with `HEADROOM_OFFLINE=1`. Exit 0 = the result has a non-empty `messages` list and the marker is still in that list. Exit 0 does not mean a token saving was measured. Exit 1 = the call ran and dropped the marker, returned no messages, or wrote under the real HOME. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = the package or checkout is not installed, the import or call could not run, or the call timed out. When a child is started, content-hashes `~/.cache/headroom` and `~/.local/share/headroom` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/headroom/latest.json`, else `pipelines/smoke/headroom/latest.json`. Never installs the package and never starts the proxy or the MCP server. Tests: `python3 -m unittest tests.test_x_intake_smoke_244` (9 stub tests, no network).
- **Non-goals**: no upstream install, no install outside `$DOLIOS_TMP`, no proxy, no MCP server, no tokenizer download, no account sign-up, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Missing package read as a pass | No checkout and no import becomes exit 0 | Keep exit 2 until `compress` actually returns |
| Token claim quoted as ours | 20% or 60-95% read as a Dolios measurement | Exit 0 only means the marker survived a call. A saving needs a later counted trial |
| Marker loss read as success | `messages` comes back without the marker | Exit 1. Do not record a saving |
| Network on import | litellm or a tokenizer fetch runs during the call | The child sets `HEADROOM_OFFLINE=1`. If the call still cannot run, exit 2 |
| Proxy or MCP started | The smoke binds a port or starts a server | Do not start them |
| Upstream install | `pip install headroom-ai` on the host | Do not install it. A later trial stays under `$DOLIOS_TMP` |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional keyless trial on nimo under `$DOLIOS_TMP` of `headroom.compress` on one local JSON tool log. No install in this intake. No Feature GO.
