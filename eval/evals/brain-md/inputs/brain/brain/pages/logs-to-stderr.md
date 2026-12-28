---
id: logs-to-stderr
title: "Write logs to stderr, keep stdout for data"
category: decision
status: active
created: "2026-12-28T03:01:15"
updated: "2026-12-28T03:01:15"
---

<!-- compiled_truth -->
Log and diagnostic messages go to stderr. stdout carries only command output so it can be piped.


## Timeline

- time: 2026-12-28T03:01:15
  kind: decision
  summary: pipeable stdout
  source: created via brain create-page
  affects: [logs-to-stderr]

- time: 2026-12-28T03:01:15
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [logs-to-stderr]
