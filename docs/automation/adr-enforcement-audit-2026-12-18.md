# ADR enforcement audit (2026-12-18)

Scope: every ADR in docs/adr/, traced to card intents, ceilings and notes, promotion rules, scripts, checks, tests, TOOLS.md, TODO, bootstrap/integration dirs, docs/ops, and the supersede watchlist. Mark asked that ADRs be enforced by machine, not memory, so this change also adds scripts/check_adr_refs.py.

## Findings

| ADR | What it decided | Where enforced | Overreach found | Fix | Commit |
|---|---|---|---|---|---|
| 0010 Reject AgenC as primary runtime | AgenC is not the primary or default runtime; Grok CLI + agent-cage stay defaults; AgenC stays catalog reference/watch. Superseded by 0013 on 2026-07-27. | AgenC card (intent demoted_adr0010, ceiling I0, before a5426a45), TOOLS.md AgenC note, bootstrap/agenc, integration/agenc, setup-local-agent-env.py, DEPLOY.md, cage grok overlay README, evaluation-framework, scoring-summary, TODO T-0046, supersede-watchlist ("ADR-0010 stands"), hermes-feedback PORT/SKILL, auto-company entry | The file still said "Accepted" while the index said superseded. Docs kept enforcing a superseded posture. "Not primary" in TOOLS.md became posture reference_only, which capped the ceiling at I0. | Status set to Superseded by ADR-0013 plus a dated scope note. Every live citation now also cites ADR-0013. TOOLS.md note says "Not primary; optional scored component (ADR-0013 ...)". a5426a45 moved the AgenC card to ceiling I2 and made reference_only cap at I2. | this commit |
| 0013 Optional operator TUIs | AgenC full surface is a first-class optional scored component; defaults unchanged; ADR-0010 posture superseded. | Only docs/adr. Nothing outside the ADR dir cited it before this audit. | Consequences ("remove hard demotion language") were never applied, so 0010 enforcement stayed in place. | Dated scope note. Citations updated to ADR-0013. | this commit |
| 0012 Voice half-duplex local-first | No cloud full-duplex as the primary voice path. Pipecat, LiveKit, Hermes voice, freeapp are "catalog-only (no primary install)". | tests/test_voice_stage0_ref.py pinned the Pipecat and LiveKit cards at I0 and ref_only. ref_only put Pipecat in the eval queue as a read-only ref row, although its fit verdict is "fit". | "No primary install" was enforced as a permanent I0 lock. | Dated scope note. The test keeps the Stage-0 receipt checks and the absent catalog rows, and no longer pins stage or intent. Pipecat and LiveKit intent ref_only -> awareness, with non_goal "primary voice runtime". Stage stays I0 on their own Stage-0 FAIL receipts. Pipecat queue mode ref -> trial. | this commit |
| 0012 Simple harness-agnostic launch | ./dolios launch surface. | README, AGENTS, Makefile, docs | None. The ID is shared with the voice ADR; noted in the voice ADR. | none | - |
| 0001-0009, 0011, 0014, 0015, 0016, 0019 | Process layout, Grok primary, pins, bootstrap, light process, profiles, write-guard, one-shot, skill ports, hybrid surfaces, inference spine, slim JSON, Jev, Phoenix | docs, scripts | None found. 0011's inference spine is correctly superseded by 0014, and Ollama stays an adapter. 0011's "Hermes catalog/watch only" is not enforced as a block. | none | - |

## Non-ADR bottlenecks

| Item | Found | Fix |
|---|---|---|
| docs/ops/INTEGRATE.md | Said a ceiling below I3 "needs the operator ... Ask the operator". integrate_intake.py prints the failing rule IDs and says "Nobody signs off". | Doc now matches the script. |
| Hermes Teammates exclusion | "Blocked until Hermes is wired as Dolios bot interface". The interface is wired as opt-in (DOLIOS_BOT_INTERFACE=hermes, dolioslib/bot_interface.py). But the plugin needs Hermes >= 0.21.4 and the nimo host Hermes is 0.16.0. | Narrowed, not cleared: still excluded, with the real reason (version). Card intent blocked_on_hermes_wiring -> awareness, next_gate updated. |
| Graphify | Decision note (not an ADR) says "catalog + comparison only until" a head-to-head. Ceiling came from "catalog reference only". | No change needed. a5426a45 made reference_only cap at I2, and the card's own 2026-11-07 probe result keeps it at I0. |

## Machine check

scripts/check_adr_refs.py, wired into scripts/catalog_check.py and the eval-structural CI workflow, with behavior test tests/test_check_adr_refs.py:

1. Each ADR file's Status header must agree with its docs/adr/README.md row on superseded or not, and on the successor. Rows match by file name because 0012 is shared.
2. A card, rule, data file, TOOLS.md row, watchlist entry, or doc that cites a fully superseded ADR must also cite its successor. Partly superseded ADRs (status starts with Accepted) are not enforced. Historical records under eval/, pipelines/ and docs/automation/ are not scanned.
3. A card whose tier_ceiling is below its catalog-tier rule ceiling (S I3, A/B I1, C I0) and that cites an ADR must carry ceiling_scope {adr, scope, caps} or a ceiling_reason that cites the ADR.

## Cards changed

- pipecat, livekit: intent ref_only -> awareness. Stage stays I0. No ceiling set.
- hermes-teammates: intent blocked_on_hermes_wiring -> awareness. Still excluded, with a narrowed reason.
- agenc: not touched here (a5426a45 set ceiling I2).
