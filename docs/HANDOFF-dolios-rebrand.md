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
- `.github/scripts/restore-operator-launcher.py`: the guard names the old spellings so it can refuse fetched launcher bytes that still contain them. The fetch path is `scripts/dolios` at commit `4cdb82420647adde825ce66fa499435fbd41aa11`.
- `scripts/legacy_user_units.sh`, `scripts/stale_launchers.sh`, and the four tests named in `docs/REBRAND-EXCEPTIONS.md`: they name the old units, launchers, or span attributes so the guards can see them.
- Sixteen `SKILL.md` files under `bootstrap/grok-cli/skills-external/claude-unified-agents/`: the port note names the previous repo. `PINS.json` pins the tree hash. The note was left unchanged. No upstream tool in this repo is named Mentat.

## Fresh install

From a clone of https://github.com/themark-net/dolios :

```bash
./dolios install
export PATH="$HOME/.local/bin:$PATH"
```

That writes one launcher, `dolios`, into `$HOME/.local/bin`. It does not write the old names and it does not edit shell rc files. Pass `--prefix` for another directory. Remove it with `./dolios install --uninstall` or `./dolios uninstall --launchers`.

User systemd units, from the templates in `ops/systemd`. Disable the old timers first so they cannot tick beside the new ones. The `|| true` ignores a host that does not have those units:

```bash
systemctl --user disable --now catalog-loop.timer catalog-counts.timer || true
scripts/install_units.sh
systemctl --user daemon-reload
systemctl --user enable --now dolios-catalog-loop.timer dolios-catalog-counts.timer
systemctl --user list-timers --all | grep -E 'dolios-catalog|catalog-' || true
```

`install_units.sh` only copies the unit files. The `enable --now` line starts the new dolios timers, so following these steps literally leaves the dolios loop running and no legacy timer enabled. The `list-timers` line should show `dolios-catalog-loop.timer` and `dolios-catalog-counts.timer`, and no `catalog-loop.timer` or `catalog-counts.timer`.

`scripts/install_units.sh` copies into `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user`, prints `wrote` or `unchanged`, and does not use sudo. It does not enable the new timers. Before it copies, it asks `systemctl --user` whether a legacy unit is enabled or active (`catalog-loop.timer`, `catalog-counts.timer`, the matching services, and any `pfy-*.service` or `pfy-*.timer` from `list-unit-files`). If one is, it writes nothing and exits non-zero. Re-run with `--disable-legacy` to `systemctl --user disable --now` those units and then copy. A host with no `systemctl` skips that check and still copies. The loop reads `%h/.config/dolios/loop.env` when that file exists; the unit `Environment=` lines are the defaults when it does not. The unit copies `loop_worktree.sh` into the user runtime directory (`%t`, `/run/user/<uid>`). That copy must not take its parent directory as `DOLIOS_ROOT`, because the parent is `/run/user` and `DOLIOS_TMP` would be `/run/user/tmp`, which is not writable. The units set `Environment=DOLIOS_TMP=%h/.cache/dolios/tmp`. If that variable is unset and the script's own directory is the runtime directory, the script uses `${XDG_CACHE_HOME:-$HOME/.cache}/dolios` instead. Units whose header says `# doc-only` are not copied. `catalog-i3-recheck.service` and `.timer` are those units. A copy already in the user directory is left in place; remove it by hand. The catalog tick holds with `status=hold-legacy-timer` and launches nothing while a legacy timer is still enabled or active.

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

## Tester round fixes 2026-12-07

1. **B1.** On a host that still has the old user timers, both loops tick. The fresh-install section now disables `catalog-loop.timer` and `catalog-counts.timer` before `scripts/install_units.sh`. The installer refuses, and writes nothing, when a legacy unit is enabled or active. `--disable-legacy` runs `systemctl --user disable --now` on those units first. `DOLIOS_SYSTEMCTL` stubs `systemctl` for tests. No `systemctl` skips the check with a note. The catalog tick exits 0 with `status=hold-legacy-timer` and launches nothing while a legacy timer is active or enabled. A missing `systemctl` does not hold the tick.
2. **SF1.** The unit copies `loop_worktree.sh` into `%t` (`/run/user/<uid>`). `dirname/..` was `/run/user`, so `DOLIOS_TMP` was `/run/user/tmp` and the tick died with permission denied. Both dolios unit templates set `Environment=DOLIOS_TMP=%h/.cache/dolios/tmp`. `loop_worktree.sh` and `catalog_loop.sh` fall back to `${XDG_CACHE_HOME:-$HOME/.cache}/dolios` when the script directory is the runtime dir.
3. **SF2.** `./dolios install` warns, one line per file, when `pfy`, `deanery`, or `mentat` is still in the prefix (`--prefix` included). It does not delete them.
4. **SF3.** `.github/scripts/restore-operator-launcher.py` fetches `scripts/dolios` at `4cdb82420647adde825ce66fa499435fbd41aa11` (`git show` of that path starts with `#!/usr/bin/env bash`; `366f46ae` is the first commit with that path). Fetched bytes that contain a legacy name are refused and not written.
5. **SF4.** `dolioslib/lane_graph.py` prefers `dolios.*` span attributes and falls back to the pre-rebrand prefix (`lane_id`, `route`, `iteration`, `task_class`, `parent_lane`, reasoning, file op, mcp).

How these fail, and how to recover:

- An old timer is still enabled: install exits non-zero and copies nothing. Recover with `scripts/install_units.sh --disable-legacy`, or disable the named units by hand. The tick holds until that timer is gone.
- The runtime copy still uses `/run/user/tmp`: the unit is an old copy. Recover by installing the units again so `Environment=DOLIOS_TMP` is set, and by using a `loop_worktree.sh` that knows the runtime-dir fallback.
- A stale launcher is still on `PATH`: install prints the path and says to move it aside. The file is left in place.
- A restore payload still has an old name: the script exits non-zero and leaves `scripts/dolios` unchanged.
- An older span only has the pre-rebrand attributes: the graph reads those when the `dolios.*` value is missing. When both are set, `dolios.*` wins.

Test evidence, same new tests on the unmodified tree:

```text
FAIL: test_legacy_unit_enabled_refuses_and_writes_nothing
AssertionError: 0 == 0
wrote .../dolios-catalog-loop.service
FAIL: test_disable_legacy_disables_then_installs
AssertionError: 2 != 0 : usage: scripts/install_units.sh [--dest DIR]
FAIL: test_legacy_timer_active_holds_and_launches_nothing
AssertionError: 128 != 0 : fatal: not a git repository
FAIL: test_runtime_copy_resolves_tmp_under_cache
AssertionError: '/tmp/.../run/user/tmp' != '/tmp/.../home/.cache/dolios/tmp'
Ran 15 tests in 1.842s
FAILED (failures=10, errors=2)
```

Same 15 tests after the change:

```text
Ran 15 tests in 2.767s
OK
```

`tests.test_catalog_loop_tick`, `tests.test_dolios_install_1106`, and `tests.test_stale_launchers`: `Ran 41 tests in 51.382s` `OK`. `tests.test_lane_graph` and `tests.test_lane_graph_legacy_attrs`: `Ran 11 tests in 2.331s` `OK`. `tests.test_check_legacy_names`: `Ran 3 tests in 0.220s` `OK`. `python3 scripts/check_legacy_names.py` prints `PASS`. `python3 examples/eval-harness/run_structural.py --skip-unittests` prints `STRUCTURAL EVAL: PASS`. The full unittest suite was not run.

## Reviewer follow-up 2026-12-07

1. `.github/scripts/restore-operator-launcher.py` no longer applies the old native-window replacements. Those previous strings are not in the pinned `scripts/dolios` at `4cdb8242`, and the wording that pin already has is the wording we keep (webkit/tk launch comment, `STOPPED_EXIT` when `dolios-gui.py` is missing, the current usage paragraph, and the board alias line). If a fetched copy still has a previous form, it is rewritten to that wording. If neither form is present, the script exits non-zero and does not write. A quiet no-op is a failure.
2. `.github/operator-filemode.txt` was regenerated from `git ls-files -s` for the six listed paths. `scripts/dolios-board.py` and `scripts/dolios-gui.py` are `100644` in git. Nothing in the tree reads this file. The G0 workflow and `scripts/pregate.sh` call `git ls-files -s` themselves for `dolios`, `scripts/dolios`, and `scripts/detect-local-runtime.sh`. `tests/test_operator_filemode.py` is the check that the list matches the index.
3. `scripts/dolios-install.sh` again treats a `<prefix>/dolios` launcher that carries a pre-rename marker as ours. Install rewrites it with the current dolios marker. Uninstall removes it. A foreign file is still refused. The stale-launcher warning for the old launcher names is unchanged. The marker strings are built from parts, so `scripts/check_legacy_names.py` stays clean without a new exception.
4. Product text that used a stand-in phrase for the old product name now says Dolios. The README tagline says "applies the standards" (that was the pre-rebrand verb, and "the Dolios standards" reads worse). The same pass covers the README lede, `data/stages/book-to-skill.json`, `data/stages/miniforge.json`, `docs/DECISIONS.md`, `docs/ops/LANE-CAGE.md`, `dolioslib/otel.py`, and sources entries 186, 190, 192, 194, and 198. `bootstrap/grok-cli/skills-external` was not edited. `cards_sha256` in `pipelines/catalog/counts.latest.json` is now `22a78b191b38b3824702a78d570cccd3fccba2292a0935f4e905a8b4edc95c47`. That digest also picks up the arize-phoenix promotion_history added in `9ca70358`, which had left the stored hash stale. The dashboard and the stage registry bytes did not change.
5. Catalog-fit reasons, compared with `git diff f7964988 366f46ae -M -- eval/catalog-fit`. Seven reasons named the old product and the rebrand had written the stand-in phrase. They now say Dolios, not the old product name: `brain-md` (catalog), `emdash` (mission), `hyper-extract` (catalog), `livekit` (track), `open-steps` (catalog), `runx` (workflow), `ternary-bonsai-2-5-27b` (ecosystem). One reason changed by more than a name substitution: `muxin.json` dropped "the" (`Off the pfy build path` became `Off Dolios build path`). Restored to `Off the Dolios build path`. Every other catalog-fit string field in that range is a name substitution only. There was not a separate set of four non-name edits.

### Skipped tests and what unskips each

Checked on this host on 2026-12-07. `podman image exists localhost/dolios-test:3.12` exited 0, and `podman images` lists `localhost/dolios-test:3.12`. The four cage tests are not skipped for a missing image here. The tool-cache paths below are absent under `~/.cache/dolios`, under `./tmp/toolcache`, and under `~/.cache/pfy`. Python on this host is 3.14, so the otel directory name is `site-py314`.

| Test | Skip cause | What unskips it | This host |
| --- | --- | --- | --- |
| `tests.test_lane_confinement.RealCageTest.test_cage_hides_ssh_and_grok_and_only_reaches_xai` | Class skips unless `podman` is on PATH and `podman image exists localhost/dolios-test:3.12` | `make test-image` so that image exists, with podman on PATH. One image unskips all four. | Image present. Not skipped for a missing image. |
| `tests.test_lane_confinement.RealCageTest.test_caged_exec_cannot_write_the_shared_git_store` | Same class skip | Same | Same |
| `tests.test_lane_confinement.RealCageTest.test_caged_commit_lands_on_the_result_ref_only` | Same class skip | Same | Same |
| `tests.test_lane_confinement.RealCageTest.test_exec_mode_has_no_network` | Same class skip | Same | Same |
| `tests.test_otel.ProtobufTreeTests.test_background_emit_does_not_keep_the_callers_lock` | Class skips unless `tools/otel/site-py314/opentelemetry` is a directory | That directory under `./tmp/toolcache`, or `$DOLIOS_TOOL_CACHE`, or `~/.cache/dolios`. One tree unskips all three. | Absent. Still skips. |
| `tests.test_otel.ProtobufTreeTests.test_bash_traceparent_parents_the_python_tree` | Same class skip | Same | Same |
| `tests.test_otel.ProtobufTreeTests.test_open_socket_without_sdk_stays_silent` | Same class skip | Same | Same |
| `tests.test_headson_fail_closed.TestHeadsonFailClosed.test_preview_receipt_only_when_output_is_valid` | `pinned hson is absent` when `~/.cache/dolios/tools/headson/bin/hson` is not executable | Install that binary and make it executable | Absent. Still skips. |
| `tests.test_neatroots_receipt_behavior.TestNeatrootsReceiptBehavior.test_pinned_check_on_the_fixture_writes_a_receipt` | `pinned neatroots is absent` unless node is executable and `cli.js` is a file | `~/.cache/dolios/tools/neatroots/node/bin/node` executable and `~/.cache/dolios/tools/neatroots/app/neatroots/dist/cli.js` present | Both absent. Still skips. |
| `tests.test_opencode_mem_fail_closed.OpenCodeMemFailClosedTest.test_timeout_exit_writes_no_receipt` | `opencode-mem cache is absent` | `~/.cache/dolios/tools/opencode-mem/prefix/node_modules/opencode-mem/package.json` and `~/.cache/dolios/tools/opencode-mem/home/.opencode-mem/data/.cache` (a directory). One cache unskips this test and the next two. | Both absent. Still skips. |
| `tests.test_opencode_mem_fail_closed.OpenCodeMemFailClosedTest.test_probe_error_or_short_recall_or_real_home_change_writes_no_receipt` | Same cache check | Same | Same |
| `tests.test_opencode_mem_receipt_gate.OpenCodeMemReceiptGateTest.test_clearing_probe_writes_a_pipeline_receipt_without_a_dump` | Same cache check | Same | Same |

Test evidence for this follow-up. The full unittest suite was not run.

```text
python3 -m unittest tests.test_dolios_install_1106 tests.test_stale_launchers tests.test_restore_operator_launcher tests.test_operator_filemode tests.test_check_legacy_names
Ran 32 tests in 1.609s
OK

python3 scripts/check_legacy_names.py
PASS check_legacy_names

python3 .github/scripts/restore-operator-launcher.py
scripts/dolios bytes 83681
exit 0
git diff --stat -- scripts/dolios scripts/dolios-gui.py
(empty)

python3 examples/eval-harness/run_structural.py --skip-unittests
STRUCTURAL EVAL: PASS
EXIT:0
```


### Landing decision 2026-12-07 11:10pm PT

Landed by parent decision. Full local pre-gate FAIL: eval-structural, 3 sandbox loopback/pasta tests in tests/test_integrate_main_check_fu.py, which fail the same way on base 71920793; GitHub eval-structural green on 71920793. Orphans failure was the session shell, rerun passed. Targeted pre-gate (lint, gate-hash, orphans) PASS.

### nimo pasta finding 2026-12-07 11:15pm PT

tests/test_integrate_main_check_fu.py: 3 sandbox loopback tests fail only when run from a Grok Bot shell on nimo. Cause: the Grok Bot process sets NoNewPrivs=1 (inherited by every child shell; the systemd user manager has NoNewPrivs=0). pasta runs under the AppArmor profile pasta (/etc/apparmor.d/usr.bin.pasta), which executes child commands with Ux. AppArmor refuses a Ux transition from a no_new_privs process. Kernel log: apparmor="DENIED" operation="exec" info="no new privs" profile="pasta" name="/usr/bin/bwrap". pasta then prints "Failed to start command or shell: Operation not permitted", and the check exits 1. Proof: the same 25 tests run through systemd-run --user --wait --pipe (NoNewPrivs=0) give OK. GitHub CI runners are not no_new_privs, so CI is green. No code or test change needed. Bot-run pre-gate: run the loopback tests or the pre-gate via systemd-run --user so NoNewPrivs is 0. Changing the AppArmor profile would need sudo and the maintainer's approval; not done.

## G0 and guard batch 2026-12-07

See DECISIONS "G0 and guard batch". Mutant results: old scripts/legacy_user_units.sh fails 4 of 9 new tests; M1 (drop catalog-counts.timer), M6 (pfy-*.service in timers mode) and M7 (drop catalog-*.service names) each fail exactly their killer test; new guard 9/9 OK.
