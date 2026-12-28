# ADR-0008: Keep the ledger append-only

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

The ledger file is append-only. Corrections are new reversing entries. Editing or deleting past entries was rejected because the history must stay auditable.

## Rationale

Auditable history.

## Consequences

Future work follows this decision.
