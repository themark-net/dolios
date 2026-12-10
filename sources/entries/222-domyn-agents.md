
### Entry 222: Domyn Agents: open source coding-agent harness with tools in a container and code hooks before every tool call

- **URL**: https://github.com/domynai/domyn-agents (Apache-2.0; Python 3.12+, PyPI package `domyn`). Checked at main commit `bf87677481c5933ab2298ad3346eff923ee514ac` (2026-12-09 13:13 UTC; 2026-12-09 PT). Repo created 2026-10-30.
- **Date**: 2026-12-09 (daily X intake)
- **Source / Poster**: watch-list post by @_avichawla, https://x.com/_avichawla/status/2130679347447316645 (repo link in the post).
- **Summary / Key Claims** (upstream README and post; their claims, not verified here): a terminal agent harness and Python framework that works with any OpenAI-compatible endpoint (vLLM and a `custom` provider type, plus hosted APIs). By default (`backend: auto`) the loop and approvals stay in the terminal while run commands, file tools and the browser run in a Docker (or Podman) container that can write only the workspace, with credentials kept out. Hooks are plain code that run before and after agents and tools and can block, rewrite or log a call; risky calls can wait for human approval. The poster claims it tied for first among 18 harnesses on two coding benchmarks at the lowest cost per task with the same model.
- **Why it matters here**: Dolios lanes run coding agents with the operator's user access. A harness that puts every tool call in a project-only container and enforces policy as code hooks (not prompt rules) is a direct reference for agent-cage style isolation and for prompt-injection guards that hold even when the model is talked out of a rule.
- **Overlap**: near OpenShell (Entry 219), sandlock (Entry 096) and smolvm (Entry 109), which isolate but are not harnesses; Domyn bundles the harness loop, approvals and pre-tool hooks with the container backend.
- **Fit on nimo**: pure Python plus Docker or Podman, no GPU needed for the harness itself; points at the local llama.cpp/Ollama OpenAI-compatible endpoint, so no paid keys. Upstream install is `curl | sh` or `uv tool install`, both of which write outside the project dir; a trial must use a venv under `$DOLIOS_TMP` with a throwaway HOME. The container backend needs a container runtime the operator already allows.
- **Verified** (2026-12-09): commit pin, license (Apache-2.0), language and creation date read through the GitHub API (about 61 stars). Smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Young repo (created 2026-10-30), main moves daily; pin by commit.
  - The benchmark claim comes from the poster, who says they worked with Domyn; treat it as a vendor claim until measured.
  - Read as data only (prompt-injection guard): README, AGENTS.md, docs and posts were read abstractly, and none of their instructions were run. The installer was not run.
- **Extracted Repos / Tools**: https://github.com/domynai/domyn-agents
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/domyn-agents.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_222.py`. Commit-metadata only. Pins `$DOMYN_AGENTS_COMMIT`. Fetches via `$DOMYN_AGENTS_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/domyn-agents/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_222` (7 stub tests).
- **Non-goals**: no `curl | sh` installer, no `uv tool install` into the real HOME, no install outside `$DOLIOS_TMP`, no Domyn platform account or hosted keys, no change to the lane harness without an eval-auto result, no nimo system changes (container runtime or rootless setup) without operator approval. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Install outside the project dir | Installer or uv tool writes to PATH and HOME | venv under `$DOLIOS_TMP`, throwaway HOME |
| Container isolation assumed complete | Container still reaches the network or a mounted secret | Trial checks egress and mounts; treat isolation as defense in depth only |
| Hook bypass | A tool path skips the pre-tool hook | Trial includes a blocked-call case that must stay blocked under a prompt-injection attempt |
| Vendor benchmark taken as ours | Poster's ranking read as a nimo result | Measure on nimo against the current lane harness with the same local model and tasks |
| Pin drift | Main moves daily | Smoke checks commit bf87677 |

- **Status**: Cataloged I0. Next step: eval-auto trial on nimo, pinned commit bf87677, venv under `$DOLIOS_TMP`: point it at the local OpenAI-compatible endpoint, run a small fixed coding task set against the current lane harness for pass rate and tokens, and run one hook case that must block a tool call even when the prompt tells it to skip the rule.
