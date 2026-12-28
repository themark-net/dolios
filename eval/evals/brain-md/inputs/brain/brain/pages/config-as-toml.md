---
id: config-as-toml
title: "Store configuration as TOML, not YAML"
category: decision
status: active
created: "2026-12-28T03:01:14"
updated: "2026-12-28T03:01:14"
---

<!-- compiled_truth -->
Configuration lives in ledger.toml and is read with the standard library tomllib. YAML was rejected because it needs a third-party parser.


## Timeline

- time: 2026-12-28T03:01:14
  kind: decision
  summary: no third-party parser
  source: created via brain create-page
  affects: [config-as-toml]

- time: 2026-12-28T03:01:14
  kind: decision
  summary: decision recorded
  source: brain update-truth
  affects: [config-as-toml]
