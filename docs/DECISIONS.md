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
