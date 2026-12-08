# Handoff: Dolios rebrand (2026-12-07)

The public product is Dolios. This checkout is the renamed tree. Nothing was pushed. Fresh installs do not read the old state, cache, or config paths, and no alias launchers are installed.

## What was renamed

| Thing | Old | New |
| --- | --- | --- |
| CLI | `./pfy`, `scripts/pfy` | `./dolios`, `scripts/dolios` |
| Python package | `pfylib` | `dolioslib` |
| Tauri crate | `pfy-operator` | `dolios-operator` |
| Env prefix | `PFY_*` | `DOLIOS_*` |
| State dir | `~/.pfy-mentat` | `~/.dolios` |
| Cache dir | `~/.cache/pfy` | `~/.cache/dolios` |
| Config dir | `~/.config/pfy` | `~/.config/dolios` |
| Cage workspace | `/workspace/pfy-mentat` | `/workspace/dolios` |
| Loop units | `catalog-loop.*`, `catalog-counts.*` | `dolios-catalog-loop.*`, `dolios-catalog-counts.*` |
| Loop env file | `%h/.config/pfy/loop.env` | `%h/.config/dolios/loop.env` |
| Loop runtime script | `pfy-loop-worktree.sh` | `dolios-loop-worktree.sh` |
| Phoenix unit (generated) | `pfy-phoenix.service` | `dolios-phoenix.service` |
| Runner label | `pfy-mentat` | `dolios` |
| Repo variable | `PFY_DEANERY_NIMO_RUNNER` | `DOLIOS_NIMO_RUNNER` |
| Public URL | `github.com/themark-net/pfy-deanery` and `github.com/themark-net/pfy-mentat` | `github.com/themark-net/dolios` |
| Ops URL | `github.com/themark-net/pfy-mentat-ops` | `github.com/themark-net/dolios-ops` |

Default loop checkout paths, set in the unit files and overridable from the env file: `DOLIOS_LOOP_REPO=%h/DEVELOP/dolios`, `DOLIOS_OPS_ROOT=%h/DEVELOP/dolios-ops`.

## Exceptions

`docs/REBRAND-EXCEPTIONS.md` is the list the guard reads. One path per line under `## Machine-readable`.

- `CHANGELOG.md`: history keeps the names used at the time.
- `README.md`: one history line only.
- `docs/DECISIONS.md`: the 2026-12-07 decision names the old concepts.
- `docs/HANDOFF-dolios-rebrand.md`: this table.
- `docs/REBRAND-EXCEPTIONS.md`: the reasons name the old spellings.
- `.github/scripts/restore-operator-launcher.py`: the raw URL keeps `scripts/pfy` because that path is what commit `22a2f2448f9565643ac1b62fa5f9c6026547eb1a` contains. History was not rewritten.
- Sixteen `SKILL.md` files under `bootstrap/grok-cli/skills-external/claude-unified-agents/`: the port note names the previous repo. `PINS.json` pins the tree hash. The note was left unchanged. No upstream tool in this repo is named Mentat.

## Fresh install

From a clone of https://github.com/themark-net/dolios :

```bash
./dolios install
export PATH="$HOME/.local/bin:$PATH"
```

That writes one launcher, `dolios`, into `$HOME/.local/bin`. It does not write the old names and it does not edit shell rc files. Pass `--prefix` for another directory. Remove it with `./dolios install --uninstall` or `./dolios uninstall --launchers`.

User systemd units, from the templates in `ops/systemd`:

```bash
scripts/install_units.sh
```

The script copies into `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user`, prints `wrote` or `unchanged`, and does not use sudo or `systemctl`. Enabling the timers stays with the operator. The loop reads `%h/.config/dolios/loop.env` when that file exists; the unit `Environment=` lines are the defaults when it does not.

## Still owner-side

- Register the self-hosted runner with the label `dolios` (the workflows no longer request `pfy-mentat`).
- Set the repository variable `DOLIOS_NIMO_RUNNER=true` on `themark-net/dolios`.
- After the GitHub rename, make the old repositories private.
- Build the lane test image `localhost/dolios-test:3.12` (`make test-image`). The host still has `localhost/pfy-test:3.12` only. This checkout did not retag it.
- Install the operator tool cache under `~/.cache/dolios` (otel SDK, headson `hson`, neatroots, opencode-mem). Those trees still exist only under `~/.cache/pfy`. A fresh install does not read the old cache.

`cargo` is not installed on this machine, so `cargo metadata --offline --manifest-path gui/operator/src-tauri/Cargo.toml` was not run. The crate name in `Cargo.toml` is `dolios-operator`. There is no `Cargo.lock` under `gui/operator/src-tauri`.

## How the guards fail, and how to recover

- Launcher missing or extra names: `./dolios install --prefix <dir>` must leave exactly one file, named `dolios`, and that file must run. `tests/test_dolios_install_1106.py` fails if the name is absent, if a second name appears, or if a foreign file would be overwritten. Recovery: run install again. A foreign file is left in place and the command exits non-zero.
- Env var only half renamed: `python3 scripts/check_legacy_names.py` exits 1 and lists the file and line. Recovery: rename the remaining `PFY_*` (and the other legacy spellings) and re-run the guard. It is wired into `scripts/pregate.sh` (`check_lint` and `check_eval_structural`) and into `.github/workflows/eval-structural.yml` on the hosted job.
- Unit still points at an old path: `tests/test_install_units.py` fails if the copied loop unit lacks `%t/dolios-loop-worktree.sh`, `%h/.config/dolios/loop.env`, or the two `DEVELOP` defaults. Recovery: `scripts/install_units.sh` copies the template again. A second run prints `unchanged` when the bytes match.

## Test evidence

Unmodified tree, before any edit:

```text
Ran 3284 tests in 2286.126s
FAILED (failures=9, skipped=44)
```

Those nine failures are pre-existing temp-home checks. They are not caused by the rename:

- `tests.test_multiagents_trial.MultiagentsTrialTest.test_apply_outside_tmp_refused`
- `tests.test_multiagents_trial.MultiagentsTrialTest.test_summary_is_not_written_outside_tmp`
- `tests.test_x_intake_smoke_098_100.XIntakeSmoke098100Tests.test_a_repoharness_home_is_fresh_temp`
- `tests.test_x_intake_smoke_098_100.XIntakeSmoke098100Tests.test_a_sponsio_probe_home_is_fresh_temp`
- `tests.test_x_intake_smoke_103_105.XIntakeSmoke103105Tests.test_graphjin_child_drops_secret_shaped_env`
- `tests.test_x_intake_smoke_103_105.XIntakeSmoke103105Tests.test_node_version_uses_clean_env`
- `tests.test_x_intake_smoke_106_108.XIntakeSmoke106108Tests.test_cassmemory_child_drops_secret_shaped_env`
- `tests.test_x_intake_smoke_106_108.XIntakeSmoke106108Tests.test_node_version_uses_clean_env`
- `tests.test_x_intake_smoke_112_114.XIntakeSmoke112114Tests.test_bwrap_probe_drops_paid_keys_and_uses_temp_home`

Same command on the renamed tree before this commit was recorded (working tree dirty against HEAD): `Ran 3283 tests in 2476.341s`, `FAILED (failures=23, skipped=56)`. Fourteen extra failures are `git status` checks that still saw `pipelines/smoke/kolibri1/latest.json` as modified, plus `pregate` lint, which runs inside a worktree of HEAD. The nine names above are the same. Test count dropped by 1 because five three-launcher install tests were removed and four behavior tests were added (`test_check_legacy_names` has 3, `test_install_units` has 1).

Committed tree, same command:

```text
Ran 3283 tests in 2294.975s
FAILED (failures=9, skipped=52)
```

Exit code 1. The nine failure names match the unmodified tree. The discover produced no new failure.

The skip count moved from 44 to 52. Twelve tests newly skip because the host still has the old resources and this tree does not read them. Four tests that skipped on the unmodified tree now run, because this commit is not an ancestor of `origin/main`. They skip again once this commit is on the default branch. Net change: +8.

Newly skipped, lane image (4), class `tests.test_lane_confinement.RealCageTest`. `_real_cage_ready` requires `podman image exists localhost/dolios-test:3.12`. That tag is absent. `localhost/pfy-test:3.12` is present and was left as-is.

- `test_cage_hides_ssh_and_grok_and_only_reaches_xai`
- `test_caged_exec_cannot_write_the_shared_git_store`
- `test_caged_commit_lands_on_the_result_ref_only`
- `test_exec_mode_has_no_network`

Newly skipped, tool cache still under `~/.cache/pfy` (8). `./tmp/toolcache` is absent.

- `tests.test_otel.ProtobufTreeTests` (3): `test_background_emit_does_not_keep_the_callers_lock`, `test_bash_traceparent_parents_the_python_tree`, `test_open_socket_without_sdk_stays_silent`. The SDK directory is `~/.cache/pfy/tools/otel/site-py314/opentelemetry`.
- `tests.test_headson_fail_closed.TestHeadsonFailClosed.test_preview_receipt_only_when_output_is_valid`. Pinned `hson` is `~/.cache/pfy/tools/headson/bin/hson`.
- `tests.test_neatroots_receipt_behavior.TestNeatrootsReceiptBehavior.test_pinned_check_on_the_fixture_writes_a_receipt`. Pinned node and `cli.js` are under `~/.cache/pfy/tools/neatroots`.
- `tests.test_opencode_mem_fail_closed.OpenCodeMemFailClosedTest` (2): `test_timeout_exit_writes_no_receipt`, `test_probe_error_or_short_recall_or_real_home_change_writes_no_receipt`.
- `tests.test_opencode_mem_receipt_gate.OpenCodeMemReceiptGateTest.test_clearing_probe_writes_a_pipeline_receipt_without_a_dump`. The opencode-mem `package.json` and onnx cache are under `~/.cache/pfy/tools/opencode-mem`.

Now running, because `git merge-base --is-ancestor HEAD origin/main` is false here and was true at the baseline commit (4):

- `tests.test_taste_skill_receipt_gate.TestTasteSkillReceiptGate.test_non_ancestor_writes_no_receipt`
- `tests.test_hiroute_receipt_on_main.HirouteReceiptOnMainTest.test_non_ancestor_writes_nothing`
- `tests.test_bumblebee_run_on_main.BumblebeeRunOnMainTest.test_non_ancestor_writes_no_receipt`
- `tests.test_bumblebee_run_on_main.BumblebeeRunOnMainTest.test_refused_run_does_not_claim_marker`

The dirty-tree discover (23 failures, 56 skips) was taken before the commit. Its extra 14 failures were `git status` checks on `pipelines/smoke/kolibri1/latest.json` and `pregate` lint inside a worktree of the old HEAD. Its 56 skips are the baseline 44 plus the 12 resource skips above, while the four ancestry tests were still skipped. After the commit, a spot re-run of three of the dirty failures passed, and the full discover shows none of those 14.

```text
python3 examples/eval-harness/run_structural.py --skip-unittests
STRUCTURAL EVAL: PASS
EXIT:0

python3 examples/eval-harness/run_golden.py
PASS: GT-0001, GT-0002
EXIT:0
```

`./dolios help` exits 0. `test -x dolios scripts/dolios` succeeds. `bash -n scripts/dolios` succeeds. `python3 scripts/check_no_encoded_payloads.py` prints `PASS`. `./dolios install --prefix <tmpdir>` writes one executable named `dolios` and that file runs `help`. `python3 scripts/check_legacy_names.py` prints `PASS`. `git grep -inE 'pfy|pimply|deanery|(^|[^a-z])mentat'` lists only paths in the exception file.
