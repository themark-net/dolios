## Local Inference Spine (ADR-0014)
**When to use**: Initializing the operator environment (`./dolios start` or `up`) to determine which local model server is available.
**How**: Execute a sequential check of available adapters; the first "live" engine wins. The system does not vendor engines but detects them on the host.
**Trade-offs**: Prioritizes speed and simplicity over user preference; if multiple engines are running, the one with the highest priority (FreeToken > llama-swap > llama-server > Ollama) is selected automatically.

## Product Loop Lifecycle
**When to use**: Managing the lifecycle of an agent or tool from setup to deployment.
**How**: Follow the sequence `setup` → `start`/`up` → `stage` → `ship`. The `start`/`up` commands specifically bring up the operator environment, not just the inference engine.
**Trade-offs**: Enforces a linear, reproducible state machine; prevents users from skipping critical environment staging steps required for consistent agent behavior.

## Honest Stubbing
**When to use**: When a required harness or adapter is not installed or configured.
**How**: Return exit code 2 with a specific issue pointer (e.g., `T-0103`) rather than failing silently or crashing. This maintains transparency about system state.
**Trade-offs**: Increases verbosity of error output but prevents "silent failure" states where the user thinks the tool is working when it is actually degraded.

## 5-Phase Evaluation Pipeline
**When to use**: Any new tool or library entering the Grok ecosystem.
**How**: Execute each phase strictly: Triage → Cataloging → Scoring → Feasibility → Implementation. Stop if Phase 0 (Triage) fails relevance or open-source criteria.
**Trade-offs**: Adds overhead to initial adoption but prevents resource waste on non-local, closed-source, or low-value tools.

## Standard Tool Rubric (1-5 Scale)
**When to use**: For single-agent or standard utility tools.
**How**: Score each dimension (Relevance, Integration ease, Reproducibility, Unique value) 1–5; calculate overall priority (S/A/B/C) based on aggregate scores.
**Trade-offs**: Provides a consistent, comparable metric across diverse tools but may oversimplify complex multi-agent systems.

## Autonomous AI Company Rubric
**When to use**: Only when the candidate is a full "AI company" simulation (org + personas + shared consensus + cycle autonomy).
**How**: Apply six weighted dimensions (Org Design, Autonomy, Shared Memory, Safety, Economic Realism, Local Fit); do not collapse into standard tool scores.
**Trade-offs**: Requires more complex scoring logic but accurately captures the value of multi-agent coordination patterns that standard rubrics miss.

## Supersede Candidate Logic
**When to use**: During Phase 0 Triage.
**How**: If two or more parts of the existing suite (track, catalog, evaluate, integrate) are covered at partial/full by a new tool, tag `#supersede-candidate` and add to `data/supersede-watchlist.json`.
**Trade-offs**: Identifies potential infrastructure replacements early but requires manual review to decide whether to adopt or reject the candidate.

## Triple-Write Consistency
**When to use**: During scoring and catalog updates.
**How**: Update three data stores simultaneously: `TOOLS.md`, `data/tools.json`, and source notes.
**Trade-offs**: Ensures consistency between human-readable docs and machine-readable configs but increases the risk of sync errors if one write fails.

## Pattern Extraction (for Autonomous Companies)
**When to use**: When evaluating multi-agent systems for integration.
**How**: Extract patterns (personas, consensus baton, pre-mortem) rather than attempting full daemon adoption.
**Trade-offs**: Reduces integration complexity and maintenance burden but loses the runtime benefits of the original tool's implementation.

## G8 Simple Deploy Path
**When to use**: Onboarding new developers or setting up a fresh environment.
**How**: Bare clone → `./dolios setup` → `./dolios start`. The system handles inference detection, skill installation, and harness launching automatically.
**Trade-offs**: Maximizes ease of use for newcomers but abstracts away configuration details that advanced users might want to control.

## Write-guard MCP (ADR-0007)
**When to use**: When agents perform write operations on the catalog or system files.
**How**: Enforce safety boundaries on agent write operations to prevent accidental corruption of `TOOLS.md` or `data/tools.json`.
**Trade-offs**: Adds a layer of security and integrity checks but may slow down rapid prototyping if guards are too strict.

## Subtree Policy (Lean Tracking)
**When to use**: When integrating external code or large upstream runtimes.
**How**: Pin via SHA or shallow clone rather than forking, unless specific criteria in `SUBTREES.md` are met.
**Trade-offs**: Keeps the repository lean and reduces maintenance burden but limits the ability to patch upstream code directly.

## Catalog Methodology (Slim Subset)
**When to use**: When maintaining the tool catalog.
**How**: Maintain `TOOLS.md` as the human-readable scored catalog and `data/tools.json` as a slim, machine-readable subset defined by ADR-0015.
**Trade-offs**: Optimizes for programmatic evaluation and performance but requires careful synchronization between the two formats.

## Harness-Agnostic Inference Detection
**When to use**: To ensure the operator stack functions regardless of which specific local inference engine is installed.
**How**: Check for running instances in priority order: FreeToken (`ft` :1919) → llama-swap (:9292) → llama-server (:8080) → Ollama (:11434). Use `LOCAL_OPENAI_BASE_URL` to route requests.
**Trade-offs**: Allows flexibility in backend choice but requires users to have at least one compatible engine running and configured correctly.

## Golden-task Model Eval
**When to use**: To verify local model storage and performance against a golden standard.
**How**: Run `make eval-golden` to execute a specific evaluation protocol.
**Trade-offs**: Provides empirical evidence of model quality but requires Ollama or another compatible runtime to be available.

## Structural Evaluation (LLM-free)
**When to use**: For quick verification of tool integration without requiring an active LLM.
**How**: Run `make eval-structural` to check syntax, dependencies, and basic configuration validity.
**Trade-offs**: Fast and reliable for catching obvious errors but cannot assess actual model performance or agent behavior.
