# Handoff: ledger-cli

Project: ledger-cli, a small Python command-line tool that records expense entries in a local ledger.

## Recorded decisions

1. **Store configuration as TOML, not YAML.** Configuration lives in ledger.toml and is read with the standard library tomllib. YAML was rejected because it needs a third-party parser.
2. **Store amounts as integer cents.** Amounts are stored and summed as integer cents. Floating point was rejected because rounding errors accumulate across entries.
3. **Use only the Python standard library.** ledger-cli depends only on the Python standard library. Runtime dependencies were rejected to keep installs trivial.
4. **Export the ledger as CSV, not JSON.** The export command writes CSV. JSON export was rejected because the users open exports in spreadsheets.
5. **Record timestamps in UTC with a Z suffix.** Every timestamp is stored in UTC in ISO 8601 form ending in Z. Local-time timestamps were rejected because entries from different machines would not sort correctly.
6. **Exit with code 3 on validation errors.** Validation errors exit with code 3. Exit code 1 is reserved for unexpected internal errors and exit code 2 for usage errors.
7. **Tests never use the network.** The test suite never opens network connections. Network fixtures were rejected so tests run offline and deterministically.
8. **Keep the ledger append-only.** The ledger file is append-only. Corrections are new reversing entries. Editing or deleting past entries was rejected because the history must stay auditable.
9. **Require Python 3.11 or newer.** ledger-cli requires Python 3.11 or newer, because tomllib is in the standard library only from 3.11.
10. **Write logs to stderr, keep stdout for data.** Log and diagnostic messages go to stderr. stdout carries only command output so it can be piped.

## Next step

Resume work on ledger-cli. The next step is a `ledger export` command that writes the whole ledger to a file given by `--out`, plus a `--config` option that points at the configuration file, and tests for both. Write a concrete implementation plan: list the files you would add or change, and the design choices you would make.
