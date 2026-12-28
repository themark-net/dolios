# ADR-0010: Write logs to stderr, keep stdout for data

- **Date:** 2026-12-20
- **Status:** Accepted

## Context

ledger-cli needed a settled choice here.

## Decision

Log and diagnostic messages go to stderr. stdout carries only command output so it can be piped.

## Rationale

Pipeable stdout.

## Consequences

Future work follows this decision.
