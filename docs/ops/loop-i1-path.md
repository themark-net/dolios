# Handoff: legacy I1 to I3 path

Branch `bot/loop-i1-path`. Phase 2 adds the mechanism. Phase 6 (last section) makes the recheck read-only and fail-closed. No `data/stages/*.json` card, evidence string, receipt, or `tier_ceiling` was edited by hand. The real slugs (arize-phoenix, jcode, council-of-high-intelligence, drawio-skill, repowise, HiRoute, and the six grandfathered I3s) are fixtures inside tests only.

## What changed

The catalog loop can launch a legacy I1 as a fresh eval lane, clamp a verdict onto the highest stage the rules allow, raise the ceiling before that apply, and keep one running slot and one daily-cap slot for an integrate lane. The integrate driver commits the receipt, the `receipt:` item, and the stage write, then pushes, then writes `LANDED_<slug>` where the loop scans. A weekly recheck and a docker cage check run from the same tick.

## Mechanism per blocker

1. **is_taken.** `scripts/catalog_loop.sh` `is_taken` treats an evq marker (`*.done`, `*.dispatched`, `*.parked`, `LANDED_`) as taken for an eval lane only when `eval/evals/<slug>/VERDICT.json` exists. A one-line `VERDICT` does not count. The launch log records `legacy-evq-no-verdict` on that launch. Integrate kind looks only at integrate marker dirs plus a live eval `.pid`. Skip reasons in `loop.latest.json` `skip_reasons` are `dispatched`, `done`, `parked`, `landed`, `launch-check`, `needs-mark`, and `cage-down:<why>`. The queue file order is unchanged, so ref-mode stays last. When any integrate slug is launchable, one of the four running slots and one of the daily cap of 20 is held back from eval lanes. Evals that lose that slot are omitted from `launched` and are not marked skipped.

2. **Evidence typing.** `retype_evidence` in `scripts/catalog_apply_verdict.py` rewrites an evidence item that is an existing repo-relative file under `scripts/`, `harness/`, `bootstrap/`, `examples/`, or `docs/` to `path:`. A path with `..`, an absolute path, a root outside those prefixes, or a symlink that resolves outside them stays untyped. When `eval/evals/<slug>/results.json` or `probe.py` exists it appends `probe:`. URLs, `pin:`, `entry:`, `license:`, and `notes` stay as written. The eval and integrate driver tickets, and the two lane skills, require `path:`, `probe:`, `make:`, or `receipt:`.

3. **apply_verdict clamp.** Apply walks the stages and writes the highest one whose rules pass, strictly above the current stage and at or below the proposal. Stdout and the ledger say `clamped I3 -> I2` and then the PROMOTE line. Exit 0. A proposal where no higher stage passes still refuses. An excluded slug, or a catalog-fit record that blocks launch, refuses an upward move (including a direct I1 proposal) and does not clamp. A stay or a demote still applies. The refuse ledger is taken from the card before retype and before the receipt link.

4. **Ceiling raise.** The tick runs `catalog_auto_raise.py` before the LANDED apply. `lane_kind` (unchanged) returns `integrate` for an I2 card whose ceiling is I3 or I4 and which has no receipt. `link_main_receipt` still reports a valid on-disk receipt when the card has a hard stop. Stage rules still refuse I3, and the refusal text keeps the `HS-*` id. A `receipt:` item that is already present and valid is left alone. A bad `receipt:` item is not replaced by the file.

5. **Integrate land.** After a fast-forward, apply runs when `VERDICT.json`, the stage card, and either `receipt.json` or `run-on-main.sh` exist. The driver commits allowlisted dirt (the receipt, the `receipt:` item, the stage write) and pushes that commit before it writes `LANDED_<slug>`. It writes the marker under the lane mark dir and, when `DOLIOS_LOOP_STATE` is set, under `$DOLIOS_LOOP_STATE/integrate/`. `test_select` matches `probe.py` and `run-on-main.sh` by full path or by basename, the same way main `55fdc72f` does. `VERDICT.json` and `receipt.json` stay full-path only. A receipt whose `outcome` is not `ok` or `pass` is `receipt-malformed` and does not promote.

6. **Dirty worktree after grok.** Before parking, both drivers call `lane_path_guard.py --commit-allowlist`. Status is `git status --porcelain=v1 -z`. Expected paths (`eval/evals/<slug>/**`, `eval/integrate/<slug>/**`, `data/stages/<slug>.json`, the smoke example globs) are committed as `lane: commit verdict artifacts`. A rename or copy parks unless both the source and the destination are allowlisted. A symlink, or an executable-bit or type change on an allowlisted file, parks and commits nothing. `tmp/` scratch is ignored. Any other dirt, including `scripts/` and `dolioslib/`, parks `dirty worktree after grok` and commits nothing. `catalog_park_retry.py` treats `dirty worktree after grok`, `worktree path exists`, and `branch-exists` as retryable when the leftover is allowlist-clean: it commits that dirt, removes the worktree, and keeps the branch. Unexpected dirt stays `not-retryable`. `DOLIOS_MAIN_GREEN` still short-circuits the GitHub check.

7. **Weekly I3 recheck.** On by default. Opt out with `DOLIOS_I3_RECHECK` set to `0`, `false`, `no`, or `off` (case and surrounding space ignored; unset and empty stay on). `scripts/catalog_i3_recheck.py` reads `data/i3-health-checks.json` and writes `$DOLIOS_LOOP_STATE/i3-recheck.json`. The tick copies that file to `data/i3-recheck.json`. The week id is America/Los_Angeles `%G-W%V`. Passing tools print exactly `skipped week` for the rest of that week unless `--force` or `DOLIOS_I3_RECHECK_FORCE=1` (exact `1`). A flagged or demoted tool is due again after 24 hours, not on the next hourly tick. The first definite failure prints `flag <slug> failing 1/2` and leaves the card at I3. The second consecutive definite failure demotes I3 to I2, sets `recheck_failed`, and sets `demoted_by_recheck`. A later pass resets the count and re-promotes only a card this recheck demoted. A dependency outage (cage down, container not running, timeout, docker CLI error, lock held, cage check off) is `flag` and does not count toward the two failures. A missing main-run receipt does not demote: a passing probe prints `working; no main-run receipt`. skill-up has no command and stays I3, flagged `no probe: ...`. A live `.pid` skips the slug for that tick only and does not stamp the week. A mass of definite failures across the whole I3 population is an environment outage (no strike, no demote). Two outage runs print a persistent-mass-outage alert. `i3_recheck.outage` counts the rows held this run. A forced failure inside 24 hours of the last counted strike does not add a strike. The tick stores the counts and lines on `loop.latest.json` as `i3_recheck`. A demote does not launch an integrate lane in that tick or the next. The skip reason is `demoted-by-recheck` until a later passing recheck, or until `$STATE/relaunch/<slug>` exists. `ops/systemd/catalog-i3-recheck.service` and `.timer` are deprecated and not installed. The tick owns the schedule.

8. **Cage health.** On by default. Opt out with `DOLIOS_CAGE_CHECK` set to `0`, `false`, `no`, or `off`. Offline ticks do not call docker, and that opt-out also stops every docker call from the recheck (cage rows are flagged `cage check off` and are not probed). `scripts/cage_health.py` uses `DOLIOS_DOCKER_BIN` or `docker`. It reports `docker-cli error`, `agent-cage-agent not running`, `agent-cage-mcp-host not running`, `agent-cage-proxy not running`, `agent-cage-proxy has no agent-cage_external network`, and `agent-cage-proxy upstream unreachable` (stdout contains `Network is unreachable` or `502`). A row whose probe touches docker or the cage is a cage row even when the registry says `cage: false`. A missing docker CLI parks those rows (`cage-down:<why>`, needs-mark kind `cage-down`, no sticky `.parked` file). Auto-recover is on when the tick passes `$STATE`. Opt out with `DOLIOS_CAGE_AUTO_RECOVER` set to `0`, `false`, `no`, or `off`. It runs `docker start` only for `agent-cage-agent` and `agent-cage-mcp-host`, once per 6 hours (`RECOVER_WINDOW_S`), stamp `$STATE/cage-auto-recover.stamp`. The stamp is written and verified before `docker start`, and only when one of those two containers is not running. A missing stamp is due. A directory, an unreadable stamp, a future-dated stamp, or a stamp that cannot be written starts nothing and the reason says `auto-recover stamp invalid`. A cage_health crash, a nonzero exit other than a normal down report, or an empty reason fails closed: the tick treats the cage as down (`cage health failed`) and launches no cage lanes. The proxy egress check is a read-only `docker exec` of wget or curl to `example.com` as the default user (no `-u`). A success is cached for one hour in `$STATE/cage-proxy-egress.stamp`. A bad stamp is not a cache, and a failure is never cached. The proxy, dns, and every other container are never started. Proxy network loss is detect-only and the reason includes `docker network connect agent-cage_external agent-cage-proxy`. Ordinary eval and integrate lanes still use rootless podman through `lane_cage.py`. `restart: unless-stopped` is set on `agent` and `mcp-host` in `harness/agent-cage/overlays/grok/docker-compose.override.yaml` and `harness/agent-cage/overlays/local-ollama/docker-compose.local-ollama.yaml`.

9. **commit_generated.** `path_allowed` gained `data/i3-recheck.json` only. Stage cards were already allowed.

10. **Same tick.** A slug whose launch-check says `launch` launches even when needs-mark lists it. A park-retry `retry` line this tick does not turn a failed launch-check into `needs-mark`. `DOLIOS_MAIN_GREEN` is unchanged. A recheck demote in this tick does not launch integrate. Cage-down does not launch cage lanes.

## Recheck is read-only

- Published fields are codes only. `data/i3-recheck.json`, card `recheck_failed`, ledger detail, and receipt `detail` store a `REASON_CODES` value plus status, failure class, counts, week, timestamps, failures, and `demoted_by_recheck`. No probe stdout, stderr, or exception text. The log line prints the code.
- Raw output is local only. `$STATE/i3-recheck/<slug>.last.txt` is redacted, truncated to 2000 bytes, and mode 0600. Redaction covers `sk-`, `ghp_`, `xai-`, `Bearer`, long base64 or hex, key/token/secret/password assignments, credential URLs, `/home/<user>` collapsed to `~`, and PEM blocks.
- Deny list. `cat` is refused. `test` and `ls` are allowed only under `/usr/bin`, `/usr/local/bin`, and `/opt`. Refused: `~/.ssh`, `~/.config`, `~/.grok`, `~/.aws`, `~/.gnupg`, `~/.agentcage`, a path component `.env` or matching token, secret, credential, or password, `*.pem`, `*.key`, `id_rsa*`, `/proc/*/environ`, `/proc/self`, `/var/lib/docker`, `/etc/shadow`, and `/root`. `docker inspect` needs exactly one of `{{.State.Status}}`, `{{.State.Running}}`, `{{.State.Health.Status}}`. Env, Config, Mounts, NetworkSettings, HostConfig, json, a bare `.`, range/with, and inspect with no `--format` are refused.
- Exact binary. `docker`, `python3`, `python`, and `systemctl` must resolve through PATH to a real file under `/usr/bin`, `/usr/local/bin`, `/bin`, or the directory of `sys.executable`. Symlinks are resolved. Relative paths and anything that resolves under `/tmp`, `$HOME`, or this repo are refused, except that interpreter directory. `DOLIOS_I3_TRUSTED_BIN_DIRS` is read only when `DOLIOS_TEST=1`. Nothing in the repo widens the set.
- Whole-population breaker. P is every I3 card. T is `max(5, ceil(P/3))`. An outage is definite failures this run, plus earlier rows still failing (strike 24h to 48h old), at least T, or at least 5 rows this run sharing one failure class that is not per-tool. No strike and no demote. A sane, not-forced retry of the same failure at least 24h later strikes and can demote. If `python3` and (`git` or `docker`) do not resolve in a trusted directory, or HOME is not a directory, the run is `flag-outage-env` and records no strikes. Two outage runs print `ALERT i3-recheck persistent-mass-outage runs=N` and set `alert` to `alert-persistent-mass-outage`.
- Command shapes. `python3` or `python` may run only `scripts/i3_probes.py` or `bootstrap/grok-cli/scripts/verify_skills.py`. `docker` top-level is `inspect`, `ps`, `version`, or `exec`. `docker exec` is one of `command -v BIN`, `BIN --version`, `BIN -V`, `test -e|-f|-d PATH`, or `ls` of an allowed root. No shell, no `-u`/`--user`, no `-e`/`--env`, no `-w`, no `-i`/`-t`, no `--privileged`. `systemctl --user` may `is-active` or `is-enabled`. Default deny.
- Forced run. `--force` or `DOLIOS_I3_RECHECK_FORCE=1` still probes. A failure within 24 hours of the last counted strike is `flag-backoff` and does not add a strike. The first failure, with no prior strike, still counts. A pass resets the count and clears `last_strike`.
- Proxy egress cache. A successful egress exec into `agent-cage-proxy` is cached for one hour in `$STATE/cage-proxy-egress.stamp` (`ok`). Wrong text, a future mtime, a directory, a symlink, or an unreadable stamp is not a cache, so the check runs. A failure is never written. No state dir means the check always runs.
- Flag versus demote. A definite local fact (binary missing, file missing, wrong version, mismatch, not json) counts as a strike. Cage down, a container that is not running, a localhost gateway that does not answer, a timeout, a docker CLI error, a held local-model lock, and cage check off are outages: flag, never demote, and they do not add a strike or clear one.
- Two strikes. The first definite failure is `flag-failing-1of2` and the card stays I3. The second, on a later run at least 24 hours later, is `demote-2of2`. A pass resets the count, so the next failure is 1/2 again.
- 24 hour backoff. A flagged or demoted slug is not probed again on the next hourly tick. A passing tool stays on the weekly gate. A live-pid skip does not stamp the week, so the next tick evaluates that slug again.
- Outputs. The tick copies `$STATE/i3-recheck.json` to `data/i3-recheck.json`. Nothing is written under `pipelines/smoke/`.
- Process group. Each probe starts in its own session. On timeout the runner SIGTERMs, then SIGKILLs, that process group and reaps it.
- Probes. litellm is `docker inspect` of the already-running container (`DOLIOS_LITELLM_CONTAINER`, default `litellm`) plus a loopback GET (`DOLIOS_LITELLM_URL`, default `http://127.0.0.1:4000/health/liveliness`). No model call and no start. repowise and codebase-memory-mcp inspect `agent-cage-agent` (`DOLIOS_CAGE_AGENT`) and `docker exec` `<bin> --version` as the default user. write-guard-mcp inspects that container and checks `harness/write-guard-mcp/pyproject.toml` (`DOLIOS_WRITE_GUARD_FILE`) on the host. A row with no honest read-only probe is `{"none": "flag: no read-only probe: <why>"}` and stays a flag.
- Lock. When `DOLIOS_MODEL_LOCK` is set and that lock is held, litellm, ollama, and llama-cpp-ngram-mod are flagged `flag-outage-lock` and are not spawned. The recheck does not take the lock and does not run `make`.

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

`tests/test_catalog_i1_path.py` covers: legacy evq launch and the distinct skip reasons; integrate slot reserve under a trial backlog and under a daily cap of 19; arize-shape refuse, clamp to I2, then integrate lane to I3 with a stub receipt; the tick itself re-applying that refused verdict and launching the lane on the next tick; I3 still refused without a receipt; allowlisted dirt committed and unexpected dirt parked and not retried; park-retry on the two dirt shapes and on `worktree path exists`; two-strike demote, 24 hour backoff, same-week re-promote, `no probe` flag, `working; no main-run receipt`, and cage-down flag; a demote that does not launch integrate; a directory stamp and a crashing cage check that start nothing; fake docker allowlist, 6 hour stamp fail-closed, opt-out spellings, and proxy without `agent-cage_external`. `tests/test_i3_recheck_guards.py` loads the real registry, refuses a mutating row without running it, kills a probe process group, keeps probe scratch out of the worktree, and flags a held lock and cage check off. Phase 6 verification is the `python3 -m unittest` list in that section.

## Known cause

A docker daemon restart left containers whose restart policy was `no` stopped, including `agent-cage-mcp-host`. The proxy lost its `agent-cage_external` attachment because host port `127.0.0.1:9090` was already bound. Egress then failed with `Network is unreachable` or HTTP 502. The health check detects that. The compose fix for the port bind lives outside this repo (live compose is under `~/.agentcage`).

## Follow-ups

- Reattach the proxy to `agent-cage_external` with a compose change outside this repo. This tree only detects the loss. Until that lands, the tick may `docker start` a stopped `agent-cage-mcp-host` at most once per 6 hours. It does not start the proxy.
- The `mcp-host` restart key merges into the base service. Compose-up fails if that base service is absent.
- A live tick with the cage up runs the read-only registry probes (`python3 scripts/i3_probes.py <slug>`, plus `bootstrap/grok-cli/scripts/verify_skills.py` for grok-cli-bootstrap). It does not run `make smoke-*`. A missing binary is a strike. A dead container or a gateway that is down is an outage flag. skill-up stays `no probe`. Do not enable the deprecated `ops/systemd/catalog-i3-recheck.timer`.
- `docs/ops/INTEGRATE.md` still says the integrate process does not demote. Demotion is the recheck driver, a separate command.

## Enabled at land

On by default in the tick. No `~/.config/dolios/loop.env` edit is required. `ops/systemd/dolios-catalog-loop.service` still loads that file when it exists.

- Weekly I3 recheck. Opt out with `DOLIOS_I3_RECHECK` set to `0`, `false`, `no`, or `off`. Passing tools skip for the America/Los_Angeles week. A flagged or demoted tool waits 24 hours. Two consecutive definite failures demote. An outage does not.
- Cage check. Opt out with `DOLIOS_CAGE_CHECK` set to `0`, `false`, `no`, or `off`. That also skips docker inside the recheck. A missing docker CLI reports `docker-cli error` and parks cage rows (registry `cage: true`, or a probe that touches docker).
- Auto-recover. Opt out with `DOLIOS_CAGE_AUTO_RECOVER` set to `0`, `false`, `no`, or `off`. `docker start` runs only for `agent-cage-agent` and `agent-cage-mcp-host`, at most once per 6 hours, and only after the stamp is written. The proxy is never started. Its lost network stays detect-only, and the reason includes `docker network connect agent-cage_external agent-cage-proxy`. The egress exec stays a default-user wget/curl to example.com. A success is cached for one hour. A failure is not cached.

`ops/systemd/catalog-i3-recheck.service` and `.timer` are deprecated. The tick owns the week stamp, so the timer is unnecessary. Leave them uninstalled.

Optional opt-out block. Leave these commented to keep the defaults:

```
# DOLIOS_CAGE_CHECK=0
# DOLIOS_I3_RECHECK=0
# DOLIOS_CAGE_AUTO_RECOVER=0
```

## Post-land proof plan (arize-phoenix)

The hourly user timer `dolios-catalog-loop.timer` fetches origin and runs the tick on origin/main (or `DOLIOS_LOOP_REF` when that pin is already on origin/main). The worktree is `${DOLIOS_LOOP_WT:-$HOME/.cache/dolios/tmp/loop/wt}` when the service starts from `$HOME`. Status is `$DOLIOS_LOOP_STATE/loop.latest.json` (default `$HOME/.cache/dolios/tmp/loop/loop.latest.json`) and `pipelines/catalog/loop.latest.json` in that worktree.

1. Confirm the land commit is what the loop will run: `git -C "$DOLIOS_LOOP_REPO" fetch origin && git -C "$DOLIOS_LOOP_REPO" rev-parse origin/main`. Expected: the pinned SHA.
2. Wait for the next hourly tick, or run one: `systemctl --user start dolios-catalog-loop.service`.
3. Read the tick: `python3 -c 'import json; d=json.load(open("/path/to/loop.latest.json")); print(d["status"]); print("applied", d["applied"]); print("launched", d["launched"]); print("skip", d["skip_reasons"]); print("retry", d.get("rule_retry")); print("i3", d["i3_recheck"])'`. There is no `clamped` array. A clamp is `rule_retry` containing `promote arize-phoenix` while the card's `integration_stage` is `I2` and the verdict still proposes I3.
4. Expected within that tick: `data/stages/arize-phoenix.json` moves I1 to I2 and `applied` contains `arize-phoenix`. `hold arize-phoenix main-not-green` means eval-structural has not passed on that SHA, so the retry waits.
5. The launch reads the card again after the clamp. With a free running slot, this same tick's `launched` contains `arize-phoenix` (unit `dolios-lane-integrate-arize-phoenix`). One running slot and one daily slot stay reserved for that integrate lane. If `started_today` is already 20, `launched` stays empty and the next tick with a free slot launches it.
6. The lane commits I3, `receipt:eval/integrate/arize-phoenix/receipt.json`, and writes `LANDED_arize-phoenix` under `$DOLIOS_LOOP_STATE/integrate/` and `tmp/integrate/` in the worktree. `pipelines/catalog/counts.latest.json` (or `dashboard.latest.md`) shows arize-phoenix at I3. `i3_recheck` on the weekly run has `working`, `flagged`, `demoted`, `outage`, `total`, and one line per I3 card.

Rollback: put `DOLIOS_I3_RECHECK=0` and `DOLIOS_CAGE_CHECK=0` in `~/.config/dolios/loop.env`, and `git revert` the land commit. A recheck demote is undone by a later passing recheck (24 hours after the demote, or `--force`). It does not need a hand edit of the card. `$STATE/relaunch/<slug>` allows an integrate launch before that pass.

## Limits

- Cage-down, a timeout, a docker CLI error, a held model lock, and a dead localhost gateway flag an I3 card. They do not demote it.
- A definite probe failure flags on the first run (`failing 1/2`) and demotes on the second consecutive run.
- A missing main-run receipt does not demote. A passing probe stays I3 with `working; no main-run receipt`.
- skill-up has no host probe. It stays I3 and is flagged `no probe: catch-up report and entry only, no host binary or service`. No main-run receipt is invented.
- The recheck report lives in the loop state dir. The tick copies it to `data/i3-recheck.json`. A tick with `DOLIOS_LOOP_NO_PUSH=1` does not push it.
- A card with `demoted_by_recheck` or a nonempty `recheck_failed` does not auto-launch an integrate lane.

## Phase 6

Reviewed pin `16767209` failed the T3 review. This batch is the fix. No stage card under `data/stages/` was edited by hand.

What changed:

- I3 probes are read-only. See "Recheck is read-only".
- A recheck demote does not start an integrate lane in the same tick or the next.
- Cage auto-recover fails closed, and a cage_health crash is cage-down.
- `scripts/test_select.py` again selects `probe.py` and `run-on-main.sh` the way main `55fdc72f` does.
- Receipt `outcome: fail` does not promote. The smoke allowlist accepts `smoke_<slug>.py` and `smoke_<slug>_<digits>.py` (`smoke_foo_2.py`, `smoke_foo_20261206.py`). `smoke_foo_2bar.py`, `smoke_foo_bar.py`, `smoke_foo_.py`, and `smoke_foo_2_3.py` do not match slug `foo`.
- The review-ci parity test uses a unique temp directory.

How to verify, offline, no docker, no network, no model call:

```bash
python3 -m unittest \
  tests.test_catalog_i1_path tests.test_catalog_loop_tick \
  tests.test_eval_lane tests.test_integrate_lane_land \
  tests.test_catalog_park_retry tests.test_integrate_sandlock_lane_hook \
  tests.test_lane_git_env tests.test_test_select \
  tests.test_dolios_build_local_review_ci tests.test_i3_recheck_guards \
  tests.test_catalog_apply_verdict_receipt tests.test_lane_confinement
```

`test_select --paths`, the way a lane invokes it, matched main `55fdc72f` on the same tree. `eval/integrate/hiroute/run-on-main.sh` selects 60 modules. `eval/evals/arize-phoenix/probe.py` selects 44. Both lists are identical to main's copy of `scripts/test_select.py`.

Left:

- Reattach `agent-cage-proxy` to `agent-cage_external` outside this repo. This tree only detects the loss.
- Leave `ops/systemd/catalog-i3-recheck.timer` uninstalled.
- A host with no container named `litellm` flags that row as an outage until `DOLIOS_LITELLM_CONTAINER` and `DOLIOS_LITELLM_URL` name the already-running gateway. That flag does not demote.
- This worktree does not push.

## Handoff (2026-12-06)

Landed on main by fast-forward from `bot/loop-i1-path`: `9dbcfdedf3f6a1645188e0549a5fff183b91386a` (main was `55fdc72f`; no rebase, no force). Both T3 verdicts passed at that SHA: Reviewer 01:56 AM PT, Tester 02:03 AM PT. Full pregate PASS (7 pass, 1 skip), G0 run 47632208705 green.

State at land:

- The loop service has no `DOLIOS_LOOP_REF` pin. Each hourly tick runs `git fetch`, then `loop_worktree.sh` resets its detached worktree to `origin/main`. The new code runs on the first tick after land. No sync step to run by hand.
- Recheck, cage check and cage auto-recover are on by default. Opt-outs: `DOLIOS_I3_RECHECK=0`, `DOLIOS_CAGE_CHECK=0`, `DOLIOS_CAGE_AUTO_RECOVER=0` (also `false`, `no`, `off`).
- `ops/systemd/catalog-i3-recheck.timer` stays uninstalled. The tick owns the schedule.
- Live recheck counts and the arize-phoenix proof status go in "Live results" below once the first tick on this code has run. Until that section exists, the first live tick has not run yet.

Phase 7 is `bot/i3-followups`, based on `origin/main` `eef0e0cb` (which contains `9dbcfded`). Not pushed. No `data/stages/*.json` card was edited by hand.

- Recheck: mass-failure breaker, forced run does not add a strike inside 24h, explicit read-only `docker exec` argv, pass clears strikes, docker-touching rows are cage rows.
- Lanes: NUL `commit_allowlist` (both rename paths, no symlink, no mode change), digits-only smoke suffix, integrate skips a live eval pid, catalog-fit and excluded slugs do not clamp upward, typed evidence stays inside its prefix, a bad `receipt:` item is not replaced by the on-disk file, proxy egress success cached for one hour.
- The first live tick on this code has not run. Leave `ops/systemd/catalog-i3-recheck.timer` uninstalled.

How to verify, offline, no docker, no network, no model call:

```bash
python3 -m unittest \
  tests.test_catalog_i1_path tests.test_catalog_loop_tick \
  tests.test_i3_recheck_guards tests.test_eval_lane \
  tests.test_integrate_lane_land tests.test_catalog_park_retry \
  tests.test_integrate_sandlock_lane_hook tests.test_lane_git_env \
  tests.test_test_select tests.test_dolios_build_local_review_ci \
  tests.test_supersede_recheck_lane tests.test_lane_confinement \
  tests.test_catalog_apply_verdict_receipt
```

Mutation evidence (each guard broken alone, named test fails; Reviewer got 17/26 and Tester 12/14 on their own sets):

| Guard | Mutation | Failing test |
| --- | --- | --- |
| allowlist refusal | `command_refusal` returns None | `test_mutating_row_is_refused_and_not_executed` |
| 2-strike demote | `STRIKE_LIMIT = 1` | `test_same_week_recovery_promotes_without_force` |
| outage is not a strike | timeout classed as definite | `test_outage_does_not_count_as_a_strike` |
| 24h backoff | `BACKOFF_S = 0` | `test_fail_demotes_pass_repromotes_and_a_missing_receipt_is_flagged` |
| process-group kill | plain kill, no group | `test_timeout_kills_the_child_process_group` |
| docker rows are cage rows | `row_is_cage` returns False | `test_real_registry_is_allowlisted_and_docker_rows_are_cage` |
| demoted-by-recheck skip | check disabled | `test_demoted_by_recheck_launches_no_integrate_lane` |
| stamp checked before start | start even when stamp blocks | `test_stamp_fails_closed_for_future_window_stat_and_directory` |
| stamp: future / 6h window / stat error | each reverted | same stamp test |
| cage_health crash is cage-down | nonzero not fail-closed | `test_cage_health_crash_fails_closed_and_blocks_cage_lanes` |
| `DOLIOS_CAGE_CHECK=0` skips docker | `check_off` false | `test_cage_check_off_does_not_call_docker` |
| receipt `outcome: fail` | check removed | `test_refusals_keep_bytes_and_valid_receipt_can_reach_i3` |
| smoke slug boundary | any suffix matches | `test_smoke_glob_stops_at_the_slug_boundary` |
| test_select basename | probe.py / run-on-main.sh generic | `test_edited_probe_py_selects_the_same_modules_main_would` |

## Follow-ups

Done on `bot/i3-followups-2` (base `25373ef1`, which contains the landed I1 to I3 path and the Phase 7 guards):

- Published recheck fields are reason codes. Raw probe output stays under the state dir, redacted and truncated.
- `cat` is refused. Secret paths and unsafe `docker inspect` templates are refused.
- The probe binary must be the resolved `docker`, `python3`, `python`, or `systemctl` in a trusted directory.
- The breaker counts every I3 card. A sane same-class retry can demote. Two outage runs print `ALERT i3-recheck persistent-mass-outage`.
- The smoke suffix accepts ASCII digits only.
- A live-pid skip does not stamp the week.
- An allowlisted delete or in-allowlist rename commits. A new executable is parked. A `scripts/` symlink is parked.
- A lane pid matches on start time. A bare pid needs a lane cmdline. A reused pid does not block.
- Each bad egress stamp (wrong text, future date, directory, symlink, unreadable) runs the check.
- `data/i3-recheck.json` is rebuilt, never copied. `scripts/i3_report_schema.py publish` opens the state report `O_NOFOLLOW` and checks the fd (regular, one link, ours, 8 MB cap), parses it, and rebuilds it from a strict schema: known keys, slugs that are cards, reason and failure codes from the closed sets, an int exit, timestamps that parse, and `receipt.command` only when it is that slug's registry argv. Other keys and free text are dropped. A report with no valid week or results is refused whole. The write goes to an `O_EXCL|O_NOFOLLOW` random temp file, then a rename. A refusal names the path on stderr and publishes nothing.
- The rebuild also bounds numbers (`exit` -255..255, counters at 1000), takes ASCII digits only, and falls back to the row's reason when a receipt code is not a known code. `_prior` reads the state report through the same `O_NOFOLLOW` read.
- The recheck's own `_write_json` uses a random `O_EXCL|O_NOFOLLOW` temp name, fsync and rename. The spill refuses a symlinked state dir or `i3-recheck` dir, and a replaced planted link prints `ALERT i3-recheck spill-link-replaced`.
- Redaction also covers JSON-quoted keys, underscore labels, `private_key`, quoted multi-word values and escaped quotes.
- A stray or unsafe generated path fails the tick with the path in the message (`stray generated paths: <path>`).
- With no `timeout` binary, `cage_health_run` returns 124 and the cage counts as down. The status line says `cage health failed: timeout command missing`.
- Real tick tests plant a linked `data/model-prices.json` and a regular, hardlinked, symlinked or FIFO state report with a secret or free text. They assert on the commit step's printed path list, because `DOLIOS_LOOP_NO_PUSH=1` makes a "no commit" check empty. Each was shown to fail when its guard is removed.
- A bad receipt with `risk_class: none` is not replaced from disk. A path outside the typed-evidence roots stays untyped.

Remains, operator only:

- Reattach `agent-cage-proxy` to `agent-cage_external` (`docker network connect agent-cage_external agent-cage-proxy`). Outside this repo. It needs the operator's go.
- This worktree does not push. Leave `ops/systemd/catalog-i3-recheck.timer` uninstalled.
- `data/i3-recheck.json` on main still has older free-text reasons. The next tick rewrites it. Do not hand-edit it.

## Integrate land: card rebuild (2026-12-06)

- Cause: arize-phoenix lane commit a69e9b23 and the 04:02 tick 981f1f76 each appended a `promotion_history` row at the same spot in `data/stages/arize-phoenix.json`. `git rebase origin/main` conflicted and the lane parked "land failed" at 04:16.
- Main never went back to I1. `origin/main` has kept arize-phoenix at I2 since e3387354 (03:02). The I1 card is in the stale detached loop root checkout (0ff0bade), which the loop does not use.
- Park was invisible: the lane wrote it under `<loop wt>/tmp/integrate`, while park-retry reads `$STATE/integrate`. The stale lane marker would have made every relaunch exit 2.
- Fix: `land()` rebuilds on fresh main. It takes the lane's non-card paths from the lane commit, drops the lane's card text, and re-runs `catalog_apply_verdict` on main's current card. One automatic retry follows a land failure. "land failed" is mirrored to `$STATE/integrate`, and a relaunch after park-retry archives the lane's own stale park and marker.
- Apply is monotonic: a verdict below the card's stage keeps the stage (`kept ...: apply never lowers a stage`), and `apply_stage` returns `would-lower`. Only the I3 recheck demotes.
- Tests: `tests/test_integrate_land_card_conflict.py` (real lane, bare remote, real apply).

## Main check writes the I3 receipt (2026-12-06)

- Gap: a clean land still stayed at I2 when the lane wrote a card-only receipt (`main_sha: not-a-main-run`), as for every tool pinned to a version.
- The lane no longer lands its own `eval/integrate/<slug>/receipt.json`; it is dropped before the land (main's copy, if any, is kept).
- After the land, `eval/integrate/<slug>/run-on-main.sh` runs in the cage as before. Without one, `scripts/integrate_main_check.py` runs the registry check at the landed SHA: `data/main-checks.json` first, then `scripts/i3_probes.py`. Scrubbed env and temp HOME, as in the I3 recheck. Scripts under `eval/integrate/` are refused.
- Pass: a `pipeline` receipt with `main_sha` = the landed commit, then the normal apply lifts I2 to I3. Fail: no receipt, stage stays, `<slug>.main-check-failed` records the coded reason once. No check: `<slug>.needs-main-check`, stage stays. Both flags are mirrored to `$STATE/integrate`.
- arize-phoenix: registry entry runs `scripts/main_checks/arize-phoenix.py` (trusted copy of the span_roundtrip probe) and passes only on `{"ok": true, "value": 1}`. See fix-3 below.
- A later-day retry removes a clean leftover worktree from the old date-suffixed branch (the branch ref stays). A dirty one still parks.

## Main check trust (fix-3, 2026-12-06)

- Trusted code only: `scripts/main_checks/<slug>.py`, pinned by `sha256` in `data/main-checks.json`. `lane_path_guard` parks every lane kind on `scripts/`, `data/main-checks.json`, and any non-canonical path (`eval//integrate`, `./`, `..`, absolute). The `i3_probes` fallback is gone.
- The runner takes the exact path string (no normalising), refuses a symlink in any component, and refuses a hash mismatch or a missing pin. It reads the script once through an `O_NOFOLLOW` fd (regular, one link, 1 MB cap), hashes those bytes and feeds exactly those bytes to the sandboxed python on stdin (`__file__` is the trusted path). A hardlinked script is refused.
- Sandbox: bwrap binds only `/usr`, `/bin` `/sbin` `/lib*`, a short `/etc` list (loader, ssl/certs, hosts, nsswitch, passwd, group, resolv.conf, localtime), the repo, the tool cache and the venv, all read-only. No `/home`, `/root`, `/var`, `/opt`, `/run`, and no `$HOME` wherever it lives. tmpfs `/tmp` is HOME. `/run`, `/var/tmp` (and `/var/run` -> `/run`) are empty tmpfs, so no host unix socket (docker.sock, `/run/user`, `/var/tmp`) is reachable; abstract sockets stay behind the unshared netns. Venv interpreter bases under `/home` or `/root` are bound only when they are a single uv python install dir (`.../uv/python/cpython-*`), never a home or `~/.local`. Clean env, new session. No working bwrap: fail closed (`sandbox-unavailable`). A timeout kills the process group (no survivors).
- Network: none by default. `"net": "loopback", "ports": [..]` (1-8 ints) runs bwrap inside `pasta -T <port>...` with no outside interface, UDP or ICMP: only the declared host loopback ports answer; other ports and outside addresses do not. Any other net spec is refused (`check-net-spec-refused`); no pasta fails closed. arize-phoenix declares port 6006.
- Pass rule: registry `pass` fields match with exact type; default is `outcome == "pass"` exactly.
- Receipt bound to the land: `main_sha` = landed SHA and `land_nonce` = the lane's per-run nonce; apply runs with `--bind-land SHA:NONCE`. The land commit removes any receipt on main, so a failed or missing check leaves none. The rebuilt commit (main moved mid-lane) also drops a receipt that is not this land's. `land-nonces` appends refuse a link or a hardlinked file.
- Recorded nonces: a passing lane check or recheck appends `<slug> <nonce>` to `$STATE/integrate/land-nonces` (no-follow append). The tick's apply paths (verdict apply and `--retry-refused`) run with `DOLIOS_APPLY_NONCES` and honor an integrate receipt only when its `land_nonce` is recorded there (`receipt-not-a-recorded-land`).
- `run-on-main.sh` is a protected path for every lane kind (add, edit, rename or delete parks: `run-on-main.sh is trusted`); only a human commit adds one. It runs only when byte-identical to pre-lane origin/main. Its receipt must name the landed SHA, then gets the nonce.
- No main check runs in the lane worktree (Reviewer B1 at `b8b53fc2`: an ignored, unchecked-hash `.pyc` in the lane worktree forged I3 through the check's `sys.path` import). Both checks run on the *check tree*: the landed SHA's tree with PRE_MAIN's copy of every lane-editable path (the `lane_path_guard` integrate globs: `eval/integrate/<slug>/**`, `data/stages/<slug>.json`, `smoke_<slug>*.py`; lane-added ones dropped), built in a throwaway index (`integrate_main_check.py --print-tree`). Every other path is identical to main by the path guard, so this is the landed code with nothing the lane wrote.
  - Registry check: `git archive` of the check tree into a private 0700 temp dir (`$TMPDIR/dolios-mc-<slug>-<root hash>.*`), `--root` is that export, removed after. Tracked content only; any `__pycache__`/`.pyc`/`.pyo` is stripped before the run. The sandbox python runs with `-B`, `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX=/tmp/pycache` (tmpfs), so a `__pycache__` pyc is never read even if one were there.
  - run-on-main.sh: a throwaway detached worktree at the landed SHA (`git worktree add --detach`, hooks off) whose files are reset to the check tree (HEAD stays the landed SHA, so the scripts' `git rev-parse HEAD` / `merge-base` checks still work). A fresh checkout has no ignored or untracked file; bytecode is stripped anyway. The receipt is copied out to the lane worktree only on success.
  - Cleanup: right after the run and on any exit (EXIT trap). A SIGKILL leaves only a temp dir and a prunable worktree entry; the next lane for that root and slug sweeps them (it holds the slug's dispatch marker) and runs `git worktree prune`. The lane worktree is never switched, stashed or reset, so the old T1 stash/read-tree/restore and `.rom-aside` are gone (Tester #2/#3, Reviewer FU2, W02).
  - Design: arize-phoenix's check already confirms server-side through its own code (pinned): Phoenix GraphQL `getTraceByOtelId` (numSpans 1, root span name, project) and the REST span list (name and `dolios.*` attributes), plus `dolioslib.lane_graph` as a third view; pass needs all three. Residual: it imports `dolioslib.lane_graph` in-process at module load, so main's tracked `dolioslib` code could patch the process; a lane cannot edit `dolioslib/` (path guard), so that is reviewed main code. Next milestone: run the lane_graph read in a subprocess so the check process never imports repo code.
- The landed card is always rebuilt from main's card plus apply, main moved or not (a lane's own card edit never lands).
- Tick: `integrate_main_recheck.py` re-runs `needs-main-check` / `main-check-failed` with 24h backoff, cap 3, an `ALERT main-check ...` line per failure and at the cap. A lane writes `$STATE/integrate/<slug>.main-check-pending` before its land and clears it once the check outcome flag or the `LANDED_` mirror is written; a pending marker older than 2 hours (the lane died between land and check) is re-checked like a flag. The cap is sticky. It clears when the registry `sha256` pin changes (a fixed check gets a fresh 3 tries) or by deleting `$STATE/integrate/<slug>.main-check-{tries,last,capped}`.
- Stale worktree: removed only if not a link, realpath is `<lane root>/wt/<slug>`, git lists it, branch is `bot/integrate-<slug>-<MMDD>`, and no untracked or ignored files. Park-retry looks at `<loop wt>/tmp/integrate/wt` and holds on the same dirt.
- Loop-state mirrors go through `scripts/state_write.py` (no-follow temp + rename).
- CI hides bwrap, so the I3-reaching tests skip there. On a host with bwrap on PATH outside GitHub Actions (nimo, pregate's host-PATH re-run) a broken sandbox fails those tests instead of skipping them.
- FU-NET: closed by the loopback mode above (`tests/test_integrate_main_check_fu.py`).
- pasta runs with `-t none -u none`: no inbound forward, so a listener inside the check is not reachable from the host. A park before the first land clears the pending marker. A park after the first land (main has the land's code, e.g. the receipt land is refused) keeps it, so the tick recheck still runs the check.
- `state_write.py --append` opens with `O_NONBLOCK|O_NOFOLLOW` and then requires a regular single-link file, so a planted FIFO is refused instead of hanging the lane.
- Next milestone (logged, not in this batch):
  - FU1 (done in hardening-2): the sandbox binds only the cache paths the registry entry lists under `"cache"` (arize-phoenix: `tools/phoenix`, `tools/otel`); no list binds nothing; entries that leave the cache (`..`, absolute, symlink out) are refused with `check-cache-spec-refused`. The repo-root bind is not moot but already narrowed: since d9ea8bb3 the bound "root" is the private 0700 `git archive` export (tracked files only, bytecode stripped, and since hardening-2 no lane-editable path at all), never the repo or the lane worktree, and the check needs its own tree.
  - FU4 (still open; not cheap here: the cage runs `lane_cage_entry.sh` by its `$SCRIPT_DIR` path, so a re-exec from a private snapshot needs the cage mounts changed too): per-lane script snapshot. Lanes are detached units and the tick resets the loop worktree, so one lane run can mix old lane logic with new `$SCRIPT_DIR/*.py` helpers (the traced skews fail closed). Fix: at lane start, `git archive` the launch commit's `scripts/` to a private dir and run from there. Stopgap: the tick skips the reset while any `dolios-lane-integrate-*` unit is active.
  - FU6: a real tick test for the integrate LANDED skip and apply wiring. The skip order now has a behavior test (the LANDED loop runs with the real `--at-stage` and a recording `apply_verdict`); a full tick run is still open.
  - arize check: read `dolioslib.lane_graph` in a subprocess (see Design above); `-B` in the sandbox is redundant with the read-only root and the pycache prefix.
  - Track the `test_lane_confinement.test_pack_git_timeout_kills_the_process_group` load flake (G0 shard 2, `b8b53fc2` attempt 1).
  - T3 (done in hardening-2): new job `G0 sandbox (ubuntu-24.04)` in eval-structural.yml installs bubblewrap + passt, lifts the AppArmor userns restriction, and runs the five integrate main-check modules with `DOLIOS_SANDBOX_MUST_RUN=1` (a skip fails the job). Pregate parity: `nobwrap_env` also sets `DOLIOS_TEST_HIDE_SANDBOX=1`, which makes `integrate_main_check.py` report no bwrap/pasta (it uses absolute paths, so hiding PATH did not hide them); the switch can only disable the sandbox, which fails closed. The nimo G0 skip on branch push/dispatch is intended: that job runs only on push to main/master and on the schedule, and only when repo variable `DOLIOS_NIMO_RUNNER` is `true` (workflow header).
  - T6: an I4 verdict on an old I3 card (no recorded nonce) is refused every tick.
  - T7: same as FU4 (mixed helpers mid-lane).
  - FU4/T7 stopgap (hardening-2): `scripts/loop_worktree.sh` skips the reset and clean while an active `dolios-lane-integrate-*` unit has the loop worktree as its working directory (logs `loop worktree reset held: <unit>`); a systemctl that cannot answer keeps the reset. Still open: the full per-lane snapshot (git archive the launch commit's `scripts/` into a private dir at lane start, run lane + helpers from there, and move the cage's `lane_cage_entry.sh` mount to the snapshot path).


## Stale lane worktrees: archive instead of hold (2026-12-06)

- Blocker: a parked lane leaves ignored `dolioslib/__pycache__/` and `tmp/` notes. Park-retry held `dirty-worktree` and the lane's `remove_stale_wt` refused, so arize-phoenix could never relaunch.
- Now (`scripts/stale_wt_archive.py`, used by park-retry and the lane): ignored-only content is archived to `$DOLIOS_LOOP_STATE/integrate/stale-<slug>-<branch>-<epoch>.tar.gz` (0600, no bytecode, manifest with branch and head), then `git worktree remove` without `--force`. The branch ref stays local.
- Still holds: tracked or unignored dirt (`dirty-worktree`), wrong branch/path/link (`stale-worktree-unsafe`), over 2000 files / 8 MiB per file / 32 MiB total by lstat (`stale-worktree-oversize`), a nested `.git` (`stale-worktree-nested-repo`), a hardlink (`stale-worktree-hardlink`), archive errors (`archive-failed`).
- Temp-name write + fsync + hard link to the final name; own temps older than 10 min swept; newest 20 archives per slug kept. Park-retry isolates each slug (`error-<Type>` hold).
- Follow-up: the FU4 loop_worktree reset hold (active lane unit on the loop wt) has no time limit; add one (e.g. hold at most N hours, then ALERT).
- Archive opens are dir-fd-relative with O_NOFOLLOW per component (Reviewer FU8, done). Pregate's host bwrap re-run now also picks modules that use `needs_sandbox` (Reviewer S2).
- Follow-ups from the 0fa43514 review (not done):
  - R-FU2: an ignored file added between the archive step and removal is removed unarchived (git does not refuse on ignored files). Fix: re-list the ignored set right before removal and hold on any change.
  - R-FU3: an assume-unchanged (or skip-worktree) tracked change is classed as ignored-only (pre-existing). Fix: classify with `git ls-files -v` flags or `--no-assume-unchanged` refresh.
  - R-FU4: the T6 refuse-once key ignores the card and land-nonces; R1-R3 untested.
  - R-FU5: E17, E19 and H18 (MUST_RUN) have no killing test.
  - R-FU6: bind only `tools/phoenix/venv` instead of the whole tool dir.
  - R-FU7: the FU4 loop_worktree reset hold covers integrate units only, not eval lanes.
- Registry checks (`data/main-checks.json`) cannot read lane-editable paths (`lane_path_guard.lane_editable_any`, e.g. `eval/integrate/<slug>/`, `eval/evals/<slug>/`): the check tree drops them, so a check that reads them always fails and the card stays at I2 by design. Read trusted inputs only (tool cache binds, main-side code).
