## Local Inference Detection Order (ADR-0014)
**When to use**: Initializing the operator environment (`./dolios start` or `up`) to ensure connectivity to a local inference engine.
**How**: Execute a sequential check of available runtimes; the first "live" engine wins. The order is: FreeToken (spine), llama-swap (:9292), llama-server (:8080), Ollama. Shimmy is optional and excluded from the free-forever candidate list.
**Trade-offs**: Avoids complex configuration files by using dynamic detection; prioritizes deterministic behavior over user preference for a specific backend.

## Operator Loop (G8 Deployment Profile)
**When to use**: Managing the state of the LLM tooling environment, specifically bootstrapping and launching the active harness.
**How**: Follow the sequence `setup` → `start`/`up` (inference + env-stage + active harness) → `stage` → `ship`. Missing components (e.g., Grok) trigger install/login prompts or fallback to the next ready adapter. Stubs exit with code 2 and an issue pointer if incomplete.
**Trade-offs**: Simplifies deployment to a bare clone but requires strict adherence to the "honest stub" protocol for incomplete features to prevent silent failures.

## Slim Catalog Architecture (Dual-Format)
**When to use**: Maintaining a lightweight, scoreable index of tools without bloating the repository with raw JSON dumps or redundant markdown.
**How**: Maintain `TOOLS.md` for scored rubric data and `data/tools.json` as a slim subset (per ADR-0015) for programmatic access, avoiding a 1:1 dump of all ~79 rows.
**Trade-offs**: Reduces repository bloat and maintenance overhead but requires synchronization between the human-readable catalog and the machine-readable subset.

## Honest Stubs Protocol
**When to use**: Implementing incomplete features or missing adapters in the operator stack.
**How**: Code placeholders that explicitly fail (exit code 2) with a pointer to the relevant issue, rather than hanging or silently breaking.
**Trade-offs**: Ensures operators know exactly what needs attention (distinguishing "missing" from "partial") but requires constant maintenance of stubs as features are implemented.

## Supersede Candidate Logic
**When to use**: When a tool covers two or more parts of the suite (track, catalog, evaluate, integrate) at "partial" or "full" coverage.
**How**: Tag `#supersede-candidate`, add to `data/supersede-watchlist.json`, and run `python3 scripts/supersede_check.py`. If all four parts are covered fully, it triggers a stop-and-decide for the operator.
**Trade-offs**: Prevents redundant tooling and identifies replacement candidates early but adds complexity to the triage phase by requiring overlap analysis.

## 5-Phase Evaluation Pipeline
**When to use**: Evaluating any new local LLM tool, library, or multi-agent system for inclusion in the development workflow.
**How**: Execute each phase strictly: Triage → Cataloging → Scoring → Integration Feasibility → Implementation. Stop if the item fails the Triage gate or lacks clear integration paths.
**Trade-offs**: Prevents premature integration and resource waste on irrelevant items but creates a rigid funnel that may slow down adoption of high-potential tools.

## Standard Tool Rubric (1-5 Scale)
**When to use**: For single-purpose tools, libraries, or utilities that do not constitute a full multi-agent organization.
**How**: Score Relevance, Integration Ease, Reproducibility, and Unique Value on a 1-5 scale; determine Overall Priority (S/A/B/C).
**Trade-offs**: Provides consistent, comparable scoring across the catalog but may oversimplify complex tools that don't fit neatly into these four dimensions.

## Autonomous AI Companies Rubric
**When to use**: For "full multi-agent AI companies" involving org charts, personas, shared consensus, and cycle autonomy.
**How**: Apply six weighted dimensions (Org Design, Autonomy, Memory, Safety, Economics, Local Fit); do not collapse into standard Stage 1-4 scores. Default integration strategy is pattern extraction (personas, consensus baton) rather than full daemon adoption.
**Trade-offs**: Accurately captures the complexity of simulated organizations but requires a separate evaluation process and prevents direct comparison with standard tools.

## Triple-Write Integrity Rule
**When to use**: During scoring updates for any tool in the catalog.
**How**: Update three locations simultaneously: `TOOLS.md`, `data/tools.json`, and source notes.
**Trade-offs**: Ensures data consistency across human-readable and machine-readable formats but increases the risk of partial updates if not executed atomically or carefully.

## Process Model (Read Before Design)
**When to use**: Any time layering, boundaries, or stack defaults change, or when agents need to make architectural decisions.
**How**: Consult `docs/DESIGN.md`, ADRs, and Open Questions before acting. Record new decisions as ADRs with rationale and rejected paths. Update TODOs for work items.
**Trade-offs**: Prevents multithreaded agents from re-litigating settled decisions or losing TBDs but adds overhead to the decision-making process.

## Write-Guard MCP
**When to use**: During agent operations to prevent accidental modification of critical system state or user secrets.
**How**: Implemented as a safety mechanism (ADR-0007) that restricts agents from writing to sensitive areas like `auth.json` or API keys.
**Trade-offs**: Enhances security and prevents data loss but limits agent autonomy in configuration management.

## Subtree Policy (Lean Tracking)
**When to use**: When deciding whether to embed external code into the repository.
**How**: Prefer pinned SHAs and shallow clones; embed only when specific criteria in `SUBTREES.md` are met. Avoid embedding large upstream git histories.
**Trade-offs**: Keeps the repository lean and reproducible but requires careful management of pins and updates for embedded dependencies.

## Integration Depth (I0-I4) Scale
**When to use**: Mapping tools from docs-only to full daemon adoption during the integration feasibility phase.
**How**: Use `ops/integration-stages.md` to define the level of integration, ranging from documentation references to full operational deployment within the agent-cage.
**Trade-offs**: Provides a clear roadmap for integration effort but may encourage over-integration if not balanced against the tool's actual value.

## Golden-Task Model Eval
**When to use**: For empirical validation of tools or integrations.
**How**: Execute via `make eval-golden`. Prioritize these results over external claims or documentation alone.
**Trade-offs**: Provides ground-truth validation but requires local resources (e.g., Ollama) and time to run, potentially slowing down rapid triage.
