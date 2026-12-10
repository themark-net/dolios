# Supersede watch: no reinvention

**Owner rule (the operator, 2026-11-08):** dolios does not reinvent. If another project does the full suite better, we stop work and use theirs.

## The suite

dolios is only worth building while no one else does all four parts together:

| Part | Means |
|------|-------|
| track | Watches outside sources (X first, then GitHub and feeds) for new tools on its own |
| catalog | One deduped catalog, a record and stage card per tool |
| evaluate | Scores each tool's claims against a rubric of improvement vectors, with staged evidence I0-I4 |
| integrate | Wires the tool in for real, proves it with a run on main, local-first |

Harnesses (Grok Build, OpenCode, Hermes, AgenC), skill packs and skill registries come close on one or two parts. They are things we catalog and adopt, not reasons to stop.

## Rules

1. `data/supersede-watchlist.json` lists each near-match: repo, coverage per part (none, partial, full), verdict (`replace_us`, `adopt_part`, `watch`), reason, last check date.
2. A project covering two or more parts at `partial` or `full` is a **supersede candidate**. `none` does not count. A list of part names, with no levels, is not coverage. Each recheck reads its README and changelog again, not just the star count.
3. A project at full on all four parts makes `scripts/supersede_check.py` fail with STOP. That goes to the operator as a real decision: stop and adopt, adopt parts, or keep going with a written reason. Never silently.
4. `replace_us` needs all four parts full. Lower verdicts can adopt a part through the normal catalog path (stage card, I-stages).
5. Intake and eval: when a new tool covers two or more parts at `partial` or `full`, tag it `#supersede-candidate` in `sources/` and TOOLS.md and add it to the watchlist. `python3 scripts/supersede_check.py --parts track=partial,catalog=partial` gives the answer. A bare name list exits 2.
6. Recheck every 30 days (`recheck_days`), or right away when a watched project ships a release that adds a part. Stale entries show in `supersede_check.py` output.

## Recheck lane

`scripts/supersede_recheck_lane.sh` is the 30-day recheck. The cage kind `supersede` has no web tool: its allowlist is read and edit only, and `web_search` / `web_fetch` are forbidden. It does not reach the web through x.ai. A prompt that told the model to read the public web made it announce searches it could not run, burn turns, and either hit max turns or exit without editing the watchlist.

The host runs `scripts/supersede_prefetch.py` first (override with `DOLIOS_SUPERSEDE_PREFETCH`). For each stale watchlist row it fetches the README, changelog, up to five GitHub releases, and repo metadata, or the page text when the URL is not `github.com/<owner>/<repo>`. The tree lands at `<quarantine root>/supersede-recheck` (`DOLIOS_QUARANTINE_DIR`, else `~/.cache/dolios/quarantine`). The cage mounts that one directory read-only. `INDEX.md` and `MANIFEST.json` sit at the top. Fetched files are untrusted data. The lane has no web search, no web fetch, no shell and no network.

A project is `ok` when its README or page is there and metadata and releases did not fail (a missing changelog is normal). `partial` means the README or page is there but metadata or releases failed. `failed` means no README or page; that row stays untouched. One project's failure does not skip the others.

A cage exit of 0 that does not edit the watchlist is a failure. The lane always has stale projects by the time it starts, and a real recheck at least bumps `last_checked`. The park line starts with `no-change`. `recheck.done` is not written and the dispatched marker stays.

Park file `recheck.parked` is one line:

| Starts with | When |
|---|---|
| `grok timeout (cage limit Ns)` | exit 124, or the log says `lane-cage: timeout` |
| `lane cage unavailable (no unconfined fallback)` | exit 5, or the log says the cage is unavailable |
| `lane cage refused:` | the cage refused before grok wrote anything |
| `grok max turns reached (limit N, no watchlist edit)` | the log says max turns. If it also asked for web tools the cage withholds, the line says so |
| `grok forbidden tool attempt:` | the log says `permission required:` |
| `grok failed (exit N):` | anything else from the cage |
| `host prefetch failed:` | the host prefetch exited non-zero (retryable prefix; the supersede tick still waits on the park file) |
| `no stale project matched the watchlist` | prefetch found no stale name in the watchlist |
| `no-change:` | grok exited 0 and edited nothing |

| Env | Default | What |
|---|---|---|
| `DOLIOS_SUPERSEDE_MAX_TURNS` | 120 | cage `--max-turns` (was 250) |
| `DOLIOS_SUPERSEDE_TIMEOUT` | 3600 | cage `--timeout` seconds (was 7200) |
| `DOLIOS_SUPERSEDE_PREFETCH` | `scripts/supersede_prefetch.py` | host prefetch executable |
| `DOLIOS_SUPERSEDE_README_CAP` | 16000 | README bytes kept |
| `DOLIOS_SUPERSEDE_CHANGELOG_CAP` | 10000 | changelog bytes kept |
| `DOLIOS_SUPERSEDE_RELEASES_CAP` | 5000 | releases file bytes kept |
| `DOLIOS_SUPERSEDE_PAGE_CAP` | 16000 | non-GitHub page bytes kept |

Recovery: read `recheck.parked`, fix the cause, then remove `recheck.parked` and `recheck.dispatched`. `tried-YYYYMMDD` (America/Los_Angeles) still blocks that day. The loop retries the next day.

## Last check (2026-11-08)

No project covers all four. The closest are Flux by Nairon-AI (X radar, deduped recommendations, install and verify; dormant since May, recommendations repo gone) and X Patrol Deploy (X feed triage and auto-install for OpenClaw). Neither scores improvement vectors or proves integration with a run. Hermes improves from its own sessions, not from outside tools. Sandcastle, Pocock's skills, OpenCode and AgenC are parts we already use or watch. Details are in the watchlist.
