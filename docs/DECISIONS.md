# Decisions

## 2026-12-07

Renamed to Dolios; names chosen for the product, the CLI `dolios`, the Python package `dolioslib`, the Tauri crate `dolios-operator`, the state directory `~/.dolios`, and the ops repo `dolios-ops`; no aliases kept; PFY concept -> Dolios, Deanery -> house rules.

Dolios is the loyal servant from the Odyssey who gets sent out. The house rules are the structure and standards. The public repo is https://github.com/themark-net/dolios. The private ops repo is https://github.com/themark-net/dolios-ops. Fresh installs do not read the old state, cache, or config paths.

Fresh-install fixes: the quickstart tells a new host to run `make test-image`; `install_units.sh` skips doc-only units; a lane parked for a missing cage image retries only after `localhost/dolios-test:3.12` exists; the destructive-command-guard cache warning is documented because this tree has checksum pins and no fetch URL.
