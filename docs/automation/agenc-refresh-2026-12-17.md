# AgenC card refresh, 2026-12-17

Public catalog note. Operator records stay in the private ops repo.

## Upstream read (2026-12-17)

- Repo: tetsuo-ai/agenc-core, MIT, default branch `main`.
- Pin: `main` head `53490e1f687803b6071c78d875b6e410049ce1f4` (2026-12-16 01:42 PT, "Support DeepSeek V4.1 Flash-1214").
  The previous card pin was `126ee5b793a6aaa8edbbd9c0cbdbead5bcb938f1` (0.19.32, 2026-11-07). `main` is 333 commits ahead of it.
- Latest published version: 0.19.38, tag `agenc-v0.19.38` at `647d4c4a40ea673badd56c36ef73d5540042e30c`
  (published 2026-11-18 02:18 PT). npm `@tetsuo-ai/agenc` latest is 0.19.38.
- Description (upstream): "Our goal is to multiply model capability per dollar of inference. AgenC is an open source
  framework that improves how any model plans, uses tools and checks its work." AgenC Core is a terminal coding agent
  that works with any model provider.
- Activity: 149 stars, 21 forks, 183 open issues and PRs, last push 2026-12-16. Not archived.
- Upstream claims, not verified here: 84.5% on Terminal-Bench 2.1 with DeepSeek V4.1 Flash for $27; winner of the
  Pump.fun Build in Public Solana Hackathon.

## References

- https://github.com/tetsuo-ai/agenc-core
- https://github.com/tetsuo-ai/agenc-core/commit/53490e1f687803b6071c78d875b6e410049ce1f4
- https://github.com/tetsuo-ai/agenc-core/releases/tag/agenc-v0.19.38
- https://github.com/tetsuo-ai/agenc-core/blob/53490e1f687803b6071c78d875b6e410049ce1f4/README.md
- https://www.npmjs.com/package/@tetsuo-ai/agenc
- https://get.agenc.ag/terminal-bench/

## Stage

The card stays I0 with tier ceiling I0, posture reference_only, per ADR-0010 (superseded in posture by ADR-0013; see docs/automation/adr-enforcement-audit-2026-12-18.md). The refresh changes facts only
(pin, version, features, references). It does not change the judgment fields.

## Pipeline (2026-12-17)

- `catalog_fit_triage.py triage agenc` (qwen3.6:35b, not written): `skip_install`, confidence 0.95. R-catalog-fit caps the card at I1 and blocks launch.
- `catalog_auto_raise.py --launch-check agenc`: `skip`, R-catalog-fit. No eval lane was started.
- `catalog_apply_verdict.py --card data/stages/agenc.json --verdict eval/evq1107/agenc/VERDICT.json`: `STAY I0`, value_gate fail, modularity_gate pass. Card unchanged by apply.
- `catalog_auto_raise.py --slug agenc`: `skip`, R-value-gate: value_gate fail. Ceiling stays I0.
- Gates: catalog_check, check_catalog_scores, check_untrusted_text, check_public_paths pass; stage, promotion, and verdict test modules pass.
- Next: a ceiling raise needs a new verdict whose value_gate passes. ADR-0010 keeps AgenC reference only (superseded in posture by ADR-0013).
