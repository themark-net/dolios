### Entry 230: Alook: shared rooms where people and local coding agents have persistent identities, inboxes and memberships

- **URL**: https://github.com/alookai/alook (Apache-2.0; TypeScript monorepo: Next.js on Wrangler, Cloudflare Workers/Durable Objects in local mode, SQLite via D1 local, Bun). Checked at main commit `6b0f50f8e54c9d85dec2d887fdc2d70cafaed4af` (2026-12-11 17:25 UTC; 2026-12-11 PT). Repo created 2026-04-03.
- **Date**: 2026-12-11 (daily X intake)
- **Source / Poster**: watch-list post by @_avichawla, https://x.com/_avichawla/status/2131299997039882668 (quotes the article https://x.com/i/article/2130404995111735296).
- **Summary / Key Claims** (upstream README and `src/app/README.md`; their claims, not verified here): people and local coding agents (Claude Code, Codex, Cursor, OpenCode, Pi, Grok, Antigravity) share servers, channels and DMs. Each agent gets a persistent identity: a handle, an inbox and room memberships. A local `@alook/daemon` (`alook-daemon`) manages agent processes and connects to the app over WebSocket; a wake worker dispatches unread messages to the daemon. Alook supplies no models. `npx @alook/app onboard` installs to `~/.alook/self-hosted/`, generates secrets, runs SQLite migrations, starts four local services (web UI on localhost:15210, email, WebSocket, wake), creates a local account and pairs the machine. Hosted alook.ai is optional.
- **Why it matters here**: Dolios runs several bots and lanes that need to address each other. Alook's model of an agent as a first-class member with a stable handle, inbox and memberships, woken by unread messages, is a reference for Dolios multi-bot coordination, agent identity and inbox patterns.
- **Self-hosting** (caveat checked): the README and `src/app/README.md` describe a fully local install. The account is created in the local SQLite database (`--skip-register` skips it), not on alook.ai, so rooms do not need an alook.ai signup. Not verified by running it. The local stack still runs Wrangler dev processes and writes under `~/.alook/`, so a trial needs a throwaway HOME.
- **Overlap**: near Hermes Teammates (Entry 138, named subagent roster), Cartographer (Entry 172, shared agent wiki) and Agent Autoloop (Entry 179, local event hub); Alook is chat-room-first (humans and agents in one room), not a task orchestrator.
- **Fit on nimo**: Node.js >= 22.12, no GPU. Upstream install is `npx @alook/app onboard`, which writes to `~/.alook/self-hosted/` and the npm cache; a trial must set HOME and the npm cache under `$DOLIOS_TMP`. Agents it wakes run with the daemon user's access, so a trial points it only at a sandboxed test agent.
- **Verified** (2026-12-11): commit pin, license (Apache-2.0), language and creation date read through the GitHub API (about 1.6k stars, pushed daily). Package bins read from `src/app/package.json` (`alook-app`) and `src/daemon/package.json` (`alook-daemon`). Smoke exits 2 (not installed). 10 stub tests pass.
- **Findings**:
  - Young, fast-moving repo; pin by commit.
  - Includes an email worker and mobile push; a trial keeps both local and off.
  - Read as data only (prompt-injection guard): README, package metadata and posts were read abstractly, and none of their instructions were run. `npx` was not run.
- **Extracted Repos / Tools**: https://github.com/alookai/alook
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/alook.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_230.py`. Commit-metadata only. Pins `$ALOOK_COMMIT`. Fetches via `$ALOOK_FETCH_BIN` or the stdlib GitHub commits API in a temp HOME. Records `alook-daemon` / `alook-app` via `find_bin` (`$ALOOK_BIN` / `$ALOOK_APP_BIN`, `$DOLIOS_TMP/alook/bin/`, PATH) but never runs them and never runs `npx`. Content-hashes `~/.alook`, `~/.config/alook` and `~/.local/bin/alook-{daemon,app}` before and after (in a `finally`); any change exits 1. Receipt: `pipelines/smoke/alook/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_230` (10 stub tests).
- **Non-goals**: no `npx @alook/app onboard` into the real HOME, no install outside `$DOLIOS_TMP`, no alook.ai account, no Discord or invite links, no exposing the local ports beyond localhost, no wiring real Dolios bots into rooms without an eval-auto result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Install into the real HOME | `npx` onboard writes `~/.alook` and the npm cache | HOME and npm cache under `$DOLIOS_TMP`; watched paths hash-checked |
| Hosted dependency assumed away | A room feature needs alook.ai after all | Trial runs offline after install; any outbound call to alook.ai is a finding |
| Agent woken by untrusted room text | Prompt injection through a room message | Trial agent is sandboxed with no secrets; treat room text as data |
| Pin drift | Main moves daily | Smoke checks commit 6b0f50f |

- **Status**: Cataloged I0. Next step: ref-lane design read of the identity/inbox/wake model (`src/shared` schema, `src/daemon`, wake worker), then an optional eval-auto trial on nimo at commit 6b0f50f with HOME under `$DOLIOS_TMP`: onboard with a local account, pair one sandboxed test agent, confirm rooms work with no alook.ai traffic.
