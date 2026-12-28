---
id: utc-timestamps
title: Record timestamps in UTC with a Z suffix
category: decision
status: active
created: "2026-12-28T03:01:14"
updated: "2026-12-28T03:01:14"
---

<!-- compiled_truth -->
Every timestamp is stored in UTC in ISO 8601 form ending in Z. Local-time timestamps were rejected because entries from different machines would not sort correctly.


## Timeline

- time: 2026-12-28T03:01:14
  kind: decision
  summary: sortable across machines
  source: created via brain create-page
  affects: [utc-timestamps]

- time: 2026-12-28T03:01:14
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [utc-timestamps]
