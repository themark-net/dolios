---
name: dolios-product-docs
description: "Knowledge base from \"Dolios Product Docs\" by Dolios Team. Use when applying Dolios frameworks for local inference detection, operator stack management, living catalog scoring, or evaluating tools via the 5-phase pipeline."
---

<!-- argument-hint: [topic, framework name, or chapter number] -->

# Dolios Product Docs
**Author**: Dolios Team | **Pages**: ~3 chapters | **Chapters**: 3 | **Generated**: 2026-12-28

## How to Use This Skill

- **Without arguments** — load core frameworks for reference
- **With a topic** — ask about `detection`, `scoring`, or another indexed topic; I find and read the relevant chapter
- **With chapter** — ask for `ch01`; I load that specific chapter
- **Browse** — ask "what chapters do you have?" to see the full index

When you ask about a topic not covered in Core Frameworks below, I will read
the relevant chapter file before answering.

---

## Core Frameworks & Mental Models

### 1. Local Inference Detection (ADR-0014)
**Use First-Live-Wins when configuring local inference.** Do not use complex configuration files; let the system detect availability dynamically.
- **Priority Order**: FreeToken (spine, :1919) → llama-swap (:9292) → llama-server (:8080) → Ollama (:11434).
- **Shimmy**: Optional last; excluded from free-forever candidate list.
- **Why**: Ensures deterministic behavior and avoids config bloat. The first "live" engine wins.

### 2. Operator Loop (G8 Deployment Profile)
**Use the standard lifecycle for managing the LLM tooling environment.**
- **Sequence**: `setup` → `start`/`up` (inference + env-stage + active harness) → `stage` → `ship`.
- **Missing Components**: If Grok is missing, trigger install/login prompts or fallback to next ready adapter.
- **Honest Stubs**: Incomplete features must exit with code 2 and an issue pointer. Never fail silently.

### 3. Living Catalog Architecture
**Think of the catalog as a filter, not a repository.** It drives integration recommendations, not just listing tools.
- **Dual Format**: `TOOLS.md` (human-readable scored rubric) + `data/tools.json` (slim machine subset).
- **No Reinvention**: If another project does this better, adopt it. Do not maintain a static "awesome list."
- **Triple-Write Integrity**: Scoring updates must simultaneously update `TOOLS.md`, `data/tools.json`, and source notes.

### 4. 5-Phase Evaluation Pipeline
**Use as a funnel for triaging new tools.** Prevents premature integration and resource waste.
1. **Triage Gate**: Must be local/self-hosted, open-source/reproducible, and fit the pipeline.
2. **Cataloging**: Intake into sources.
3. **Scoring**: Apply appropriate rubric (Standard vs. Autonomous AI Company).
4. **Integration Feasibility**: Map to Integration Depth (I0-I4).
5. **Implementation**: Empirical validation via `make eval-golden` or smoke tests.

### 5. Supersede Candidate Logic
**Use as a redundancy detector.** If a new tool covers two or more suite parts (track, catalog, evaluate, integrate) at partial/full coverage:
- Tag `#supersede-candidate`.
- Add to `data/supersede-watchlist.json`.
- Run `python3 scripts/supersede_check.py`.

### 6. Process Model (Read Before Design)
**Use for any architectural change.** Agents must consult `DESIGN.md`, ADRs, and Open Questions before acting.
- **Decision Authority**: `adr/` holds binding decisions that override `DESIGN.md`.
- **Anti-Pattern**: Parallel decision logs outside `docs/adr/` fragment authority.

### 7. Scoring Rubrics
**Prefer Standard Tool Rubric for single tools; use Autonomous AI Companies Rubric for multi-agent orgs.**
- **Standard (1-5)**: Relevance, Integration Ease, Reproducibility, Unique Value. Priority: S/A/B/C.
- **Autonomous AI Companies (Weighted)**: Org Design (20%), Autonomy (20%), Memory (15%), Safety (15%), Economics (15%), Local Fit (15%). Do not collapse to standard scores.

### 8. Honest Status Reporting
**Use `./dolios status` for honest feedback.**
- Returns: `ready | partial | stub | missing`.
- "Missing" is distinct from "partial"; ensures operators know exactly what needs attention.

---

## Chapter Index

| # | Title | Key Frameworks |
|---|-------|----------------|
| [ch01](chapters/ch01-architecture.md) | Architecture Snapshot | ADR-0014, Operator Loop, Honest Stubs, Layout Map |
| [ch02](chapters/ch02-design.md) | Design Intent & System Architecture | G8 Simplicity, Living Catalog, Process Model, Detection Order |
| [ch03](chapters/ch03-evaluation-framework.md) | Evaluation Framework | 5-Phase Pipeline, Standard/Company Rubrics, Supersede Logic |

## Topic Index

- **ADR-0014** → ch01, ch02
- **Autonomous AI Companies Rubric** → ch03
- **Catalog Methodology** → ch02
- **Detection Order** → ch01, ch02
- **G8 Harness-Agnostic Simplicity** → ch02
- **Honest Stubs** → ch01, ch02
- **Integration Depth (I0-I4)** → ch03
- **Living Catalog** → ch02
- **Operator Loop** → ch01, ch02
- **Process Model** → ch02
- **Standard Tool Rubric** → ch03
- **Supersede Candidate** → ch03
- **Triage Gate** → ch03
- **Triple-Write** → ch03

## Supporting Files

- [glossary.md](glossary.md) — all key terms with definitions
- [patterns.md](patterns.md) — all techniques and design patterns
- [cheatsheet.md](cheatsheet.md) — quick reference tables and decision guides
- Full text: `ARCHITECTURE.md, DESIGN.md, evaluation-framework.md` — grep it for depth the chapter files omit (local extraction, not shipped)

---

## Scope & Limits

This skill covers the book content only. For hands-on implementation in your codebase,
combine with project-specific tools. For topics beyond this book, check related skills
or ask the agent directly.
