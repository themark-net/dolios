# Brain Index

_Auto-generated. Last updated 2026-12-28T11:01:15.213Z._

- [amounts-as-integer-cents](pages/amounts-as-integer-cents.md) — category: decision | Amounts are stored and summed as integer cents. Floating point was rejected because rounding errors accumulate across entries.
- [append-only-ledger](pages/append-only-ledger.md) — category: decision | The ledger file is append-only. Corrections are new reversing entries. Editing or deleting past entries was rejected because the history mus
- [config-as-toml](pages/config-as-toml.md) — category: decision | Configuration lives in ledger.toml and is read with the standard library tomllib. YAML was rejected because it needs a third-party parser.
- [csv-export](pages/csv-export.md) — category: decision | The export command writes CSV. JSON export was rejected because the users open exports in spreadsheets.
- [exit-code-3-validation](pages/exit-code-3-validation.md) — category: decision | Validation errors exit with code 3. Exit code 1 is reserved for unexpected internal errors and exit code 2 for usage errors.
- [logs-to-stderr](pages/logs-to-stderr.md) — category: decision | Log and diagnostic messages go to stderr. stdout carries only command output so it can be piped.
- [no-network-in-tests](pages/no-network-in-tests.md) — category: decision | The test suite never opens network connections. Network fixtures were rejected so tests run offline and deterministically.
- [python-min-3-11](pages/python-min-3-11.md) — category: decision | ledger-cli requires Python 3.11 or newer, because tomllib is in the standard library only from 3.11.
- [stdlib-only](pages/stdlib-only.md) — category: decision | ledger-cli depends only on the Python standard library. Runtime dependencies were rejected to keep installs trivial.
- [utc-timestamps](pages/utc-timestamps.md) — category: decision | Every timestamp is stored in UTC in ISO 8601 form ending in Z. Local-time timestamps were rejected because entries from different machines w
