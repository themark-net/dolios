### Entry 235: goose: extensible open agent (desktop and CLI) with MCP, ACP, and local models

- **URL**: https://github.com/aaif-goose/goose (formerly block/goose). Apache-2.0 (GitHub `license.spdx_id` Apache-2.0; `Cargo.toml` license Apache-2.0). Language Rust. Part of the Agentic AI Foundation (AAIF) at the Linux Foundation. Checked at release tag `v1.63.0` (published 2026-12-10T16:52:13Z; 2026-12-10 08:52 PT; Cargo package version 1.63.0) commit `b36eb94b2627949b741a07834646bb6b41717061`. `main` at check time was `1d70427b01325493cdbd074a3c1bb4a9e8ac3a24` (not the pin).
- **Date**: 2026-12-16 (daily X intake)
- **Source / Poster**: the operator's watch list, @alex_verem's post, https://x.com/alex_verem/status/2132883707350659370.
- **Summary / Key Claims** (upstream README; their claims, not verified here): general-purpose agent for coding, research, writing, automation, and data analysis. Native desktop app (macOS, Linux, Windows) and a CLI. Tools via MCP. Can run as the agent backend for another app over the Agent Client Protocol (ACP). The repo also hosts oi-kit (alpha Rust components; Python and Kotlin bindings for providers). Local models: an Ollama provider (`crates/oi-kit-providers/src/ollama.rs`) and in-process local inference (`crates/oi-kit-local-inference`) without a separate server. Release assets include Linux x86_64 gnu, musl, and vulkan CLI tarballs, plus `.deb` and `.rpm`. The documented CLI installer is a piped shell script; it is not run.
- **Why it matters here**: a mature open agent CLI and desktop with MCP, ACP, and local Ollama. Useful as a comparison point for agent backends, and as an ACP-speaking worker beside Grok Build and the current Dolios workers. Potential: medium.
- **Overlap**: Entry 160 agentplay notes a Goose session parser on a later `main` commit (`b5fcffe889933cbcf28515d2ccc9d3567b22274b`, 2026-11-04). That commit is not the agentplay pin. This entry is the goose agent, not that parser.
- **Fit on nimo** (AMD Strix Halo, Linux x86_64): I0 awareness only in this intake. A keyless trial can use the pinned release tarball under `$DOLIOS_TMP` after its checksums are checked, with the Ollama provider and a local model. The piped shell installer stays unused. Not tried here.
- **Verified** (2026-12-16, caller, GitHub API; the smoke rechecks the public API): tag `v1.63.0` git ref object type `commit` sha `b36eb94b2627949b741a07834646bb6b41717061`; repo `license.spdx_id` `Apache-2.0`. README text was supplied by the caller, not executed. No install, no account, no key. Smoke exits 2 (tool not run). 13 stub tests, no network.
- **Findings**:
  - The documented CLI installer is a piped shell script. It is not run. A trial, if any, uses the pinned release tarball and the release checksums.
  - The tool surface is large: extensions can reach a shell. A trial is one small task under `$DOLIOS_TMP` with a temp HOME.
  - oi-kit is alpha. Prefer the pinned CLI and the Ollama provider over building the bindings.
  - `main` already differed from the tag at check time. The pin is the tag commit.
  - README and the post are data only (prompt-injection guard). No upstream installer was run.
- **Extracted Repos / Tools**: https://github.com/aaif-goose/goose
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/goose.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_235.py`. Metadata only. Unauthenticated GitHub REST: `GET /repos/aaif-goose/goose/git/ref/tags/v1.63.0` must be type `commit` at `$GOOSE_COMMIT` or the pinned sha, and `GET /repos/aaif-goose/goose` `license.spdx_id` must be `Apache-2.0`. Fetches via `$GOOSE_FETCH_BIN` or stdlib `urllib` in a temp HOME. Never imports or runs a Rust toolchain or the upstream tree. Content-hashes `~/.config/goose`, `~/.goose` and `~/.local/bin/goose` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/goose/latest.json`, else `pipelines/smoke/goose/latest.json`. Exit 1 = tag sha, type, or license mismatch. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = pin and license matched but the tool was not run, or the fetch cannot run (network, HTTP 403/429, timeout, bad timeout env). Never exit 0. Tests: `python3 -m unittest tests.test_x_intake_smoke_235` (13 stub tests, no network).
- **Non-goals**: no piped shell installer, no install outside `$DOLIOS_TMP`, no account sign-up, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin and license match becomes exit 0 | Keep exit 2; this smoke never runs the tool and records no measured result |
| Piped shell installer | The documented CLI installer runs on the host | Do not run it; a trial uses the pinned release tarball and checks release checksums |
| Large tool surface | An extension reaches a shell outside the task | One small task under `$DOLIOS_TMP` with a temp HOME; no host install |
| oi-kit alpha | Bindings or in-process inference change under the pin | Prefer the pinned CLI tarball and the Ollama provider |
| Pin drift | `main` moves (it already differed at check time) | Smoke checks tag v1.63.0 object sha and type commit |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional keyless trial on nimo under `$DOLIOS_TMP` using the pinned release tarball (verify against release checksums), provider Ollama with a local model, one small task. No piped-shell installer. No Feature GO.
