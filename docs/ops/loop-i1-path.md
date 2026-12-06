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

7. **Weekly I3 recheck.** `scripts/catalog_i3_recheck.py` reads `data/i3-health-checks.json` (every current I3 slug, command or `none`, timeout, `cage` flag). The tick runs it inside the online block. The week id is America/Los_Angeles `%G-W%V` stored in `data/i3-recheck.json`. A second run the same week prints `skipped week` unless `--force` or `PFY_I3_RECHECK_FORCE=1`. A real check failure sets `recheck_failed` and demotes I3 to I2 (ledger result `demote`, rule `i3-recheck`). A later pass re-promotes only that marker. `none` plus a missing main-run receipt is flagged `receipt missing` and the stage stays I3. The report receipt is not a main-run receipt and is never written to `eval/integrate/<slug>/receipt.json`. A live `.pid` skips the slug. Cage-down flags the row (`flag <slug> cage-down: ...`) and does not demote. `ops/systemd/catalog-i3-recheck.service` and `.timer` are documentation. They are not installed. The loop tick owns the schedule and uses the existing fetch/rebase on commit.

8. **Cage health.** `scripts/cage_health.py` uses `PFY_DOCKER_BIN` or `docker`. It reports `agent-cage-agent not running`, `agent-cage-mcp-host not running`, `agent-cage-proxy not running`, `agent-cage-proxy has no agent-cage_external network`, and `agent-cage-proxy upstream unreachable` (stdout contains `Network is unreachable` or `502`). The loop calls it only when `PFY_DOCKER_BIN` is set or `PFY_CAGE_CHECK=1`. A cage-dependent slug (registry `cage: true`, via `--cage-slug`) is skipped with `cage-down:<why>` and a needs-mark row of kind `cage-down`. The next needs-mark rewrite drops that row. No sticky `.parked` file. `PFY_CAGE_AUTO_RECOVER=1` (default off) runs `docker start` on a stopped agent or mcp-host and inspects again. Proxy network loss is detect-only. Ordinary eval and integrate lanes still use rootless podman through `lane_cage.py` and are not parked because docker is down. `restart: unless-stopped` is set on `agent` and `mcp-host` in `harness/agent-cage/overlays/grok/docker-compose.override.yaml` and `harness/agent-cage/overlays/local-ollama/docker-compose.local-ollama.yaml`.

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

`tests/test_catalog_i1_path.py` covers: legacy evq launch and the distinct skip reasons; integrate slot reserve under a trial backlog and under a daily cap of 19; arize-shape refuse, clamp to I2, then integrate lane to I3 with a stub receipt; I3 still refused without a receipt; allowlisted dirt committed and unexpected dirt parked and not retried; park-retry on the two dirt shapes and on `worktree path exists`; recheck demote, re-promote, missing-receipt flag, and cage-down flag; fake docker agent-down, auto-recover, and proxy without `agent-cage_external`.

## Known cause

A docker daemon restart left containers whose restart policy was `no` stopped, including `agent-cage-mcp-host`. The proxy lost its `agent-cage_external` attachment because host port `127.0.0.1:9090` was already bound. Egress then failed with `Network is unreachable` or HTTP 502. The health check detects that. The compose fix for the port bind lives outside this repo (live compose is under `~/.agentcage`).

## Follow-ups

- Reattach the proxy to `agent-cage_external` with a compose change outside this repo. This tree only detects the loss.
- The `mcp-host` restart key merges into the base service. Compose-up fails if that base service is absent.
- Set `PFY_CAGE_CHECK=1` on the operator tick that should inspect docker. Leave `PFY_CAGE_AUTO_RECOVER` unset until a stopped agent or mcp-host should be started.
- A live tick with the cage up will run the registry commands, including `make smoke-repowise` (in-cage pip, 30s timeout), `make smoke-codebase-memory`, `make smoke-litellm-ollama`, `make smoke-write-guard`, `bootstrap/grok-cli/scripts/verify_skills.py`, and the hiroute `routing list` check. A missing hiroute binary prints `hiroute binary missing` and demotes. Do not enable `ops/systemd/catalog-i3-recheck.timer`.
- `docs/ops/INTEGRATE.md` still says the integrate process does not demote. Demotion is the recheck driver, a separate command.

## Enable at land (not applied yet)

- `PFY_CAGE_CHECK=1` for the live loop. `ops/systemd/catalog-loop.service` loads `EnvironmentFile=-%h/.config/pfy/loop.env` (line 16). Add this line to that file: `PFY_CAGE_CHECK=1`.
- The `catalog-i3-recheck` timer is not needed. The loop tick runs `scripts/catalog_i3_recheck.py` on every online tick. The script skips when `data/i3-recheck.json` already names this America/Los_Angeles week. `PFY_I3_RECHECK_FORCE=1` runs it again the same week.
- `PFY_CAGE_AUTO_RECOVER` stays unset.

## Limits

- Cage-down does not demote an I3 card. A real check failure does.
- Grandfathered I3 cards whose registry command is `none` stay I3 and are flagged `receipt missing`. No main-run receipt is invented.
- The recheck report is the week stamp. A tick with `PFY_LOOP_NO_PUSH=1` rewrites it in a fresh worktree and does not push it.
