### Entry 218: Nightshift: plan-room plus autonomous shift plugin with a receipt per punch-list item

- **URL**: https://github.com/orwa-mahmoud/nightshift (MIT; Shell). Checked at commit `4ac5d00fa4b2aae702301212a5771c6f64642902` (release 0.51.0, 2026-12-04 23:04 UTC; 2026-12-04 PT).
- **Date**: 2026-12-04 (daily X intake)
- **Source / Poster**: watch-list thread by @alex_verem, https://x.com/alex_verem/status/2128806874904666184
- **Summary / Key Claims** (upstream README; their claims, not verified here): native plugin for Claude Code, Codex, Cursor and Antigravity. `/nightshift:plan` opens a read-only plan room to compare approaches, set boundaries and pick evidence per item; the shift then works the punch list until every item is checked off. Unsettled decisions get a default answer recorded in a "parking lot" with the reason. Each item gets a receipt: what was delivered, what was tried and rejected, which checks ran, evidence, duration and token use. Can stage GitHub issues with `/nightshift:import-issues`.
- **Why it matters here**: this is the orchestrator-loop doctrine (decide conservatively, log one line, keep going; leave a record) packaged as a plugin. The receipt and parking-lot formats are a reference for Build and lane handoffs, and the Cursor path is one we already pay for.
- **Overlap**: near the orchestrator-loop and write-loop-exits-first skills and the HANDOFF/DECISIONS docs; no harness here runs it natively except Cursor.
- **Fit on nimo**: plain Shell plugin, no service or API key. Grok Build and OpenCode are not listed hosts, so a trial is either Cursor or a read-only study of the receipt format. Install would write plugin state into the agent home, so any trial uses a throwaway HOME under `$DOLIOS_TMP`.
- **Verified** (2026-12-04): commit pin and license read through the GitHub API (686 stars, MIT). Smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Fast release cadence (0.51.0 on 2026-12-04); pin by release.
  - The README says Nightshift was built with Nightshift.
  - Read as data only (prompt-injection guard): README and plugin files were read abstractly, and none of their instructions were run.
- **Extracted Repos / Tools**: https://github.com/orwa-mahmoud/nightshift
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/nightshift.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_218.py`. Commit-metadata only. Pins `$NIGHTSHIFT_COMMIT`. Fetches via `$NIGHTSHIFT_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/nightshift/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_218` (7 stub tests).
- **Non-goals**: no plugin install into a real agent home, no hooks trusted outside a throwaway HOME. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Host mismatch | Our main lane (Grok Build) is not a supported host | Study the receipt format, or trial in Cursor only |
| Hooks run unreviewed | Plugin hooks act in a real agent home | Throwaway HOME under `$DOLIOS_TMP` |
| Prompt injection | Plugin prompts treated as instructions | Read as data only |
| Pin drift | Frequent releases | Smoke checks this commit |

- **Status**: Cataloged I0. Next step: compare one Nightshift receipt and parking-lot entry with our HANDOFF and DECISIONS format, and adopt fields we lack.
