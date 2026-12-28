# ADR-0007: Tests never use the network

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

The test suite never opens network connections. Network fixtures were rejected so tests run offline and deterministically.

## Rationale

Offline deterministic tests.

## Consequences

Future work follows this decision.
