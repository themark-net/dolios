# Decisions

## 2026-12-07

Renamed to Dolios; names chosen for the product, the CLI `dolios`, the Python package `dolioslib`, the Tauri crate `dolios-operator`, the state directory `~/.dolios`, and the ops repo `dolios-ops`; no aliases kept; PFY concept -> Dolios, Deanery -> Dolios.

Dolios is the loyal servant from the Odyssey who gets sent out. The public repo is https://github.com/themark-net/dolios. The private ops repo is https://github.com/themark-net/dolios-ops. Fresh installs do not read the old state, cache, or config paths.

Fresh-install fixes: the quickstart tells a new host to run `make test-image`; `install_units.sh` skips doc-only units; a lane parked for a missing cage image retries only after `localhost/dolios-test:3.12` exists; the destructive-command-guard cache warning is documented because this tree has checksum pins and no fetch URL.

Tester round 2026-12-07: install refuses while a pre-rebrand user unit is enabled unless `--disable-legacy`; the catalog tick holds; the units set `DOLIOS_TMP` under the home cache and the runtime-dir copy of the loop script falls back there; install warns on stale launchers and does not delete them; launcher restore is pinned to `scripts/dolios` at `4cdb8242` and rejects legacy bytes; the lane graph prefers current span attributes and falls back to the pre-rebrand prefix.

Reviewer follow-up 2026-12-07: product text that still used a stand-in for the old product name now says Dolios. The tagline says "applies the standards". Launcher restore checks the native-window help already in `scripts/dolios` and exits non-zero when neither that text nor the previous wording is present. `.github/operator-filemode.txt` matches `git ls-files -s`. Install rewrites a `dolios` launcher that still carries a pre-rename marker, and uninstall removes it.

Landing decision 2026-12-07 11:10pm PT: the parent decided to land the Reviewer follow-up (lane commit 659533e9, rebased onto main 71920793). The full local pre-gate failed on eval-structural: 3 tests in tests/test_integrate_main_check_fu.py (sandbox loopback/pasta). The same 3 fail on base 71920793, and GitHub eval-structural is green on 71920793, so they are local to nimo and not caused by this change. The orphans failure was the session shell; the rerun passed. Targeted pre-gate (lint, gate-hash, orphans) passed.

nimo pasta finding 2026-12-07: the 3 loopback test failures come from NoNewPrivs=1 in Grok Bot shells, which makes AppArmor deny pasta exec of its child (Ux). Running under systemd-run --user passes. No code change.

## 2026-12-07: dolios.ai landing site lives in site/ of this repo
dolios.ai is canonical (Epik, registered 2026-12-07); dolios.net, www and http 301 to it. Cloudflare Workers static assets deployed by GitHub Actions on push to main, not the soap IPFS+Tunnel stack. Rationale and open owner steps are in site/README.md.

G0 and guard batch 2026-12-07 ~11:45pm PT: G0 at 4bd83fb5 (run 48008776874) was cancelled, not skipped: it was pending behind the ce2c9a76 run, and GitHub keeps one pending run per concurrency group, so the da1f1f7e push cancelled it. G0 on da1f1f7e (run 48008930867) failed lint: site-deploy.yml used ubuntu-latest (now ubuntu-24.04) and HANDOFF line 288 had an owner name (reworded). Review timeout tests: test_review_timeout_does_not_commit used --timeout 40 and test_overall_timeout_stops_the_review_loop_without_a_commit used --overall-timeout 35; both now use 4s, so tests.test_dolios_build_local_review drops from 142s to 76s on nimo and stays under the 180s budget of the CI wrapper. Legacy guard: fails closed. systemctl errors or unknown states print legacy-probe-error; enabled-runtime, linked, linked-runtime, alias, activating and reloading count as hot; deanery-* and mentat-* unit patterns added. tests/test_legacy_guard_fail_closed.py: 9 OK; old guard fails 4 of them; mutants M1, M6, M7 each fail their test.

Tester follow-ups 2026-12-08 ~12:10am PT: HANDOFF line 288 now says "the maintainer"; the fresh-install block now enables the new dolios timers (daemon-reload, enable --now dolios-catalog-loop.timer dolios-catalog-counts.timer, list-timers check); the tick guard uses legacy_hot_units all, so an active legacy catalog-loop.service, catalog-counts.service or old-prefixed service holds it (3 new tick tests fail on the timers-mode guard and pass now); restore-operator-launcher.py fetches inside a try, refuses broken fetched bytes before writing, and writes atomically, so a failed fetch keeps the old scripts/dolios (new test fails before, passes after).
