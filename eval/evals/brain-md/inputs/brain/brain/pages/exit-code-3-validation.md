---
id: exit-code-3-validation
title: Exit with code 3 on validation errors
category: decision
status: active
created: "2026-12-28T03:01:14"
updated: "2026-12-28T03:01:14"
---

<!-- compiled_truth -->
Validation errors exit with code 3. Exit code 1 is reserved for unexpected internal errors and exit code 2 for usage errors.


## Timeline

- time: 2026-12-28T03:01:14
  kind: decision
  summary: distinguish error classes
  source: created via brain create-page
  affects: [exit-code-3-validation]

- time: 2026-12-28T03:01:14
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [exit-code-3-validation]
