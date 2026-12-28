---
id: append-only-ledger
title: Keep the ledger append-only
category: decision
status: active
created: "2026-12-28T03:01:14"
updated: "2026-12-28T03:01:14"
---

<!-- compiled_truth -->
The ledger file is append-only. Corrections are new reversing entries. Editing or deleting past entries was rejected because the history must stay auditable.


## Timeline

- time: 2026-12-28T03:01:14
  kind: decision
  summary: auditable history
  source: created via brain create-page
  affects: [append-only-ledger]

- time: 2026-12-28T03:01:14
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [append-only-ledger]
