# Chapter 2: Design — dolios

## Core Idea
This chapter defines the architectural boundaries, primary goals, and process model for **dolios**, a system designed to maintain a living, scored catalog of local-first LLM development tools and provide a reproducible operator stack. The core philosophy is "no reinvention": the system tracks, categorizes, ranks, and integrates existing tools rather than building new ones, using **Grok CLI** as the primary interface and **MCP-style code memory** for state management.

## Frameworks Introduced
- **The Operator Stack (`./dolios`)**: A unified surface for onboarding, staging, and shipping local LLM pipelines. It abstracts the complexity of individual tool configurations into a single command-line interface.
  - When to use: When setting up a local-first agentic development environment that requires consistent evaluation and integration of multiple tools.
  - How: Use `./dolios setup` to detect runtime and install skills, `./dolios status` to verify readiness, and `./dolios start` to launch the default harness (Grok) with the detected local inference backend.

- **Harness-Agnostic Inference Detection**: A prioritized detection order for local LLM runtimes that allows dolios to work with various backends without hardcoding dependencies.
  - When to use: To ensure the operator stack functions regardless of which specific local inference engine (FreeToken, llama.cpp, Ollama) is installed on the host machine.
  - How: The system checks for running instances in this order: FreeToken (`ft` :1919) → llama-swap (:9292) → llama-server (:8080) → Ollama (:11434). It uses `LOCAL_OPENAI_BASE_URL` to route requests to the detected worker.

- **The Catalog Methodology**: A structured approach to evaluating tools using a scored catalog (`TOOLS.md`) and a machine-readable subset (`data/tools.json`).
  - When to use: To objectively compare local LLM tools and decide which ones to integrate into the operator stack.
  - How: Tools are categorized using `CATEGORIZATION.md` rubrics (Stages 0–4) and scored. The catalog is not a dump but a slim, actionable subset defined by ADR-0015.

## Key Concepts
- **Living Catalog**: A dynamic repository (`TOOLS.md`) that scores and categorizes tools over time, rather than a static list.
- **Operator Stack**: The deliverable product of dolios: a bootstrapped environment containing skills, MCP memory, and configuration for local agentic development.
- **Write-guard MCP**: A mechanism (ADR-0007) that enforces safety boundaries on agent write operations within the catalog or system files.
- **Subtree Policy**: A rule for embedding external code; large upstream runtimes are pinned via SHA or shallow clone rather than forked, unless specific criteria in `SUBTREES.md` are met.
- **G8 (Simple Deploy Path)**: The goal of achieving a bare-clone-to-running state with minimal configuration steps (`./dolios setup` → `./dolios start`).

## Mental Models
- **Think of dolios as a "Router" not a "Factory"**: It does not build LLMs; it routes traffic between existing local inference engines and agent harnesses, selecting the best path based on scored availability.
- **Use the Catalog as a Decision Lens**: View `TOOLS.md` not as documentation, but as a ranked decision matrix that informs which tools are safe to integrate into the operator stack.
- **Think of ADRs as "Legal Precedents"**: Architecture Decision Records (ADRs) are immutable records of *why* a path was chosen and others were rejected; they prevent agents from re-litigating settled decisions.

## Anti-patterns
- **Monorepo Bloat**: Embedding large inference engines or full IDE products directly into the repo. This violates the "lean tracking" goal (G6) and increases maintenance burden.
- **Secret Storage in Repo**: Storing `auth.json`, API keys, or session DBs within the repository. External ownership boundaries strictly forbid this to prevent security leaks.
- **Monoculture Enforcement**: Forcing a single commercial harness (e.g., only Claude Code). The system supports multiple slots (freetoken, ollama, grok, etc.) with Grok as default only.
- **Exhaustive "Awesome List" Coverage**: Attempting to catalog every tool without scoring or pipeline value. The focus is on *integration readiness*, not comprehensive listing.

## Code Examples *(technical books only — omit if BOOK_TYPE=text)*
```bash
# 1. Detect local runtime and install necessary skills/configs
./dolios setup

# 2. Check the honesty of the current state
# Output: ready | partial | stub | missing
./dolios status

# 3. Start the operator environment with default harness (Grok)
# This triggers inference detection, env-staging, and launches Grok
./dolios start

# 4. Switch to a different harness if needed (e.g., Ollama)
./dolios harness use ollama
```
- **What it demonstrates**: The G8 goal of simple, sequential deployment and the ability to switch between detected local inference backends seamlessly.

## Reference Tables *(technical books only — omit if primary text)*
### Inference Detection Order (ADR-0014)
| Priority | Runtime | Port | Notes |
|----------|---------|------|-------|
| 1 | FreeToken (`ft`) | :1919 | Preferred lightweight option |
| 2 | llama-swap | :9292 | Proxy-based swap |
| 3 | llama-server | :8080 | Direct cpp server |
| 4 | Ollama | :11434 | Standard local API |

### Process Artifact Roles
| Artifact | Path | Purpose |
|----------|------|---------|
| Design | `docs/DESIGN.md` | Goals, shape, boundaries (this doc) |
| Architecture Map | `docs/ARCHITECTURE.md` | Current structural snapshot |
| ADR | `docs/adr/` | Settled *why* and rejected alternatives |
| TODO | `docs/TODO.md` | Ordered next steps |
| Open Questions | `docs/OPEN_QUESTIONS.md` | Unsettled TBDs |

## Worked Example *(DEPTH=study only — omit for DEPTH=reference)*
**Scenario**: A developer clones the dolios repo on a fresh machine that has **Ollama** installed but no other LLM runtimes. They want to start using Grok CLI with local inference.

**Step 1: Initialization (`./dolios setup`)**
The command runs environment detection. It scans for ports :1919, :9292, :8080, and :11434. It finds Ollama on :11434. It installs necessary skills and configures `LOCAL_OPENAI_BASE_URL` to point to `http://localhost:11434/v1`.

**Step 2: Verification (`./dolios status`)**
Output: `ready`. The system confirms that the default harness (Grok) is available and the local worker (Ollama) is detected.

**Step 3: Execution (`./dolios start`)**
The command launches Grok CLI. When the agent needs to run a local model, it routes the request through `LOCAL_OPENAI_BASE_URL` to Ollama.

**Contrast with Missing Runtime**: If no runtime were found, `./dolios status` would return `missing`. The user would then need to install FreeToken or llama.cpp before `./dolios start` could function effectively for local inference.

## Key Takeaways
1. **Grok is Default, Not Exclusive**: While Grok CLI is the primary interface, the system is designed to attach any harness that scores higher for a specific task, using a pluggable slot system.
2. **Process is Mandatory for Agents**: Agents must read `DESIGN.md`, open ADRs, and Open Questions *before* making design changes to avoid re-litigating settled architecture decisions.
3. **Catalog is Slim by Design**: `data/tools.json` is a machine subset of `TOOLS.md`, not a 1:1 dump. It is optimized for programmatic evaluation, not human reading.
4. **External Ownership Boundaries are Strict**: The repo may pin or score external tools but must never store their secrets, fork large runtimes, or claim ownership of third-party IP.
5. **Simplicity via Abstraction**: The `./dolios` CLI abstracts the complexity of environment variables, port detection, and skill installation into three core commands: `setup`, `status`, `start`.

## Connects To
- **Ch 1 (Vision)**: This chapter operationalizes the vision by defining the *how* (operator stack) and *what* (catalog) to achieve the "Track · Categorize · Rank · Integrate" goal.
- **ADR-0012 (Simple Launch)**: Provides the detailed architectural justification for the G8 deploy path and harness-agnostic detection logic.
- **CATEGORIZATION.md**: Defines the rubric used by the Catalog Methodology to score tools, which directly informs the "Living Catalog" framework.
