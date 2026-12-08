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

The script copies into `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user`, prints `wrote` or `unchanged`, and does not use sudo or `systemctl`. Enabling the timers stays with the operator. The loop reads `%h/.config/dolios/loop.env` when that file exists; the unit `Environment=` lines are the defaults when it does not. Units whose header says `# doc-only` are not copied. `catalog-i3-recheck.service` and `.timer` are those units. A copy already in the user directory is left in place; remove it by hand.

Catalog lanes on a fresh host need the test image. `make test-image` builds `localhost/dolios-test:3.12` with podman. Lanes park without it.

```bash
make test-image
```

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

## Fresh-install fixes 2026-12-07

1. README bootstrap quickstart, and the fresh-install section above, tell a new host to run `make test-image`. That builds `localhost/dolios-test:3.12` with podman. Catalog lanes park without it.
2. `scripts/install_units.sh` skips a unit whose first lines start with `# doc-only` and prints `skipped <name> (doc-only)`. That covers `ops/systemd/catalog-i3-recheck.service` and `.timer`. The dolios loop and counts units are still copied. A copy already in the user unit directory is left in place.
3. `scripts/catalog_park_retry.py` treats a reason that starts with `lane cage unavailable` or `parked: lane cage unavailable` as retryable. The retry cap, the backoff, the clean-worktree rules, and a green main still apply. The extra gate is `podman image exists localhost/dolios-test:3.12` (`DOLIOS_PODMAN` and `DOLIOS_LANE_IMAGE` override the command). If that check fails, the hold is `cage-still-unavailable` and the park, the dispatch marker, the retry count, and the worktree stay.
4. No seed script for the destructive-command-guard cache. The tree pins release `v0.16.0`, the tarball and binary sha256 values, and the cache paths. It has no fetch URL and no build, so a downloader would be an unpinned fetch. The warning `dcg-fallback: binary missing: ~/.cache/dolios/tools/destructive-command-guard/unpack/dcg` and the manual place steps are in `docs/ops/INTEGRATE.md`.

How these fail, and how to recover:

- A fresh host skips the image: lanes park with a cage reason. Recover with `make test-image`. Park retry reopens the lane once the image exists, main is green, and the cap and backoff allow it.
- An older install already copied the doc-only units: this script does not delete them, so a second I3 timer can still be enabled. Recover by removing `catalog-i3-recheck.service` and `.timer` from the user unit directory, then running `scripts/install_units.sh` again.
- The cage check cannot run (missing binary, timeout, or a non-zero status): the park stays with `cage-still-unavailable`. Recover by building the image, or by deleting the park file after reading it. A dirty worktree, the retry cap, and the backoff still hold the lane when the image is present.
- A wrong file sits at the dcg cache path: the guard does not hash it, so that file classifies commands. Recover by comparing sha256 to the pin and replacing or removing the file. A missing file prints the fallback warning, and the built-in denylist still applies. A checksum mismatch while placing the file means do not install it.

Test evidence, new tests on the unmodified scripts:

```text
FF.F
FAIL: test_cage_park_reopens_when_test_image_exists
AssertionError: Lists differ: ['hold eval ready not-retryable'] != ['retry eval ready 1']
FAIL: test_cage_park_stays_held_when_test_image_is_absent
AssertionError: Lists differ: ['hold eval still not-retryable'] != ['hold eval still cage-still-unavailable']
FAIL: test_doc_only_units_are_not_installed
AssertionError: 'catalog-i3-recheck.service' unexpectedly found in ['catalog-i3-recheck.service', 'catalog-i3-recheck.timer', ...]
Ran 4 tests in 0.209s
FAILED (failures=3)
```

`test_unrelated_park_is_not_retryable_when_image_exists` already passed on the unmodified script (`hold eval other not-retryable`).

Same four tests after the change:

```text
Ran 4 tests in 0.443s
OK
```

`tests.test_catalog_park_retry`, `tests.test_install_units`, `tests.test_lane_host_prefetch.ParkRetryTest`, and `tests.test_check_legacy_names` together: `Ran 12 tests in 1.255s` `OK`. `tests.test_release_notes`, `tests.test_quickstart_commands`, `tests.test_dolios_install_1106.DoliosInstallTests.test_docs_name_install_prefix_path_and_removal`, and `tests.test_check_legacy_names`: `Ran 11 tests in 1.325s` `OK`. `python3 scripts/check_legacy_names.py` prints `PASS`. `python3 examples/eval-harness/run_structural.py --skip-unittests` prints `STRUCTURAL EVAL: PASS`. The full unittest suite was not run.
