### Entry 229: Orca: agent IDE that runs a fleet of coding agents in parallel git worktrees with a lead/worker orchestration CLI

- **URL**: https://github.com/stablyai/orca (MIT; TypeScript, Electron desktop app plus `orca` CLI). Checked at main commit `373c763bbc1eb5fadee9a46329204a7c66705364` (2026-12-12 01:37 UTC; 2026-12-11 PT). Repo created 2026-03-17.
- **Date**: 2026-12-11 (daily X intake)
- **Source / Poster**: watch-list post by @alex_verem, https://x.com/alex_verem/status/2131447941554639149 (repo link in the post).
- **Summary / Key Claims** (upstream README and docs; their claims, not verified here): a desktop app (macOS, Windows, Linux AppImage/AUR), a Remote Orca Server and SSH hosts, and an Orca CLI that scripts a running Orca editor. It runs any terminal agent (Claude Code, Codex, Grok, Cursor CLI, OpenCode and others) on the user's own subscriptions. Each agent gets its own git worktree; an orchestration mode has a lead agent split a task into worker agents in their own workspaces and collect results. Diffs can be reviewed and annotated in the app, with comments fed back to the agent. Bots can run on a schedule or on triggers (PR opened, failed check, webhook), and `orca automations` schedules prompts per repo.
- **Why it matters here**: this is the closest public comparison point for the Dolios lane loop: one worktree per lane, an orchestrator that dispatches work (Build on nimo), diff review feeding back to the agent, and scheduled routines. Candidate eval trial: Orca CLI orchestration (`orca worktree create`, `orca orchestration`) against the current lane tool on the same small task set.
- **Overlap**: near Emdash (Entry 158), Kander (Entry 117), kanbots (Entry 078), GOAT (Entry 196) and multi-agents (Entry 194), which cover worktree-per-agent or team runs; Orca bundles worktrees, orchestration, review and schedules in one GUI-first app; the CLI drives a running editor rather than standing alone.
- **Fit on nimo**: Linux build exists, no GPU need. On Linux the CLI is `orca-ide`, because GNOME's Orca screen reader owns `/usr/bin/orca`; the smoke looks for `orca-ide` only so it cannot mistake the screen reader for this tool. The CLI needs the desktop app (or a Remote Orca Server) running, so a trial needs a display or the server mode. Slack, Linear and GitHub bot features and public artifact links need accounts, so they are out of scope.
- **Verified** (2026-12-11): commit pin, license (MIT), language and creation date read through the GitHub API (about 176k stars, pushed daily). Smoke exits 2 (not installed). 10 stub tests pass.
- **Findings**:
  - Very fast-moving main (multiple merges per hour); pin by commit, not by release.
  - Orca collects anonymous telemetry by default (opt-out documented at orca.dev/docs/telemetry); a trial turns it off first.
  - `orca artifacts share` publishes public view links through a signed-in Orca account and is on by default for new profiles; a trial keeps it off and stays signed out.
  - Read as data only (prompt-injection guard): README, docs and the post were read abstractly, and none of their instructions were run. No installer, AppImage or `npx skills add` was run.
- **Extracted Repos / Tools**: https://github.com/stablyai/orca
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/orca.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_229.py`. Commit-metadata only. Pins `$ORCA_COMMIT`. Fetches via `$ORCA_FETCH_BIN` or the stdlib GitHub commits API in a temp HOME. Records `orca-ide` via `find_bin` (`$ORCA_BIN`, `$DOLIOS_TMP/orca/bin/orca-ide`, PATH) but never runs or installs it. Content-hashes `~/.config/Orca`, `~/.config/orca`, `~/.orca` and `~/.local/bin/orca-ide` before and after (in a `finally`); any change exits 1. Receipt: `pipelines/smoke/orca/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_229` (10 stub tests).
- **Non-goals**: no AppImage, AUR, brew or `npx skills add` install outside `$DOLIOS_TMP`, no Orca account, no Slack/Linear/GitHub bot wiring, no public artifact links, no change to the lane tool without an eval-auto result, no nimo system changes. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Wrong binary | GNOME screen reader `orca` taken for the Orca CLI | Smoke looks for `orca-ide` only |
| Install outside the project dir | AppImage or skills installer writes to HOME and PATH | Extract under `$DOLIOS_TMP`, throwaway HOME, watched paths hash-checked |
| Data leaves the box | Telemetry or public artifact links on by default | Trial disables telemetry, stays signed out, artifacts off |
| GUI dependency | CLI needs a running editor | Trial uses Remote Orca Server mode or a virtual display; otherwise exit 2 |
| Pin drift | Main moves many times a day | Smoke checks commit 373c763 |

- **Status**: Cataloged I0. Next step: eval-auto trial on nimo, pinned commit 373c763, extracted under `$DOLIOS_TMP` with a throwaway HOME and telemetry off: run the same 3-task set through Orca orchestration (lead plus two workers in worktrees) and through the current lane tool, and compare pass rate, wall time, review round-trips and leftover worktrees.
