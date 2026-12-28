# ADR-0009: Require Python 3.11 or newer

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

ledger-cli requires Python 3.11 or newer, because tomllib is in the standard library only from 3.11.

## Rationale

Tomllib availability.

## Consequences

Future work follows this decision.
