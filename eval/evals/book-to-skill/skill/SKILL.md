---
name: dolios-product-docs
description: "Knowledge base from \"Dolios Product Docs\" by Dolios Team. Use when applying dolios frameworks for local-first LLM tooling, operator stack setup, inference detection, or evaluating tools via the 5-phase pipeline."
---

<!-- argument-hint: [topic, framework name, or chapter number] -->

# Dolios Product Docs
**Author**: Dolios Team | **Pages**: ~3 | **Chapters**: 3 | **Generated**: 2026-12-28

## How to Use This Skill

- **Without arguments** — load core frameworks for reference
- **With a topic** — ask about `inference`, `catalog`, or another indexed topic; I find and read the relevant chapter
- **With chapter** — ask for `ch01`; I load that specific chapter
- **Browse** — ask "what chapters do you have?" to see the full index

When you ask about a topic not covered in Core Frameworks below, I will read
the relevant chapter file before answering.

---

## Core Frameworks & Mental Models

### 1. The Operator Stack (`./dolios`)
**Use when**: Setting up or managing a local-first agentic development environment.
**How**: Use `./dolios` as the unified conductor, not the orchestra. It orchestrates environment detection, skill installation, and harness launching without containing the heavy inference logic itself.
- **G8 Goal**: Achieve bare-clone-to-running state with minimal config: `./dolios setup` → `./dolios start`.
- **Mental Model**: Think of `./dolios` as a router that selects paths between existing local engines and agent harnesses, not a factory building new ones.

### 2. Local Inference Detection (ADR-0014)
**Use when**: Initializing the operator environment (`./dolios start` or `up`) to determine which local model server is available.
**How**: Execute a sequential "First Live Wins" check. The system does not vendor engines; it detects what is already running on the host.
- **Priority Order**:
  1. FreeToken (`ft`) on port :1919 (Preferred lightweight spine)
  2. llama-swap on port :9292 (Proxy-based swap)
  3. llama-server on port :8080 (Direct cpp server)
  4. Ollama on port :11434 (Standard local API adapter)
- **Rule**: If no engine is found, the system exits with code 2 and an issue pointer (e.g., `T-0103`). It does not force a specific engine or fall back to cloud by default.

### 3. Honest Stubbing
**Use when**: A required harness or adapter is missing or incomplete.
**How**: Return exit code 2 with a specific issue pointer rather than failing silently or crashing. This maintains transparency about system state.
- **Anti-pattern**: Silent failures or crashes that leave the user unaware of degraded functionality.

### 4. The Catalog Methodology
**Use when**: Objectively comparing local LLM tools and deciding which to integrate.
**How**: Use `TOOLS.md` (human-readable) and `data/tools.json` (machine-readable subset) as a ranked decision matrix, not just documentation.
- **Living Catalog**: Tools are scored and categorized over time (Stages 0–4).
- **Slim Subset**: `data/tools.json` is optimized for programmatic evaluation, not a 1:1 dump of `TOOLS.md`.
- **Triple-write**: Scoring updates must sync `TOOLS.md`, `data/tools.json`, and source notes simultaneously.

### 5. The 5-Phase Evaluation Pipeline
**Use when**: Triageing, scoring, or integrating any new tool into the Grok ecosystem.
**How**: Execute strictly: Triage → Cataloging → Scoring → Feasibility → Implementation. Stop if Phase 0 fails relevance/open-source criteria.
- **Standard Tool Rubric (1-5 Scale)**: For single-agent/utility tools. Scores Relevance, Integration Ease, Reproducibility, Unique Value. Priority: S (Act), A (Plan), B (Reference), C (Awareness).
- **Autonomous AI Companies Rubric**: For multi-agent simulations (org + personas + consensus). Uses weighted dimensions (Org Design 20%, Autonomy 20%, etc.). Never collapse these into standard scores.

### 6. Supersede Candidate Logic
**Use when**: During Phase 0 Triage to identify potential infrastructure replacements.
**How**: If a tool covers ≥2 parts of the existing suite (track, catalog, evaluate) at partial/full coverage, tag `#supersede-candidate` and add to `data/supersede-watchlist.json`.
- **Mental Model**: Treat these as incumbents, not just additions.

### 7. Pattern Extraction (for Complex Tools)
**Use when**: Integrating multi-agent systems or complex autonomous companies.
**How**: Extract structural patterns (personas, consensus baton, pre-mortem checklists) rather than attempting full daemon adoption.
- **Why**: Reduces bloat and maintenance burden while capturing value without runtime dependency.

### 8. Governance & Authority
**Use when**: Making architectural changes or integrating new components.
**How**: All changes must pass through Architecture Decision Records (ADRs) in `adr/`.
- **Design Authority**: `[DESIGN.md]` governs boundaries and goals.
- **Decision Authority**: `adr/README.md` records settled *why* and rejected alternatives.
- **Anti-pattern**: Parallel decision logs or re-litigating settled ADRs.

---

## Chapter Index

| # | Title | Key Frameworks |
|---|-------|----------------|
| [ch01](chapters/ch01-architecture.md) | Architecture Snapshot | Local Inference Detection, Honest Stubbing, Product Loop Lifecycle |
| [ch02](chapters/ch02-design.md) | Design Principles | Operator Stack, Catalog Methodology, Subtree Policy, G8 Deploy Path |
| [ch03](chapters/ch03-evaluation-framework.md) | Evaluation Framework | 5-Phase Pipeline, Standard/Autonomous Rubrics, Supersede Logic |

## Topic Index

- **ADR (Architecture Decision Record)** → ch1, ch2
- **Autonomous AI Company Rubric** → ch3
- **Catalog Methodology** → ch2, ch3
- **FreeToken** → ch1, ch2
- **G8 Simple Deploy Path** → ch2
- **Golden-task Model Eval** → ch3
- **Grok CLI** → ch2, ch3
- **Honest Stubbing** → ch1, ch2
- **Integration Feasibility Mapping** → ch3
- **LiteLLM Profiles** → ch1, ch2
- **Living Catalog** → ch2
- **llama-swap** → ch1, ch2
- **llama-server** → ch1, ch2
- **Local Inference Detection (ADR-0014)** → ch1, ch2
- **Operator Stack (`./dolios`)** → ch2
- **Pattern Extraction** → ch3
- **Product Loop Lifecycle** → ch1, ch2
- **Standard Tool Rubric** → ch3
- **SUBTREES.md** → ch2
- **Supersede Candidate** → ch3
- **TOOLS.md** → ch1, ch2, ch3
- **Triple-write** → ch3
- **Write-guard MCP** → ch2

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
