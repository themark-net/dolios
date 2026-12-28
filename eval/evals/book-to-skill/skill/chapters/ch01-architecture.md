# Chapter 1: Architecture Snapshot

## Core Idea
This chapter defines the structural boundaries, data flow, and decision authority for a local-first LLM tooling product. It establishes `./dolios` as the primary operator surface, enforces strict governance via ADRs (Architecture Decision Records), and details the pluggable inference fabric that prioritizes honest detection of local runtime environments over vendored dependencies.

## Frameworks Introduced
- **Local Inference Detection (ADR-0014)**: A priority-based detection spine for selecting local LLM backends. It supersedes previous models to ensure a unified inference fabric.
  - When to use: Initializing the operator environment (`./dolios start` or `up`) to determine which local model server is available.
  - How: Execute a sequential check of available adapters; the first "live" engine wins. The system does not vendor engines but detects them on the host.

- **Product Loop Lifecycle**: A linear operational flow for managing LLM tooling states.
  - When to use: Managing the lifecycle of an agent or tool from setup to deployment.
  - How: Follow the sequence `setup` → `start`/`up` → `stage` → `ship`. The `start`/`up` commands specifically bring up the operator environment, not just the inference engine.

- **Honest Stubbing**: A failure mode strategy for missing or incomplete components.
  - When to use: When a required harness or adapter is not installed or configured.
  - How: Return exit code 2 with a specific issue pointer (e.g., `T-0103`) rather than failing silently or crashing. This maintains transparency about system state.

## Key Concepts
- **Design Authority**: The document `[DESIGN.md]` that governs architectural decisions and layering boundaries.
- **Decision Authority**: The directory `adr/` (specifically `adr/README.md`) where all architectural choices are recorded and enforced.
- **Grok Monitor Harness**: The default monitoring and execution harness for the product, distinct from the inference engine itself.
- **OpenAI-Compatible Worker**: The standard interface used by local workers to ensure compatibility with existing tooling ecosystems.
- **LiteLLM Profiles**: Configuration profiles used to route requests to different LLM providers or local instances.
- **Operator Surface**: The user-facing command-line interface (`./dolios`) that abstracts the complexity of the underlying harness and inference layers.

## Mental Models
- **Think of `./dolios` as the conductor, not the orchestra**: It orchestrates the environment, detects available tools, and manages state, but does not contain the heavy lifting (inference) itself.
- **Use ADRs as the gatekeeper for change**: Any modification to layering, boundaries, or stack defaults must pass through an ADR; ad-hoc changes are forbidden.
- **Think of local inference as a "First Live Wins" race**: The system doesn't try to force a specific engine; it finds what is already running and uses it.

## Anti-patterns
- **Parallel Decision Logs**: Creating decision records outside the designated `docs/adr/` directory, which fragments architectural history and authority.
- **Vendoring Engines**: Including large upstream LLM binaries or histories directly in the repository, violating the `SUBTREES.md` constraints and bloating the codebase.
- **Secrets in Catalog**: Storing credentials or sensitive configuration in public-facing catalog files (`TOOLS.md`, `data/`) or documentation directories.

## Code Examples *(technical books only — omit if BOOK_TYPE=text)*

### Local Inference Detection Sequence
The following logic illustrates the priority order for detecting local inference engines as defined by ADR-0014. The first engine that responds successfully is selected; subsequent checks are skipped.

```bash
# Pseudocode for detect-local-runtime.sh logic
detect_engine() {
  # 1. Check FreeToken (Primary Spine)
  if check_free_token_alive; then
    return "free-token"
  fi

  # 2. Check llama-swap on default port
  if curl -s http://localhost:9292/health > /dev/null; then
    return "llama-swap"
  fi

  # 3. Check llama-server on default port
  if curl -s http://localhost:8080/health > /dev/null; then
    return "llama-server"
  fi

  # 4. Check Ollama (Adapter)
  if ollama list > /dev/null; then
    return "ollama"
  fi

  # Shimmy is optional and last; not a primary candidate
  # If nothing found, return honest stub error
  exit 2 "No local inference engine detected. Install one or configure ADR-0014."
}
```
- **What it demonstrates**: The strict priority hierarchy of the inference spine and the use of exit code 2 for honest failure reporting.

### Product Loop Command Flow
Example of the standard operational loop using the `./dolios` operator surface.

```bash
# 1. Setup environment variables and initial config
./dolios setup

# 2. Start the operator env (brings up inference + env-stage + active harness)
# If Grok is missing, it prints install instructions and tries next adapter
./dolios start

# 3. Stage the current state for review
./dolios stage

# 4. Ship/deploy the final configuration
./dolios ship
```
- **What it demonstrates**: The linear progression from setup to deployment, highlighting that `start`/`up` are comprehensive environment bootstraps, not just engine launches.

## Reference Tables *(technical books only — omit if BOOK_TYPE=text)*

### Directory Layout Map
| Area | Path | Notes |
|------|------|------|
| Process | `docs/` | Contains Design, ADR, TODO, and OQ documents. |
| Catalog | `TOOLS.md`, `data/`, `sources/` | Source of truth for tool scores and metadata. |
| Bootstrap Grok | `bootstrap/grok-cli/` | Skills Source of Truth (SoT), MCP config, and merge logic. |
| Bootstrap OpenCode | `bootstrap/opencode/` | Thin adapter; explicitly no forked skills. |
| **Simple launch** | `./dolios`, `data/harnesses.json` | G8 / ADR-012 operator surface for simple harnessing. |
| Local runtime | `scripts/detect-local-runtime.sh` | Implements ADR-0014 detection logic. |
| Inference recipes | `config/litellm/`, `examples/litellm-ollama/` | Profile routers and cage smoke tests. |
| Harness | `harness/agent-cage/` | Lab environment and Grok-in-cage implementation. |
| Eval | `examples/eval-harness/`, `pipelines/eval/` | Structural and implementation evaluation lanes. |

### Delivered vs. Not Yet Delivered
| Delivered Features | Pending / Not Yet Delivered |
|--------------------|-----------------------------|
| Methodology + catalog + Grok bootstrap | Honest harness stubs (T-0103 to T-0109) |
| LiteLLM profiles + Ollama cage smoke | Complete Ollama adapter (T-0101 health/default model) |
| Process docs + structural eval | Automated dashboard from JSON data |
| ADR-0014 spine + `./dolios` start/up env | Default always-on LiteLLM daemon |
| `./dolios` MVP + harness registry + OpenCode host adapter | OpenCode-in-cage parity (T-0081) |
| Leftover harness ids honest-stub (`exit 2`) | Remaining adapter implementations |

## Worked Example *(DEPTH=study only — omit for DEPTH=reference)*

### Scenario: Initializing the Operator Environment with Missing Grok

**Context**: A developer runs `./dolios start` on a fresh machine. The system has `llama-swap` running on port 9292, but the default monitor harness (Grok) is not installed or configured.

**Step-by-Step Execution**:

1. **Detection Phase**:
   - The script `detect-local-runtime.sh` runs.
   - It checks FreeToken → Not found.
   - It checks `llama-swap :9292` → Found and alive.
   - Selection: `llama-swap` is chosen as the inference engine.

2. **Harness Initialization**:
   - The operator attempts to load the default harness (Grok).
   - It detects Grok is missing or inaccessible.

3. **Honest Failure Handling**:
   - Instead of crashing or hanging, the system triggers the "Honest Stubbing" protocol.
   - It prints a clear message: *"Grok not found. Please install/login to Grok or configure an alternative adapter."*
   - It attempts to load the "next ready adapter" if one is configured in `data/harnesses.json`.

4. **Exit State**:
   - If no fallback harness is available, the process exits with code 2.
   - Output includes a pointer to the specific issue ticket (e.g., `T-0103`) for tracking.

**Outcome**: The developer knows exactly what is missing (Grok), what inference engine is active (`llama-swap`), and how to proceed (install Grok or change harness config). The system remains transparent and non-destructive.

## Key Takeaways
1. **Authority is Centralized**: All architectural changes must go through `adr/`; never create parallel decision logs.
2. **Inference is Pluggable**: The system detects local engines via ADR-0014 priority; do not vendor engines, detect them.
3. **Operator Surface is Unified**: Use `./dolios` for all high-level operations (`start`, `up`, `stage`, `ship`); it manages the complexity of the underlying layers.
4. **Fail Honestly**: Missing components should result in exit code 2 with specific issue pointers, not silent failures or crashes.
5. **Data Flow is Linear**: Sources → Scoring → Catalog → Bootstrap → Inference → Harness. Respect this pipeline for new integrations.

## Connects To
- **Ch 2 (Design Principles)**: The `./dolios` operator surface is governed by the principles outlined in `[DESIGN.md]`.
- **ADR-0014**: The local inference detection logic is fully defined in ADR-0014, which supersedes ADR-0011.
- **External Concept (LiteLLM)**: The system relies on LiteLLM profiles for routing, connecting to the broader ecosystem of LLM proxy tools.
