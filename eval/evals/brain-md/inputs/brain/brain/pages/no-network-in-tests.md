---
id: no-network-in-tests
title: Tests never use the network
category: decision
status: active
created: "2026-12-28T03:01:14"
updated: "2026-12-28T03:01:14"
---

<!-- compiled_truth -->
The test suite never opens network connections. Network fixtures were rejected so tests run offline and deterministically.


## Timeline

- time: 2026-12-28T03:01:14
  kind: decision
  summary: offline deterministic tests
  source: created via brain create-page
  affects: [no-network-in-tests]

- time: 2026-12-28T03:01:14
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [no-network-in-tests]
