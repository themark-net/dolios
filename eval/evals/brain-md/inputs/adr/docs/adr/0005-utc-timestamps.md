# ADR-0005: Record timestamps in UTC with a Z suffix

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

Every timestamp is stored in UTC in ISO 8601 form ending in Z. Local-time timestamps were rejected because entries from different machines would not sort correctly.

## Rationale

Sortable across machines.

## Consequences

Future work follows this decision.
