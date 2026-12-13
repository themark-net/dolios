# Pregate (local, free)

Run this before any Tester or Reviewer gate request and attach its summary. It catches the failure classes that cost past gate rounds: unsandboxed tests, red ubuntu CI, test-runner cheats, and orphan processes.

## Rule

1. Run pregate on the exact SHA you will gate (full run, no `--only`).
2. Attach the summary the run prints (`Summary:`). The default folder is `$DOLIOS_TMP/pregate-runs/<run-id>/pregate-summary.md`. `PREGATE_STATE_ROOT` moves that folder.
3. Do not spend Tester/Reviewer turns until overall is PASS, unless you have an explicit waiver for a documented known gap.

## How to run (nimo)

From any dolios worktree that has this script:

```bash
./scripts/pregate.sh                 # full run on HEAD in an isolated worktree
./scripts/pregate.sh 3278cfc         # full run on a SHA or ref
./scripts/pregate.sh --only lint,ci-parity,gate-hash REF   # fast loop (seconds), not for gate attachment
./scripts/pregate.sh --keep-worktree REF                   # keep the run worktree for debugging
./scripts/pregate.sh --in-place      # this checkout; HEAD must equal REF and the tree must be clean
./scripts/pregate.sh --force-suite REF                     # also run the standalone suite check
./scripts/pregate.sh --full REF                            # ignore affected selection; run every tests/test_*.py
./scripts/pregate.sh --base origin/main REF                # base for the committed gate-file diff (default)
```

Environment knobs: `PREGATE_STEP_TIMEOUT` (seconds per check, default 2400), `PREGATE_MAX_ROOT_LEN` (default 60), `PREGATE_KEEP_RUNS` (default 20), and `PREGATE_STATE_ROOT` (default `<git-common-parent>/tmp`).

Limits:

- Several pregates may run on one host. Each run has its own worktree, scratch, owner file, and summary. Names include the pid, so two runs of the same SHA in the same second do not share a path.
- A repo path containing whitespace is refused (exit 2).
- `--base` must resolve (default `origin/main`). An unknown base exits 2 instead of skipping the committed gate-file diff.

## Output

- Run folder (kept after the run): `<state>/pregate-runs/<shortsha>-<UTC stamp>-<pid>/`
  - `pregate-summary.md`: the file to attach. The path is printed as `Summary:` on the last lines of the run
  - `logs/<check>.log`: one log per check; every FAIL line names its log here
  - `receipts/structural.latest.md`, `receipts/golden.latest.md`: G0 receipts (tracked files are never rewritten)
- There is no shared latest-summary pointer. Attach the run-folder copy.
- Exit codes: 0 PASS; 1 FAIL, or no check passed; 2 usage or setup error (unknown check, missing `--only` value, bad ref, unknown `--base`, more than one REF, path too long, whitespace in path, dirty `--in-place`); 130/143 when interrupted by SIGINT/SIGTERM
- Retention: each run keeps the newest 20 run folders (`PREGATE_KEEP_RUNS`) and deletes older ones. Only folders in `<state>/pregate-runs/` whose name matches the run-id pattern are ever removed. A folder whose trailing pid is still a live `pregate.sh`, or that still has a process under it, is kept. Copy a summary elsewhere if it must outlive that.

The work happens in a detached worktree at `<state>/pg/<shortsha>-<HHMMSS>-<7 digit pid>` with scratch, `DOLIOS_STATE_DIR` and `TMPDIR` under `<state>/pgs/` using the same tag. The pid is zero-padded to 7 digits so the path length stays stable. Both are removed on exit unless `--keep-worktree`. Paths stay short because harness2 sandbox sockets must fit sun_path (108 bytes). Pregate refuses to start (exit 2) if either path is over 60 characters (`>`: a path of exactly 60 is allowed). On this host the default scratch path is 60 characters. On SIGINT/SIGTERM it stops only its own child processes, writes a FAIL summary and cleans up. A run killed with SIGKILL leaves a stale worktree, and the next run prunes it once no live process uses it. The per-check watchdog only signals a process that is still a direct child of its pregate, so it never hits a reused PID or a child reparented after a SIGKILL. The orphan check compares processes under this run's root and scratch only.

## Checks

| check | what it covers |
|---|---|
| lint | The CI lint surface (this repo has no ruff job): launcher mode 100755, `py_compile` of board/gui, `bash -n scripts/dolios`, `./dolios help`, `check_no_encoded_payloads`, `smoke_contract_lint`, `catalog_check`, and a workflow image pin (`scripts/check_workflow_image_pin.py`): GitHub-hosted `runs-on` must be `ubuntu-24.04` as a string, a list, or a matrix expression that resolves to that pin. Self-hosted label lists pass. Malformed YAML fails the check. A repeated mapping key fails the check, because the default loader would keep the last value and a later `ubuntu-24.04` could hide `ubuntu-latest`. A missing PyYAML fails the check. `eval-structural.yml` must install the ripgrep package in a run step (`apt-get` or `apt` `install`, package name `ripgrep` on that line) and invoke `rg` (`rg --version` or `command -v rg`). A comment, a step name, or `echo ripgrep` does not count |
| ci-parity | bwrap hidden. A static pin that the two runtime-dir tests pass `auto_unsafe=False` (code only; comments do not count), plus a run of those two tests. Catches the 2fadea1 ubuntu failure in seconds. FAILs if the test file is missing |
| gate-hash | `tests/` and gate files (`conftest.py`, `sitecustomize.py`, `pytest.ini`, ...) in the run tree match HEAD (catches modified, deleted, renamed, staged or untracked cheats with `--in-place`). Also FAILs on any committed add/modify/delete of a strict gate file vs the merge-base with `--base` (needs a reviewer waiver), and lists existing test files changed vs base as a NOTE for the reviewer |
| ubuntu-parity | The selected unittest modules, once, with bwrap hidden: the caller's PATH mirrored minus `bwrap`, with `DOLIOS_STATE_DIR` set as in the ubuntu job. This mirrors the pinned `ubuntu-24.04` image, where bwrap is unusable and bwrap-gated tests skip. Pasta-dependent modules from that selection then run again via `scripts/pregate_pasta_rerun.sh` under the same hidden bwrap (`DOLIOS_TEST_HIDE_SANDBOX=1`, no `DOLIOS_SANDBOX_MUST_RUN`). The selection comes from `scripts/test_select.py` against `--base` (default `origin/main`). Mode `structural` or `none` runs no unittest modules. `--full` forces every `tests/test_*.py`. If the G0 image changes, revisit this check. Any selected test that passes only when bwrap is present fails here, as it would on ubuntu CI |
| eval-structural | The G0 ubuntu job's non-suite steps with the host PATH: `run_structural.py --skip-unittests` (the unittest row is printed `SKIP`, not a silent pass), golden, gab/jev/launch-wizard selftests, catalog_check, toolset matrix/plan, hedge decide, launcher exec, encoded payloads, and the structural checks for the selection. Modules whose source contains `bwrap` then run again with the host PATH, so sandbox tests still execute on nimo. Modules whose source contains `_pasta_usable_or_skip` run again after that (`scripts/pregate_pasta_rerun.sh`). When this process has `NoNewPrivs=1`, that re-run is a transient `systemd-run --user --pipe --collect` unit (no unit file under `~/.config/systemd`) with `DOLIOS_SANDBOX_MUST_RUN=1`, because Ubuntu's pasta AppArmor profile cannot exec from a no_new_privs caller. If the user bus is down, those tests keep the skip-with-reason and the check does not fail for that. A caller without `NoNewPrivs` runs them directly and does not force `MUST_RUN`. That is a subset, not a second full suite |
| suite | Same selected modules with the host PATH. Skipped by default because ubuntu-parity already ran that selection once. Use `--force-suite` or `--only suite` |
| orphans | Runs last. Compares a process snapshot taken before the checks with one taken after. Any new live process of this user whose argv or cwd is under this run's root or scratch FAILs, as do `orphan*.pid` / heartbeat files. Fails closed if `ps` fails. Other worktrees' processes are never matched or signalled |

Sandbox-dependent modules run twice: once under nimo conditions (eval-structural, host PATH, pasta re-run with `DOLIOS_SANDBOX_MUST_RUN=1` and the hide switch forced empty) and once under GHA-runner conditions (ubuntu-parity, bwrap hidden, `DOLIOS_TEST_HIDE_SANDBOX=1`, pasta re-run without `MUST_RUN`). A module that fails only under the second run makes the pregate FAIL.

Every check has a watchdog (`PREGATE_STEP_TIMEOUT`). A hung step, such as an orphan holding the output pipe, is killed and reported as FAIL with its log.

Unittest skip counts depend on the host (bwrap, grok, Ollama, Python version), so compare them only between runs on the same host.

The summary line `selection: mode=... modules=...` is the diff `ubuntu-parity` ran. On a clean PASS, pregate records that result in the test cache (`scripts/test_cache.py`) when the worktree is clean. `affected` and `full` are recorded only when the ubuntu-parity receipt exists and its `rc` is 0, so `--only lint` cannot cache a suite that did not run. A later nimo G0 job with the same tree, config, Python, and host class prints `cache hit <key> from pregate` and skips its suite step. Details and the measured times are in [MODULAR-CI.md](MODULAR-CI.md).

## Past failure types mapped to checks

- Unsandboxed tests and the `--unsafe-no-sandbox` auto-add: ci-parity, ubuntu-parity
- Red ubuntu CI because bwrap is missing: ubuntu-parity (the selected suite without bwrap, then the pasta modules again under that same hide) and ci-parity (fast pin). eval-structural alone does not cover this on a host with bwrap. It re-runs the modules whose source contains `bwrap`, then the pasta-dependent modules, under nimo conditions
- Loopback tests skipped under no_new_privs: eval-structural's pasta re-run. A missing user bus keeps the skip and does not fail the check. A pasta that still cannot exec inside the unit fails the check
- Test-runner cheats (new conftest/sitecustomize, edited or deleted protected tests): gate-hash
- Orphan processes and hangs: orphans, plus the per-check watchdog
- Structural G0 drift: eval-structural, lint

## What pregate does not replace

- Live model eval (`./dolios eval-local-build`)
- Tester/Reviewer judgment, including reading the gate-hash NOTEs about edited tests
- The ubuntu CI run itself: the Python version (3.12 on CI) and missing grok/Ollama are not emulated

## See also

- [MODULAR-CI.md](MODULAR-CI.md)
- a private ops note
- a private ops note
- a private ops note

## Host capabilities and the tool-hidden matrix

`scripts/host_caps.py` tags what this host can do (`bwrap`, `pasta`, `user-bus`, `nnp`) and keeps a host gap from reading as a code failure.

- `python3 scripts/host_caps.py probe` prints the tags as JSON (`--fast` skips the `systemd-run --user` round trip and only checks the bus socket).
- `scripts/run_tests.py` receipts now carry `host_caps` and, per failing module, `host_class`: `host-not-supported` when every failure names a tool this host lacks (for example `pasta cannot exec` on a pasta-less box), otherwise `FAIL`. This is advisory: `rc` and `status` do not change, so the run still fails closed.
- `python3 scripts/host_caps.py matrix --root WT MODULE...` runs the modules under `host`, `env-hide` (`DOLIOS_TEST_HIDE_SANDBOX=1`), `path-hide-bwrap` (PATH mirror without bwrap) and `fs-hide-bwrap` (a bwrap view with `/usr/bin/bwrap` masked; a `systemd-run` shim re-applies the mask inside the user unit). `fs-hide-pasta` is opt-in.
- Row statuses: `PASS`, `FAIL`, `host-not-supported` (the host lacks the tool), `variant-not-supported` (the view lost more than the hidden tool, usually `no_new_privs=1` from bwrap), `variant-unavailable` (no usable bwrap). Only `FAIL` fails the matrix.
- Pregate runs it as the opt-in `tool-hidden` check: `--only tool-hidden REF`, or `PREGATE_TOOL_HIDDEN=1` on a full run. Its rows go to `receipts/tool-hidden.json`.

A `path-hide-bwrap` row that fails while inner caps still show bwrap usable (found by absolute path) is reported `variant-not-supported` with `hide_ineffective`, not FAIL: the failure comes from the PATH change alone. Known limit: PATH hiding misses code that looks bwrap/pasta up by absolute path (`integrate_main_check.BWRAP_PATHS`). The fs view does hide those paths, but it runs with `no_new_privs=1`, which sends `pregate_pasta_rerun.sh` down its MUST_RUN branch. On nimo the pasta-rerun tests at 63c51307 (a real CI failure) and 7f223fc7 (green) both come out `variant-not-supported`, not `FAIL`. Only a real host without bwrap and with `no_new_privs=0` (the GHA ubuntu shard) tells them apart.
