# ADR-0002: Store amounts as integer cents

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

Amounts are stored and summed as integer cents. Floating point was rejected because rounding errors accumulate across entries.

## Rationale

Avoid rounding errors.

## Consequences

Future work follows this decision.
