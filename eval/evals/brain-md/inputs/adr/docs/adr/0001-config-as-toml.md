# ADR-0001: Store configuration as TOML, not YAML

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

Configuration lives in ledger.toml and is read with the standard library tomllib. YAML was rejected because it needs a third-party parser.

## Rationale

No third-party parser.

## Consequences

Future work follows this decision.
