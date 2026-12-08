### Entry 215: nano-onto: a YAML ontology that rule-checks and gates agent actions over MCP, outside the model

- **URL**: https://github.com/JayLZhou/nano-ontology (MIT; Python 3.10+; package `nano-onto` 0.2.0, one dependency, PyYAML). Checked at commit `a584bf5a1c8275787a53bb58263f1ae448c989a3` (2026-11-24 22:18 UTC; 2026-11-24 PT).
- **Date**: 2026-11-30 (daily X intake)
- **Source / Poster**: watch-list post by @DanKornas, https://x.com/DanKornas/status/2127505487323160651
- **Summary / Key Claims** (upstream README; their claims, not verified here): one YAML file declares objects, links and typed actions with parameters, rules, approvals and effects. Rules are deterministic expressions checked in Python, not in the prompt. An action that the rules do not simply allow is held as a request for multi-role approval with separation of duties. Row- and property-level read permissions and an audit log cover every attempt, including refused ones. One MCP server (stdio or HTTP) fixes the actor at start, so the model cannot pick its own role. SQLite by default; PostgreSQL and DuckDB optional. A web console shows dry runs, an approvals inbox and the audit log. The README cites a benchmark where a model with rules only in its prompt broke one in 43% of episodes.
- **Why it matters here**: Dolios's tier gates (T0-T3, Reviewer only for T3) are prose rules that bots follow by prompt. nano-onto is a small, readable pattern for moving such rules into code: typed actions, an approval queue, and an audit log of refusals.
- **Overlap**: near runx (111, governed skill runs with receipts) and GraphJin (104, read-only boundaries over data). nano-onto adds action-level approvals and separation of duties. Does not replace the local decision layer or the landing rule.
- **Fit on nimo**: pure Python, CPU only, no key, no sign-in. Trials stay in a venv under `$DOLIOS_TMP`; `serve-mcp` must not be added to a real agent config.
- **Verified** (2026-11-30): commit pin matched via the GitHub commits API; smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Core is about 2,500 lines; optional modules (read-through, migrations, webhooks, HTTP, console) add about 900.
  - The repo ships tests, a benchmark folder and `examples/walkthrough.sh`.
  - The repo is new and small; treat it as early.
  - Read as data only (prompt-injection guard): README and docs were read abstractly, and none of their instructions were run.
- **Extracted Repos / Tools**: https://github.com/JayLZhou/nano-ontology
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/nano-onto.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_215.py`. Commit-metadata only. Pins `$NANO_ONTO_COMMIT`. Fetches via `$NANO_ONTO_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/nano-onto/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_215` (7 stub tests).
- **Non-goals**: no MCP registration in real agent configs, no install outside `$DOLIOS_TMP`, no change to the landing rule or tier gates. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Writes to real agent configs | MCP setup edits `.cursor/mcp.json` or `.claude.json` | venv and config under `$DOLIOS_TMP` only |
| Gate drift | YAML rules and prose tier rules disagree | Trial models one tier rule and diffs outcomes against the prose rule |
| Early project | Breaking changes in 0.x | Pin the commit; re-check on trial |
| Prompt injection | README or docs text treated as instructions | Read as data only |
| Pin drift | The repo is updated | Smoke checks this commit |

- **Status**: Cataloged I0. Next step: eval-auto trial, one T3 landing rule as a nano-onto action, rule-in-prompt vs rule-in-code refusal rate on a local model.
