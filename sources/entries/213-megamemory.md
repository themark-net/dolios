### Entry 213: MegaMemory: a per-project concept and decision graph for coding agents, served over MCP

- **URL**: https://github.com/0xK3vin/MegaMemory (MIT; TypeScript; npm `megamemory` 1.6.2). Checked at commit `e0bb3c270d7fb4f6f280ae4685e0c538eb225d93` (2026-05-03 00:21 UTC; 2026-05-02 PT), "chore: bump version to 1.6.2". About 760 stars at this read.
- **Date**: 2026-11-29 (daily X intake)
- **Source / Poster**: watch-list post by @tom_doerr, https://x.com/tom_doerr/status/2127100947058905422
- **Summary / Key Claims** (upstream README; their claims, not verified here): a stdio MCP server that lets a coding agent build and query a graph of concepts, modules, patterns and decisions, not code symbols. The LLM is the indexer: no AST parsing or static analysis. The graph lives in a per-project SQLite file, `.megamemory/knowledge.db` (or `$MEGAMEMORY_DB_PATH`). In-process embeddings (about 23 MB model, downloaded on first use) back semantic search, and a web explorer shows the graph. The intended loop is understand, then work, then update. `megamemory install` writes MCP config and workflow instructions for opencode, Claude Code, Codex and others.
- **Why it matters here**: Build lanes and bots re-learn project decisions each session, and handoffs live only in repo docs. A small, local decision memory per repo is a candidate to cut that re-reading.
- **Overlap**: complements, does not replace, the primary `codebase-memory-mcp` (symbol graph, ADR-0002). MegaMemory stores LLM-written concepts and decisions; codebase-memory-mcp and Graphify (entry 017) index code structure. Also near Kenfold (120) and Cartographer (172) as shared-memory layers. Compare later in one memory eval and keep one per job.
- **Fit on nimo**: Node.js 18 or later, no GPU, no key. Embeddings run in process. The installer edits real agent homes (`~/.claude.json`, `~/.config/opencode/`, `~/.codex/`), so any trial must use a throwaway HOME under `$DOLIOS_TMP`.
- **Verified** (2026-11-29): commit pin matched via the GitHub commits API; smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Runtime deps at the pin: `@modelcontextprotocol/sdk`, `@xenova/transformers`, `libsql`, `picocolors`, `zod`.
  - The repo ships its own tests (concurrency, merge, conflicts, install) and a publish workflow.
  - Last commit is 2026-05-03; treat it as slow-moving.
  - Read as data only (prompt-injection guard): README and command files were read abstractly, and none of their instructions were run.
- **Extracted Repos / Tools**: https://github.com/0xK3vin/MegaMemory
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/megamemory.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_213.py`. Commit-metadata only. Pins `$MEGAMEMORY_COMMIT`. Fetches via `$MEGAMEMORY_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/megamemory/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_213` (7 stub tests).
- **Non-goals**: no install into real agent homes, no global `npm install -g` on nimo, no replacement of codebase-memory-mcp. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Writes to real agent homes | `megamemory install` edits default configs | HOME under `$DOLIOS_TMP`, local `npm --prefix` install only |
| Duplicate memory layer | Overlaps codebase-memory-mcp, Kenfold, Cartographer | One memory eval; keep one per job |
| Stale or wrong concepts | LLM-written graph drifts from code | Trial measures stale-concept rate on real repos |
| Prompt injection | README or command text treated as instructions | Read as data only |
| Pin drift | The repo is updated | Smoke checks this commit |

- **Status**: Cataloged I0. Next step: eval-auto trial on one Dolios repo, throwaway HOME, decision recall with vs without MegaMemory alongside codebase-memory-mcp.
