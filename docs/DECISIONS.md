# Decisions

## 2026-12-07

Renamed to Dolios; names chosen for the product, the CLI `dolios`, the Python package `dolioslib`, the Tauri crate `dolios-operator`, the state directory `~/.dolios`, and the ops repo `dolios-ops`; no aliases kept; PFY concept -> Dolios, Deanery -> Dolios.

Dolios is the loyal servant from the Odyssey who gets sent out. The public repo is https://github.com/themark-net/dolios. The private ops repo is https://github.com/themark-net/dolios-ops. Fresh installs do not read the old state, cache, or config paths.

Fresh-install fixes: the quickstart tells a new host to run `make test-image`; `install_units.sh` skips doc-only units; a lane parked for a missing cage image retries only after `localhost/dolios-test:3.12` exists; the destructive-command-guard cache warning is documented because this tree has checksum pins and no fetch URL.

Tester round 2026-12-07: install refuses while a pre-rebrand user unit is enabled unless `--disable-legacy`; the catalog tick holds; the units set `DOLIOS_TMP` under the home cache and the runtime-dir copy of the loop script falls back there; install warns on stale launchers and does not delete them; launcher restore is pinned to `scripts/dolios` at `4cdb8242` and rejects legacy bytes; the lane graph prefers current span attributes and falls back to the pre-rebrand prefix.

Reviewer follow-up 2026-12-07: product text that still used a stand-in for the old product name now says Dolios. The tagline says "applies the standards". Launcher restore checks the native-window help already in `scripts/dolios` and exits non-zero when neither that text nor the previous wording is present. `.github/operator-filemode.txt` matches `git ls-files -s`. Install rewrites a `dolios` launcher that still carries a pre-rename marker, and uninstall removes it.
