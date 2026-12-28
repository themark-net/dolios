# Chapter 1: Architecture Snapshot

## Core Idea
This chapter defines the operational boundaries, data flow, and decision authority for a local-first LLM tooling catalog. It establishes `./dolios` as the primary operator surface and ADR-0014 as the governing standard for pluggable local inference, ensuring that all architectural changes are tracked via formal Architectural Decision Records rather than ad-hoc modifications.

## Frameworks Introduced
- **Local Inference Detection (ADR-0014)**: A priority-based detection mechanism for selecting a local LLM runtime.
  - When to use: Initializing the operator environment (`./dolios start` or `up`) to ensure connectivity to a local inference engine.
  - How: Execute a sequential check of available runtimes; the first "live" engine wins. The order is: FreeToken (spine), llama-swap (:9292), llama-server (:8080), Ollama. Shimmy is optional and excluded from the free-forever candidate list.
- **Operator Loop**: The standard lifecycle for interacting with the system.
  - When to use: Managing the state of the LLM tooling environment.
  - How: Follow the sequence `setup` → `start`/`up` (inference + env-stage + active harness) → `stage` → `ship`. Missing components (e.g., Grok) trigger install/login prompts or fallback to the next ready adapter. Stubs exit with code 2 and an issue pointer if incomplete.
- **Decision Authority via ADR**: The protocol for architectural change.
  - When to use: Any time layering, boundaries, or stack defaults change.
  - How: Accept an Architectural Decision Record (ADR) in `adr/`, then update both this snapshot and `DESIGN.md`.

## Key Concepts
- **Design Authority**: The document `DESIGN.md` which holds the high-level architectural vision.
- **Decision Authority**: The directory `adr/` which holds the binding decisions that override or refine the design.
- **Grok**: The default monitor harness used in the active environment stage.
- **OpenAI-Compatible Worker**: The interface standard for local inference engines, allowing them to function as interchangeable workers.
- **Honest Stubs**: Code placeholders that explicitly fail (exit 2) with a pointer to the relevant issue when a feature is not yet implemented, preventing silent failures.
- **SoT (Source of Truth)**: `TOOLS.md` and `data/tools.json` serve as the authoritative record for tool scores and catalog data.

## Mental Models
- Use **First-Live-Wins** when configuring local inference to avoid complex configuration files; let the system detect availability dynamically.
- Think of **ADR-0014** as the spine: it supersedes previous inference models (like ADR-0011) and defines the contract for all local runtime adapters.
- Use **Honest Failure** when implementing incomplete features: fail loudly with context rather than silently breaking or hanging.

## Anti-patterns
- **Parallel Decision Logs**: Creating a second decision log outside `docs/adr/` fragments authority and creates conflicting architectural truths.
- **Embedding Large Histories**: Including full upstream git histories in catalog files violates `SUBTREES.md` and bloats the repository; use references instead.
- **Secrets in Catalog**: Placing API keys or secrets in `TOOLS.md`, `data/`, or `docs/` exposes them to version control risks; these must be kept out of the catalog layer.

## Code Examples
```bash
# The standard operator loop for bringing up the environment
./dolios setup
./dolios start   # Brings up operator env, inference, and active harness
./dolios up      # Alias for start in this context

# Detecting local runtime (ADR-0014 logic)
scripts/detect-local-runtime.sh
```
- **What it demonstrates**: The CLI interface for the `./dolios` operator surface and the script used to enforce the ADR-0014 detection order.

## Reference Tables

### Layout Map
| Area | Path | Notes |
|------|------|------|
| Process | `docs/` | Design, ADR, TODO, OQ |
| Catalog | `TOOLS.md`, `data/`, `sources/` | Source of truth for scores |
| Bootstrap Grok | `bootstrap/grok-cli/` | Skills SoT + MCP + config merge |
| Bootstrap OpenCode | `bootstrap/opencode/` | Thin adapter; no forked skills |
| **Simple launch** | `./dolios`, `data/harnesses.json` | G8 / ADR-012 operator surface |
| Local runtime | `scripts/detect-local-runtime.sh` | ADR-0014 detect |
| Inference recipes | `config/litellm/`, `examples/litellm-ollama/` | Profile routers + cage smoke |
| Harness | `harness/agent-cage/` | Lab + Grok-in-cage |
| Eval | `examples/eval-harness/`, `pipelines/eval/` | Structural + implement lanes |

### Delivered vs. Not Yet Delivered
| Delivered | Not yet |
|-----------|---------|
| Methodology + catalog + Grok bootstrap | Honest harness stubs T-0103-T-0109 |
| LiteLLM profiles + Ollama cage smoke | Ollama adapter complete (T-0101 health/default model) |
| Process docs + structural eval | Automated dashboard from JSON |
| ADR-0014 spine + `./dolios` start/up operator env | Default always-on LiteLLM daemon |
| `./dolios` MVP + harness registry + OpenCode host adapter | OpenCode-in-cage parity (T-0081) |
| Leftover harness ids honest-stub (`./dolios start` exit 2) | Remaining adapter implementations |

### Local Inference Detection Order (ADR-0014)
1. **FreeToken** (spine)
2. **llama-swap** (:9292)
3. **llama-server** (:8080)
4. **Ollama** (adapter, not deleted)
*Note: Shimmy is optional last; engines are not vendored.*

## Key Takeaways
1. All architectural changes must be recorded in `adr/` and reflected in `DESIGN.md`; do not change boundaries silently.
2. The `./dolios` CLI is the single operator surface for starting the environment, managing inference, and staging tools.
3. Local inference detection follows a strict priority list (FreeToken > llama-swap > llama-server > Ollama) to ensure deterministic behavior.
4. Incomplete features must use "honest stubs" that exit with code 2 and an issue pointer, rather than failing silently.
5. The catalog (`TOOLS.md`, `data/`) is the source of truth for tool scores; new tools must be scored and logged here.

## Connects To
- **ADR-0012**: Defines the simple harness-agnostic launch mechanism that `./dolios` implements.
- **ADR-0014**: The specific decision governing pluggable local inference, which supersedes ADR-0011.
- **DESIGN.md**: The high-level design document that this snapshot summarizes and links to for detailed authority.
