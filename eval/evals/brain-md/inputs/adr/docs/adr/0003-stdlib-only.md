# ADR-0003: Use only the Python standard library

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

ledger-cli depends only on the Python standard library. Runtime dependencies were rejected to keep installs trivial.

## Rationale

Trivial installs.

## Consequences

Future work follows this decision.
