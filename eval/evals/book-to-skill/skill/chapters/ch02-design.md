# Chapter 2: Design Intent and System Architecture

## Core Idea
This chapter defines the architectural boundaries, primary goals, and operational philosophy of **dolios**. It establishes dolios not as a monolithic IDE or inference engine, but as a **living, scored catalog** and a **reproducible operator stack** designed to track, categorize, rank, and integrate local-first LLM development tools. The system prioritizes a "Grok-first" interface while maintaining harness-agnostic flexibility through a pluggable local runtime spine.

## Frameworks Introduced
- **The Operator Stack**: A modular deployment profile where the product shipped is the stack itself (`./dolios` onboard/stage/ship), not an end-user application. The catalog serves as the selection mechanism for this stack.
  - When to use: When building a robust, self-hosted agentic development environment that requires continuous evaluation and integration of third-party tools.
  - How: Use `./dolios setup` to detect local runtimes and bootstrap skills; use `./dolios start` to launch the active harness (defaulting to Grok) with the detected inference backend.

- **G8 Harness-Agnostic Simplicity**: A deployment model that abstracts the underlying inference engine while keeping Grok CLI as the default control plane.
  - When to use: To allow users to swap local inference backends (FreeToken, llama.cpp, Ollama) without changing their primary agent interface.
  - How: Implement a detection order for local runtimes (ADR-0014) and expose a unified CLI surface (`./dolios harness use <id>`) that maps to specific worker configurations via `LOCAL_OPENAI_BASE_URL`.

- **Slim Catalog Architecture**: A dual-format catalog strategy separating human-readable documentation from machine-readable data.
  - When to use: To maintain a lightweight, scoreable index of tools without bloating the repository with raw JSON dumps or redundant markdown.
  - How: Maintain `TOOLS.md` for scored rubric data and `data/tools.json` as a slim subset (per ADR-0015) for programmatic access, avoiding a 1:1 dump of all ~79 rows.

## Key Concepts
- **Living Catalog**: A dynamic index (`TOOLS.md`) that scores tools against a consistent rubric (Stages 0–4) rather than serving as a static "awesome list."
- **Pluggable Local Runtime**: The architectural spine (ADR-0014) that allows dolios to detect and switch between inference providers (FreeToken, llama-swap, llama-server, Ollama) based on availability.
- **Write-guard MCP**: A safety mechanism (ADR-0007) implemented to prevent agents from accidentally modifying critical system state or user secrets during operation.
- **Subtree Policy**: A strategy for embedding external code only when specific criteria in `SUBTREES.md` are met, preferring pinned SHAs and shallow clones to avoid repo bloat.
- **Process Model**: A mandatory workflow for agents requiring them to consult Design, ADRs, and Open Questions before making architectural changes or recording new decisions.

## Mental Models
- **Think of the Catalog as a Filter, not a Repository**: The catalog is the mechanism for *choosing* pieces for the operator stack, not the end-user surface itself. If another project does this better, dolios stops and adopts it (No Reinvention Principle).
- **Use "Detection Order" when managing local inference**: Treat local runtimes as a priority queue (FreeToken → llama-swap → llama-server → Ollama) rather than a fixed configuration; the system adapts to what is running on the host.
- **Think of ADRs as the "Why" and TODOs as the "What"**: Settled architectural decisions live in ADRs (including rejected paths); day-to-day work lives in TODOs. Agents must read both before acting.

## Anti-patterns
- **Monorepo Bloat**: Embedding large inference engines or full IDE products directly into the repo. Instead, use pins and rare subtree embeddings only when necessary.
- **Secret Storage**: Storing user secrets (`auth.json`, API keys, session DBs) in the repository. The repo may ship config fragments but must never hold credentials.
- **Static "Awesome List"**: Maintaining an exhaustive list of tools without scoring or pipeline value. All entries must be integrated into the evaluation rubric (Stages 1–4).
- **Monoculture Enforcement**: Forcing a single commercial harness. While Grok is the default, the system supports multiple slots (freetoken, opencode, hermes, claude-code, etc.) and allows switching via `./dolios harness use`.

## Code Examples *(technical books only — omit if BOOK_TYPE=text)*
```bash
# 1. Bootstrap the environment and detect local runtime
./dolios setup

# 2. Check status (honest reporting: ready | partial | stub | missing)
./dolios status

# 3. Start the operator stack with default harness (Grok) + detected inference
./dolios start

# 4. Switch to a different harness if scored higher for a specific task
./dolios harness use <id>
```
- **What it demonstrates**: The G8 deployment profile's simplicity: a bare clone can become a fully functional operator environment in three commands, with automatic runtime detection.

## Reference Tables *(technical books only — omit if primary goal is text)*
### Inference Detection Order (ADR-0014)
| Priority | Runtime | Default Port | Notes |
|----------|---------|--------------|-------|
| 1 | FreeToken (`ft`) | :1919 | Preferred local worker |
| 2 | llama-swap | :9292 | Shimmy optional |
| 3 | llama-server | :8080 | Standard cpp backend |
| 4 | Ollama | :11434 | Fallback adapter |

### System Layers and Responsibilities
| Layer | Location | Role |
|-------|----------|------|
| Process | `docs/` | Design, ADR, TODO, Open Questions |
| Catalog Methodology | `CATEGORIZATION.md`, `SUBTREES.md` | Scoring rubric and subtree policy |
| Catalog Content | `TOOLS.md`, `data/tools.json`, `sources/` | Scored tool data and intake sources |
| Integration Packages | `bootstrap/`, `pipelines/`, `examples/` | Run/replay stack pieces |
| External Tools | Pins / rare `tools/` embeds | Upstream code not owned by dolios |

### Process Artifacts for Agents
| Artifact | Path | Holds |
|----------|------|-------|
| Design | `docs/DESIGN.md` | Goals, shape, boundaries |
| Architecture Map | `docs/ARCHITECTURE.md` | Current structural snapshot |
| ADR | `docs/adr/` | Settled *why* (including rejected alternatives) |
| TODO | `docs/TODO.md` | Ordered next steps |
| Open Questions | `docs/OPEN_QUESTIONS.md` | Unsettled TBDs |

## Key Takeaways
1. **Grok is Default, Not Mandatory**: The system is designed around Grok CLI as the primary interface (ADR-0002), but the architecture supports pluggable harnesses via a unified detection and launch layer.
2. **Catalog Drives Integration**: The value of dolios lies in its ability to score tools and recommend integration combos (G1–G3), not just list them. Use `CATEGORIZATION.md` rubrics for consistency.
3. **Process is Mandatory for Agents**: Agents must follow the "Read before design changes" rule: consult Design, ADRs, and Open Questions before acting. Architectural pivots must be recorded as ADRs with rationale and rejected paths.
4. **Lean by Design**: Prefer pinned SHAs and shallow clones over embedding code. The goal is a reproducible operator stack, not a monorepo of dependencies.
5. **Honest Status Reporting**: `./dolios status` provides honest feedback (`ready | partial | stub | missing`). "Missing" is distinct from "partial," ensuring operators know exactly what needs attention.

## Connects To
- **Ch 1 (Vision)**: This chapter operationalizes the vision of a "living, scored catalog" by defining the specific goals (G1–G8) and system shape required to achieve it.
- **ADR-0012 (Simple Launch)**: Provides the detailed rationale for the G8 deployment profile and the `./dolios` CLI surface.
- **ADR-0014 (Pluggable Local Inference)**: Defines the technical spine for runtime detection and switching, enabling the harness-agnostic simplicity described in G8.
- **CATEGORIZATION.md**: The rubric used to maintain the "Living Catalog" (G2), ensuring tiers S/A/B/C remain comparable over time.
