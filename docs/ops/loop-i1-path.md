# Handoff: legacy I1 to I3 path

Branch `bot/loop-i1-path`. Phase 2 adds the mechanism. No `data/stages/*.json` card, evidence string, receipt, or `tier_ceiling` was edited by hand. The real slugs (arize-phoenix, jcode, council-of-high-intelligence, drawio-skill, repowise, HiRoute, and the six grandfathered I3s) are fixtures inside tests only.

## What changed

The catalog loop can launch a legacy I1 as a fresh eval lane, clamp a verdict onto the highest stage the rules allow, raise the ceiling before that apply, and keep one running slot and one daily-cap slot for an integrate lane. The integrate driver commits the receipt, the `receipt:` item, and the stage write, then pushes, then writes `LANDED_<slug>` where the loop scans. A weekly recheck and a docker cage check run from the same tick.

## Mechanism per blocker

1. **is_taken.** `scripts/catalog_loop.sh` `is_taken` treats an evq marker (`*.done`, `*.dispatched`, `*.parked`, `LANDED_`) as taken for an eval lane only when `eval/evals/<slug>/VERDICT.json` exists. A one-line `VERDICT` does not count. The launch log records `legacy-evq-no-verdict` on that launch. Integrate kind looks only at integrate marker dirs plus a live eval `.pid`. Skip reasons in `loop.latest.json` `skip_reasons` are `dispatched`, `done`, `parked`, `landed`, `launch-check`, `needs-mark`, and `cage-down:<why>`. The queue file order is unchanged, so ref-mode stays last. When any integrate slug is launchable, one of the four running slots and one of the daily cap of 20 is held back from eval lanes. Evals that lose that slot are omitted from `launched` and are not marked skipped.

2. **Evidence typing.** `retype_evidence` in `scripts/catalog_apply_verdict.py` rewrites an evidence item that is an existing repo-relative file under `scripts/`, `harness/`, `bootstrap/`, `examples/`, or `docs/` to `path:`. When `eval/evals/<slug>/results.json` or `probe.py` exists it appends `probe:`. URLs, `pin:`, `entry:`, `license:`, and `notes` stay as written. The eval and integrate driver tickets, and the two lane skills, require `path:`, `probe:`, `make:`, or `receipt:`.

3. **apply_verdict clamp.** Apply walks the stages and writes the highest one whose rules pass, strictly above the current stage and at or below the proposal. Stdout and the ledger say `clamped I3 -> I2` and then the PROMOTE line. Exit 0. A proposal where no higher stage passes, and an excluded card, still refuse. The refuse ledger is taken from the card before retype and before the receipt link.

4. **Ceiling raise.** The tick runs `catalog_auto_raise.py` before the LANDED apply. `lane_kind` (unchanged) returns `integrate` for an I2 card whose ceiling is I3 or I4 and which has no receipt. `link_main_receipt` still reports a valid on-disk receipt when the card has a hard stop. Stage rules still refuse I3, and the refusal text keeps the `HS-*` id. A `receipt:` item that is already present and valid is left alone. A bad `receipt:` item is not replaced by the file.

5. **Integrate land.** After a fast-forward, apply runs when `VERDICT.json`, the stage card, and either `receipt.json` or `run-on-main.sh` exist. The driver commits allowlisted dirt (the receipt, the `receipt:` item, the stage write) and pushes that commit before it writes `LANDED_<slug>`. It writes the marker under the lane mark dir and, when `PFY_LOOP_STATE` is set, under `$PFY_LOOP_STATE/integrate/`. A JSON-only success path stays structural for `test_select`: `probe.py` and `run-on-main.sh` under `eval/evals/<slug>/` and `eval/integrate/<slug>/` count as per-tool artifacts only when a test names the full path.

6. **Dirty worktree after grok.** Before parking, both drivers call `lane_path_guard.py --commit-allowlist`. Expected paths (`eval/evals/<slug>/**`, `eval/integrate/<slug>/**`, `data/stages/<slug>.json`, the smoke example globs) are committed as `lane: commit verdict artifacts`. `tmp/` scratch is ignored. Any other dirt, including `scripts/` and `pfylib/`, parks `dirty worktree after grok` and commits nothing. `catalog_park_retry.py` treats `dirty worktree after grok`, `worktree path exists`, and `branch-exists` as retryable when the leftover is allowlist-clean: it commits that dirt, removes the worktree, and keeps the branch. Unexpected dirt stays `not-retryable`. `PFY_MAIN_GREEN` still short-circuits the GitHub check.

7. **Weekly I3 recheck.** On by default (`PFY_I3_RECHECK=0` opts out). `scripts/catalog_i3_recheck.py` reads `data/i3-health-checks.json`. The week id is America/Los_Angeles `%G-W%V` in `data/i3-recheck.json`. The same week prints exactly `skipped week` unless a card is I2 with `recheck_failed`, or `--force` / `PFY_I3_RECHECK_FORCE=1`. A real probe failure sets `recheck_failed` and demotes I3 to I2. A later pass re-promotes only that marker, including on the next tick of the same week. Each checked I3 card prints `working`, `flag`, or `demote`, then the slug and the reason, and the run ends with `summary`. Report status is `working`, `flagged`, `demoted`, or `skipped`. A row with no command stays I3 and is flagged `no probe: ...` (skill-up is the only one). A passing probe with no main-run receipt is `working` and the reason is `working; no main-run receipt`. The report is not a main-run receipt. A live `.pid` skips the slug. Cage-down flags and does not demote. The tick stores the counts and lines on `loop.latest.json` as `i3_recheck`. `ops/systemd/catalog-i3-recheck.service` and `.timer` are deprecated and not installed. The tick owns the schedule.

8. **Cage health.** On by default (`PFY_CAGE_CHECK=0` opts out). Offline ticks do not call docker. `scripts/cage_health.py` uses `PFY_DOCKER_BIN` or `docker`. It reports `docker-cli error`, `agent-cage-agent not running`, `agent-cage-mcp-host not running`, `agent-cage-proxy not running`, `agent-cage-proxy has no agent-cage_external network`, and `agent-cage-proxy upstream unreachable` (stdout contains `Network is unreachable` or `502`). A missing docker CLI only parks registry `cage: true` slugs (`cage-down:<why>`, needs-mark kind `cage-down`, no sticky `.parked` file). Auto-recover is on when the tick passes `$STATE` (`PFY_CAGE_AUTO_RECOVER=0` opts out). It runs `docker start` only for `agent-cage-agent` and `agent-cage-mcp-host`, once per 6 hours, stamp `$STATE/cage-auto-recover.stamp`. The proxy, dns, and every other container are never started. Proxy network loss is detect-only and the reason includes `docker network connect agent-cage_external agent-cage-proxy`. Ordinary eval and integrate lanes still use rootless podman through `lane_cage.py`. `restart: unless-stopped` is set on `agent` and `mcp-host` in `harness/agent-cage/overlays/grok/docker-compose.override.yaml` and `harness/agent-cage/overlays/local-ollama/docker-compose.local-ollama.yaml`.

9. **commit_generated.** `path_allowed` gained `data/i3-recheck.json` only. Stage cards were already allowed.

10. **Same tick.** A slug whose launch-check says `launch` launches even when needs-mark lists it. A park-retry `retry` line this tick does not turn a failed launch-check into `needs-mark`. `PFY_MAIN_GREEN` is unchanged.

## How to run the tests

Offline. No docker, no network, no model call. The new tests are `unittest` cases. This worktree's system `python3` has no pytest module. The session ran:

```bash
uv run --offline --no-project --with pytest python -m pytest -q \
  tests/test_catalog_i1_path.py \
  tests/test_catalog_loop_tick.py \
  tests/test_eval_lane.py \
  tests/test_integrate_lane_land.py \
  tests/test_catalog_fake_tool_e2e.py \
  tests/test_catalog_intake_dedupe.py \
  tests/test_catalog_loop_units.py \
  tests/test_catalog_verdict_fail_recover.py \
  tests/test_catalog_apply_verdict_receipt.py \
  tests/test_catalog_park_retry.py \
  tests/test_catalog_apply_receipt_link.py \
  tests/test_test_select.py
```

`uv.lock` from that command is not part of the change. Delete it if a run creates it.

`tests/test_catalog_i1_path.py` covers: legacy evq launch and the distinct skip reasons; integrate slot reserve under a trial backlog and under a daily cap of 19; arize-shape refuse, clamp to I2, then integrate lane to I3 with a stub receipt; the tick itself re-applying that refused verdict and launching the lane on the next tick; I3 still refused without a receipt; allowlisted dirt committed and unexpected dirt parked and not retried; park-retry on the two dirt shapes and on `worktree path exists`; recheck demote, same-week re-promote, `no probe` flag, `working; no main-run receipt`, and cage-down flag; a demote committed through `commit_generated` and promoted on the next tick; fake docker allowlist, 6 hour stamp, opt-out, and proxy without `agent-cage_external`.

## Known cause

A docker daemon restart left containers whose restart policy was `no` stopped, including `agent-cage-mcp-host`. The proxy lost its `agent-cage_external` attachment because host port `127.0.0.1:9090` was already bound. Egress then failed with `Network is unreachable` or HTTP 502. The health check detects that. The compose fix for the port bind lives outside this repo (live compose is under `~/.agentcage`).

## Follow-ups

- Reattach the proxy to `agent-cage_external` with a compose change outside this repo. This tree only detects the loss. Until that lands, the tick may `docker start` a stopped `agent-cage-mcp-host` at most once per 6 hours. It does not start the proxy.
- The `mcp-host` restart key merges into the base service. Compose-up fails if that base service is absent.
- A live tick with the cage up runs the registry commands, including `make smoke-repowise` (in-cage pip, 30s timeout), `make smoke-codebase-memory`, `make smoke-litellm-ollama`, `make smoke-write-guard`, `bootstrap/grok-cli/scripts/verify_skills.py`, the hiroute `routing list` check, and `python3 scripts/i3_probes.py <slug>` for the host probes. A missing binary or a dead service demotes. skill-up stays `no probe`. Do not enable the deprecated `ops/systemd/catalog-i3-recheck.timer`.
- `docs/ops/INTEGRATE.md` still says the integrate process does not demote. Demotion is the recheck driver, a separate command.

## Enabled at land

On by default in the tick. No `~/.config/pfy/loop.env` edit is required. `ops/systemd/catalog-loop.service` still loads that file when it exists.

- Weekly I3 recheck. Opt out with `PFY_I3_RECHECK=0`. The same America/Los_Angeles week still skips, except an I2 card with `recheck_failed`.
- Cage check. Opt out with `PFY_CAGE_CHECK=0`. A missing docker CLI reports `docker-cli error` and only parks `cage: true` slugs.
- Auto-recover. Opt out with `PFY_CAGE_AUTO_RECOVER=0`. `docker start` runs only for `agent-cage-agent` and `agent-cage-mcp-host`, at most once per 6 hours (`$STATE/cage-auto-recover.stamp`). The proxy is never started. Its lost network stays detect-only, and the reason includes `docker network connect agent-cage_external agent-cage-proxy`.

`ops/systemd/catalog-i3-recheck.service` and `.timer` are deprecated. The tick owns the week stamp, so the timer is unnecessary. Leave them uninstalled.

Optional opt-out block. Leave these commented to keep the defaults:

```
# PFY_CAGE_CHECK=0
# PFY_I3_RECHECK=0
# PFY_CAGE_AUTO_RECOVER=0
```

## Post-land proof plan (arize-phoenix)

The hourly user timer `catalog-loop.timer` fetches origin and runs the tick on origin/main (or `PFY_LOOP_REF` when that pin is already on origin/main). The worktree is `${PFY_LOOP_WT:-$HOME/.cache/pfy/tmp/loop/wt}` when the service starts from `$HOME`. Status is `$PFY_LOOP_STATE/loop.latest.json` (default `$HOME/.cache/pfy/tmp/loop/loop.latest.json`) and `pipelines/catalog/loop.latest.json` in that worktree.

1. Confirm the land commit is what the loop will run: `git -C "$PFY_LOOP_REPO" fetch origin && git -C "$PFY_LOOP_REPO" rev-parse origin/main`. Expected: the pinned SHA.
2. Wait for the next hourly tick, or run one: `systemctl --user start catalog-loop.service`.
3. Read the tick: `python3 -c 'import json; d=json.load(open("/path/to/loop.latest.json")); print(d["status"]); print("applied", d["applied"]); print("launched", d["launched"]); print("skip", d["skip_reasons"]); print("retry", d.get("rule_retry")); print("i3", d["i3_recheck"])'`. There is no `clamped` array. A clamp is `rule_retry` containing `promote arize-phoenix` while the card's `integration_stage` is `I2` and the verdict still proposes I3.
4. Expected within that tick: `data/stages/arize-phoenix.json` moves I1 to I2 and `applied` contains `arize-phoenix`. `hold arize-phoenix main-not-green` means eval-structural has not passed on that SHA, so the retry waits.
5. The launch reads the card again after the clamp. With a free running slot, this same tick's `launched` contains `arize-phoenix` (unit `pfy-lane-integrate-arize-phoenix`). One running slot and one daily slot stay reserved for that integrate lane. If `started_today` is already 20, `launched` stays empty and the next tick with a free slot launches it.
6. The lane commits I3, `receipt:eval/integrate/arize-phoenix/receipt.json`, and writes `LANDED_arize-phoenix` under `$PFY_LOOP_STATE/integrate/` and `tmp/integrate/` in the worktree. `pipelines/catalog/counts.latest.json` (or `dashboard.latest.md`) shows arize-phoenix at I3. `i3_recheck` on the weekly run has `working`, `flagged`, `demoted`, `total`, and one line per I3 card.

Rollback: put `PFY_I3_RECHECK=0` and `PFY_CAGE_CHECK=0` in `~/.config/pfy/loop.env`, and `git revert` the land commit. A recheck demote is undone by a later tick whose probe passes. It does not need a hand edit of the card.

## Limits

- Cage-down does not demote an I3 card. A real probe failure does.
- skill-up has no host probe. It stays I3 and is flagged `no probe: catch-up report and entry only, no host binary or service`. No main-run receipt is invented.
- The recheck report is the week stamp. A tick with `PFY_LOOP_NO_PUSH=1` rewrites it in a fresh worktree and does not push it.
