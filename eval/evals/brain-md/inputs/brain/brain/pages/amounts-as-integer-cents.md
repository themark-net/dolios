---
id: amounts-as-integer-cents
title: Store amounts as integer cents
category: decision
status: active
created: "2026-12-28T03:01:14"
updated: "2026-12-28T03:01:14"
---

<!-- compiled_truth -->
Amounts are stored and summed as integer cents. Floating point was rejected because rounding errors accumulate across entries.


## Timeline

- time: 2026-12-28T03:01:14
  kind: decision
  summary: avoid rounding errors
  source: created via brain create-page
  affects: [amounts-as-integer-cents]

- time: 2026-12-28T03:01:14
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [amounts-as-integer-cents]
