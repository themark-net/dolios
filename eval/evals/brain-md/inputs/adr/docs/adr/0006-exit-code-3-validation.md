# ADR-0006: Exit with code 3 on validation errors

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

Validation errors exit with code 3. Exit code 1 is reserved for unexpected internal errors and exit code 2 for usage errors.

## Rationale

Distinguish error classes.

## Consequences

Future work follows this decision.
