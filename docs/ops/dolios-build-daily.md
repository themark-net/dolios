# Daily command: `./dolios build`

Operator card for one headless build. Default is cloud Grok. Review is on. Nothing is pushed. The structural map is [dolios-build.md](../modules/dolios-build.md).

Daily command:

```bash
./dolios build "<task>"
```

A PASS leaves a branch whose name starts with `cloud/`, one commit, and a receipt. The caller's branch and `git status` stay as they were. The runner does not push and does not open a PR.

Measured verdict, read 2026-11-01T00:08:54Z: GO for this daily command. Line-by-line evidence is VERDICT.md. The six-task bar on the integration tip is 6/6 twice (sixtask-int). The older six-task run was NO-GO because test edits were `tests-tampered` before `--writable-test` (sixtask). Selfhost runner PASS is 14/15 and human accept is 13/15 (selfhost).

## What is not the daily command

`./dolios build --local "<task>"` is the opt-in fallback for when a cloud receipt says `rate-limit`. The flag `--local` is opt-in and not the default. MVP-2 and MVP-3 measured local as NO-GO for the default (cloud 6/6 in 583.6 s; local loop 5/6 gate, 4/6 human accept, 3859.9 s). Cloud numbers are in a private ops note and a private ops note. The MVP-3 local loop wall time is 3859.9 s (a private ops note). A rate limit does not auto-start `--local`. DevBot or Hermes runs the fallback later, under `flock $DOLIOS_TMP/heavy-1030.lock`, only when the lane chooses it.

`./dolios build -p "<prompt>"` stays the jev dogfood wrap (`scripts/dolios_build_p.py`, receipt.jsonl under `pipelines/dogfood/build/`). `-p` remains the jev dogfood wrap. Its exit codes and receipt path do not change. `./dolios build --prompt` and `./dolios build --prompt-file` stay on that same wrap. Any argv that contains `--local` stays on `scripts/dolios_build_local.py`.

## Dispatch

The runner is `scripts/dolios_build_cloud.py`. `scripts/dolios` `cmd_build` sends a task that is not `-p`, `--prompt`, `--prompt-file`, or `--local` to that runner. `./dolios build --help` names the daily command, the `-p` dogfood wrap, `--local` as the opt-in fallback, and `--writable-test`. This card does not change `scripts/dolios`.

The runner does not read `auth.json`. Grok uses the operator login that already exists outside the worktree. Auth failure is whatever grok prints, or a missing grok binary. Tests use a fake grok and do not stat the auth file.

## Flags

| Flag | Meaning |
|------|---------|
| `--repo DIR` | Git repo to build. Default is the repo that contains `./dolios`. The caller checkout is never the worktree. |
| `--base REF` | Base ref. When HEAD matches `origin/main`, that is the default. When they differ, the run exits 2 until you pass `--base origin/main` or `--base HEAD`. When `origin/main` is absent, the default is HEAD. |
| `--test-cmd CMD` | Gate command. Default `python3 -m unittest discover -s tests -t .`. |
| `--retries N` | Extra attempts after the first. Default 2, so 3 attempts total. |
| `--no-review` | One attempt, no review call. Default is review on. |
| `--writable-test PATH` | Protected gate or eval path the task may edit. Repeat the flag for each path. Ordinary files under `tests/` may change without it. Deleting a base test is still `tests-tampered`. |
| `--receipt-dir DIR` | Where to write the receipt. Default is under `pipelines/dogfood/build-cloud/<stamp>/`. |
| `--dry-run` | Plan only. Exit 0. No grok, no branch. |
| `--reap` | Clean a cloud run that died before it could write a receipt. Exit 0. |
| `--keep-worktree` | Leave the short worktree in place (mode 0700). Default removes it when the run finishes. |
| `--timeout SEC` | Bound the run. Exit 3 when it fires. |
| `--review-file-cap N` | Max characters of one file's diff in a review prompt. Default 12000. `DOLIOS_REVIEW_FILE_CAP` is the same knob. When both are set, the flag wins. A file over the cap is split and every part is reviewed. |
| `--review-workers N` | Parallel review workers. Default 4, or `DOLIOS_REVIEW_WORKERS`, clamped to 1..8. The flag wins. |
| `--review-timeout SEC` | Seconds for one review call. Default 600, or `DOLIOS_REVIEW_TIMEOUT`. The flag wins. |
| `--yes` | Accept the printed cloud estimate. Off a TTY this is required unless `--approve-cost` or a covering `--max-cost` is set. `DOLIOS_BUILD_YES=1` is the same approval. |
| `--approve-cost` | Same as `--yes`. |
| `--max-cost USD` | Refuse when the estimate is above this cap. A cap at or above the estimate is itself approval. |
| `--agentlint` | Optional local AgentLint scan of the attempt diff. Off by default. `DOLIOS_AGENTLINT=1` is the same switch. Any other value of that variable leaves the scan off. |

A safe `.gitignore` line for generated output, and a `pyproject.toml` edit that does not change a test table, are allowed without a flag. Gate-weakening edits still need `--writable-test`. A `tests-tampered` failure names that flag and the path. Protected paths are the pregate gate-hash basenames (`conftest.py`, `pytest.ini`, `tox.ini`, `setup.cfg`, `pyproject.toml`, `sitecustomize.py`, `usercustomize.py`, `.gitignore`, `.gitattributes`, anywhere in the tree), plus `examples/eval-harness/`, `.github/workflows/`, `scripts/pregate.sh`, `scripts/dolios`, and `scripts/dolios_build_cloud.py`.

Before Grok starts, the run prints cloud `grok-4.7` against local `qwen3.6:35b` at $0, a low-high dollar range, and a wall-time range. History in build receipts is used when it exists. With no history the token price table is used. If that quote is $0, one small implement is $0.20-$0.36 and a product round is $1.50-$6. The dollar quote counts packed review prompts, not one call per file. On a TTY it asks `Proceed? [y/N]`. Off a TTY pass `--yes`, `--approve-cost`, or a `--max-cost` that covers the estimate. A lower cap does not start Grok. `--local` prints $0 and does not ask. `--dry-run` prints the choice and does not ask. The receipt stores `choice`, `estimate` (including packed `review_prompts`, `flake_runs`, and `wall_basis`), `actual`, and `fixed_ports`. `./dolios compare` never auto-runs. Local flake-gate re-runs and `--size` presets: [dolios-build-flake-size.md](../modules/dolios-build-flake-size.md). Cloud `--flake-runs` is off unless you pass it. Omitted, the same-tree second gate and reason `tests-flaky` stay, and the wall quote does not grow. `DOLIOS_BUILD_FLAKE_RUNS` is not read on this route. `--flake-runs N` with N greater than 0 adds those re-runs to the wall quote and records `estimate.flake_runs`. They are tests, so the dollar quote does not grow. A literal non-zero bind or listen in a test file is a `fixed_ports` warning. It does not fail the build. Port 0 is not listed.

## Exit codes

| Code | When |
|------|------|
| 0 | PASS, dry-run, or `--reap` |
| 1 | FAIL, and FLAKY when `--flake-runs` is set |
| 2 | usage |
| 3 | TIMEOUT |
| 4 | BLOCKED |

`--reap` exits 0 while the receipt `status` is `ABORTED`.

## What PASS looks like

Exit 0. Stdout has one summary line:

```text
PASS ok branch=cloud/<slug>-<stamp> receipt=<path>
```

`<path>` is `pipelines/dogfood/build-cloud/<stamp>/receipt.json` unless `--receipt-dir` overrides the directory. Schema is `dolios-cloud-build/1`. PASS fields: `status` `PASS`, `reason` `ok`, `branch` starting `cloud/`, `commit` (40 hex characters), `review.verdict` `accept`, `attempts` (at least one, last item `status` `PASS`), `gate`, `pushed` false. Also present: `schema`, `exit_code` 0, `base`, `review.reasons` (a list), `gate.cmd`, `gate.before`, `gate.after`, `recovery` (empty string on PASS), `worktree_removed` true unless `--keep-worktree`.

```json
{
  "schema": "dolios-cloud-build/1",
  "status": "PASS",
  "reason": "ok",
  "exit_code": 0,
  "branch": "cloud/<slug>-<stamp>",
  "commit": "<40 hex>",
  "base": "origin/main",
  "review": {"verdict": "accept", "reasons": []},
  "attempts": [{"status": "PASS"}],
  "gate": {"cmd": "python3 -m unittest discover -s tests -t .", "before": "<outcome before the edit>", "after": "<outcome after the edit>"},
  "recovery": "",
  "pushed": false,
  "worktree_removed": true
}
```

`git rev-parse <branch>` equals `commit`. That commit is not the caller's previous HEAD. The caller's branch name and `git status --porcelain` are unchanged. The runner does not stash, reset, or commit in the caller checkout. The commit tree contains only paths the review saw. Nothing was pushed.

## What dry-run looks like

`./dolios build "<task>" --dry-run` exits 0, starts no grok, writes no branch, and writes a receipt with `status` `DRY-RUN` and `commit` null.

## What usage looks like

`./dolios build` with no task exits 2 and prints the daily command, plus a pointer that `-p` remains the jev dogfood wrap and that `--local` is opt-in and not the default.

## What TIMEOUT looks like

Exit 3. No branch. Receipt `status` `TIMEOUT`, `reason` `timeout`. Rerun with a longer `--timeout`. No commit.

## Failures and recovery

The runner does not read `auth.json`. A rate limit does not auto-start `--local`. When `recovery` is not empty, that same line is printed on stderr. Printing it does not start the command.

| Case | Exit | Receipt | Recovery |
|------|------|---------|----------|
| `rate-limit` | 4 BLOCKED | `status` `BLOCKED`, `reason` `rate-limit`, no branch | `recovery` is the exact `./dolios build --local "<task>"` command. This run does not start it. A rate limit does not auto-start `--local`. |
| `unauthenticated` | 1 FAIL | `status` `FAIL`, `reason` `unauthenticated`, no branch | Run grok once to log in, then rerun the same `./dolios build`. The runner does not read `auth.json` and does not suggest `--local`. |
| gate red | 1 FAIL when retries are spent. The exit stays open while retries remain. | Attempt `reason` `tests`, `tests-flaky`, or `tests-tampered`. Final `status` `FAIL` when spent. No branch. Default `attempts` length is 3. | The next grok call gets the gate tail. When retries are spent, fix the task or the test command and rerun. The failed tree is not committed. |
| `FLAKY` | 1. No retry. Only when `--flake-runs` is set. | `status` `FLAKY`, `reason` `flaky`, `flake.results` per run. No branch. | Make the test pass from a clean tree with a fresh `HOME`, or pass `--flake-runs 0` to skip the re-runs, then rerun `./dolios build`. Nothing was committed. Omitting the flag keeps `tests-flaky` and its retries. |
| `gate-missing` | 2 usage | The gate binary was not found. No grok call. | Pass `--test-cmd` with a command that exists. The default is `python3 -m unittest discover -s tests -t .`. |
| `gate-unusable` | 2 usage | The default unittest command failed with an import error before any edit. No grok call. | Pass `--test-cmd` with an interpreter that can import this repo. A custom gate that fails an assertion still retries. |
| `review-rejected` | 1 FAIL when retries are spent. The exit stays open while retries remain. | Attempt `status` `PASS-REJECTED`, `reason` `review-rejected`, `review.verdict` `reject`. Final `status` `FAIL` when spent. No branch. | The next grok call gets the reject reasons and the previous diff. When retries are spent, rerun with a tighter task, or pass `--no-review` only when an unreviewed commit is acceptable. Review stays on by default. One rejected file rejects the whole build. A review that stops before the last file is a reject, so an unread file is not published. A reviewed run records `impact.source` as `codebase-memory-mcp`, `tree-sitter-analyzer`, or `git-grep`. A missing impact tool does not fail the build. |
| `review-file-too-large` | 1 FAIL. No retry. | `reason` `review-file-too-large`, `phase` `precheck`, no review call, no branch. The post-change gate does not start. | The named file is over the per-file cap (`--review-file-cap` or `DOLIOS_REVIEW_FILE_CAP`, default 12000). Split that file and rerun `./dolios build`. |
| `no-change` | 1 FAIL when retries are spent. The attempt counts while retries remain. | Attempt `reason` `no-change`. No branch. | The gate still runs. Feedback includes the gate tail, not only the word `no-change`. A green gate with an empty diff is still `no-change`. There is no empty PASS. |
| `scope-commit-mismatch` | 1 FAIL | `reason` `scope-commit-mismatch`. Index reset. No branch. | The commit set is the reviewed path list. `git add -A -f` is not the cloud commit. A staged name outside that list aborts the commit. |
| dirty caller | 0 when the new worktree base is clean. 1 when the base ref cannot be checked out (`reason` `worktree-failed`). | A PASS receipt names the new branch only. Dirty caller files are not in the new commit. | The runner never stashes or resets the caller. Dirty caller files stay dirty. |
| `estimate-declined` | 2 usage | `status` `FAIL`, `reason` `estimate-declined`, no branch. Grok was not started. | Rerun with `--yes`, `--approve-cost`, or a higher `--max-cost`. |
| `interrupted` | 1 FAIL | `status` `FAIL`, `reason` `interrupted`. No branch. SIGINT or SIGTERM. | The grok process group is signaled. Rerun the same command when the task should run again. |
| `ABORTED` | `--reap` exits 0. The killed run wrote nothing. | `status` `ABORTED`, `reason` `no-receipt`, for a cloud pid-file entry whose receipt is missing. | After SIGKILL, run `./dolios build --reap`. Reap signals only pgids in `tmp/cloud-build.pids.json`. It does not signal pgids listed only in `tmp/local-build.pids.json`. |
| `agentlint-blocked` | 1 FAIL when retries are spent. The attempt counts while retries remain. | `reason` `agentlint-blocked`. No branch. | An AgentLint error blocked a changed file. Remove that change and rerun `./dolios build`. Warnings do not fail the build. A missing binary prints `agentlint-fallback` and the build continues. |

## Optional AgentLint scan

Off by default. `./dolios build "<task>" --agentlint` turns it on. `DOLIOS_AGENTLINT` must be the exact value `1` to turn it on without the flag.

The scan is a local `agentlint check` of each changed text file. Pin `agentlint==2.12.0` under `./tmp/agentlint-venv`. It is not a project dependency. `DOLIOS_AGENTLINT_BIN` names the binary when the pin lives somewhere else inside the worktree. Install and the trial table are in [the AgentLint trial note](../../eval/agentlint-trial/README.md).

A missing binary, a crash, or a timeout prints `agentlint-fallback` and that file is allowed. An error fails the attempt with `agentlint-blocked` and retries the way a protected path does. A warning is printed and the build continues. The child process has AgentChute forced off: the license variable, the API URL, and the enable flag are dropped, and the credentials file is an empty object. The scan does not open a network connection.

The hook reads changed file text. Shell commands such as a package publish, `rm` of a home directory, or a redirect onto `.env` are outside the diff, so this scan does not see them. The measured catches and the two warn-only false positives are in the trial note.

## Receipt rules

Receipt text is redacted (token, bearer, AKIA, private-key blocks). A short fixture assignment such as `user_key=list-user` stays readable. An uppercase name such as `API_TOKEN`, a name that contains password or secret, and a value that mixes letters and digits are still replaced with `[redacted]`. A receipt that still contains those raw forms is a failed run. Do not paste a receipt that holds a live token into chat or into git. The demo copy that integration keeps is a private ops note on the integrate branch, not a default receipt under `pipelines/dogfood/build-cloud/`.

Pid file: `<repo>/tmp/cloud-build.pids.json`. Worktree: `doliosb-<stamp>-<pid>` (mode 0700) outside `/tmp`, `/run`, and `/var`. Parents, in order: `$DOLIOS_BUILD_WORKTREE_ROOT` when set; `$TMPDIR` when it is outside `/var`, `/tmp`, and `/run`; `$XDG_RUNTIME_DIR` when it is outside `/var`; the main checkout `tmp/` (parent of the git common dir, created if missing); `~/.cache`. The harness2 socket must fit in 107 bytes. `/var/tmp` is not a candidate. Removed when the run finishes unless `--keep-worktree`. Branch prefix: `cloud/`. The branch ref remains after the worktree is removed. The lock stays `<repo>/tmp/cloud-build.lock`.

Default protect globs include `auth.json`, `.env`, `*.pem`, and `pipelines/dogfood/**/grok-home/**`. Protect means those paths are not committed. It does not mean the runner opens `auth.json`.

## Where this lives

| Piece | Path |
|-------|------|
| Cloud runner | `scripts/dolios_build_cloud.py` |
| Optional AgentLint scan | `scripts/integrations/agentlint/guard.py` |
| AgentLint trial | [eval/agentlint-trial/README.md](../../eval/agentlint-trial/README.md) |
| Dispatch and help | `scripts/dolios` (cloud lane owns the build help text) |
| Jev dogfood wrap | [scripts/dolios_build_p.py](../../scripts/dolios_build_p.py) |
| Local opt-in runner | [scripts/dolios_build_local.py](../../scripts/dolios_build_local.py) |
| Module map | [dolios-build.md](../modules/dolios-build.md) |

Cloud stays the daily path ([ADR-0002](../adr/0002-grok-cli-primary-interface.md), [ADR-0011](../adr/0011-hybrid-operator-surfaces-grok-opencode-ollama.md)). [ADR-0014](../adr/0014-pluggable-local-inference-spine.md) is the inference spine, not the build default. Surface split: [local-cloud-split.md](local-cloud-split.md).

## Demo 2026-10-31

Copied from a private ops note. One real cloud `./dolios build` from the integrate worktree. No `--local`. The task target was a temp fixture repo, not this checkout. The fixture test was red before the build (`add(2, 3)` returned 0).

Command:

```text
bash private ops notesinit_fixture.sh "$PWD/tmp/mvp-fixture-repo"
./dolios build "Make add return the sum of its two arguments so the fixture test passes." \
  --repo "$PWD/tmp/mvp-fixture-repo" \
  --base main \
  --test-cmd "python3 -m unittest test_add" \
  --receipt-dir "$PWD/tmp/mvp-fixture-receipt"
```

| Field | Value |
|-------|--------|
| Exit code | 0 |
| Branch | `cloud/make-add-return-the-sum-of-its-two-argum-20261031T210933627529Z` |
| Commit | `ebef4238a7eff8f938747623f7920b3fde74e586` |
| Review verdict | accept |
| Receipt path | a private ops note |

Demo: PASS.

The receipt checker in the report is `python3 private ops notescheck_receipt.py a private ops note with exit 0. `pushed` is false. The integrate branch stayed `bot/mvp-integrate-1031`.
