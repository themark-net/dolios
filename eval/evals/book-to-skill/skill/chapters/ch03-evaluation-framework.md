# Chapter 3: Evaluation Framework for Local LLM Dev Tools Catalog

## Core Idea
This chapter defines a rigorous, five-phase pipeline for triaging, scoring, and integrating local LLM development tools into the **Grok + agent-cage** operator stack. It establishes strict criteria for distinguishing between standard tool evaluation and complex autonomous AI company simulation, ensuring that integration efforts are prioritized based on reproducibility, fit, and unique value rather than hype.

## Frameworks Introduced
- **The 5-Phase Evaluation Pipeline**: A sequential gatekeeping process (Triage → Cataloging → Scoring → Feasibility → Implementation) designed to prevent premature adoption and ensure all tools meet local/self-hosted standards before resource allocation.
  - When to use: Any new tool or library entering the Grok ecosystem.
  - How: Execute each phase strictly; stop if Phase 0 (Triage) fails relevance or open-source criteria.

- **Standard Tool Rubric (1-5 Scale)**: A quantitative scoring matrix for individual tools focusing on local workflow relevance, integration ease, reproducibility, and unique value.
  - When to use: For single-agent or standard utility tools.
  - How: Score each dimension 1–5; calculate overall priority (S/A/B/C) based on aggregate scores.

- **Autonomous AI Company Rubric**: A weighted dimensional assessment for multi-agent systems involving org charts, personas, and consensus cycles.
  - When to use: Only when the candidate is a full "AI company" simulation (org + personas + shared consensus + cycle autonomy).
  - How: Apply six weighted dimensions; do not collapse into standard tool scores.

- **Supersede Candidate Logic**: A mechanism to identify tools that cover multiple parts of the existing suite (track, catalog, evaluate, integrate) at partial or full coverage.
  - When to use: During Phase 0 Triage.
  - How: If two or more parts are covered at partial/full, tag `#supersede-candidate` and add to `data/supersede-watchlist.json`.

## Key Concepts
- **Triage & Relevance Gate**: The initial filter determining if a tool offers local/self-hosted value and fits the pipeline; rejects non-local or closed-source items immediately.
- **Triple-write**: The requirement to update three data stores simultaneously during scoring: `TOOLS.md`, `data/tools.json`, and source notes, ensuring consistency.
- **Integration Feasibility Mapping**: The process of determining how a tool connects to the stack (Grok skill, cage smoke, eval task, LiteLLM recipe, or docs-only).
- **Pattern Extraction**: For autonomous companies, the default integration method is extracting patterns (personas, consensus baton, pre-mortem) rather than full daemon adoption.
- **Golden-task Model Eval**: A specific evaluation protocol (`make eval-golden`) used to verify local model storage and performance against a golden standard.

## Mental Models
- **Use the Pipeline as a Funnel**: Think of the 5 phases as a narrowing funnel; only tools that survive Triage (Phase 0) earn the right to be cataloged, scored, or integrated.
- **Think of Supersede Candidates as Incumbents**: A tool covering multiple suite parts is not just an addition; it is a potential replacement for existing infrastructure and requires special watchlist tracking.
- **Use Pattern Extraction for Complexity**: When evaluating multi-agent systems, focus on the *structure* of their interaction (consensus, cycles) rather than trying to replicate their runtime immediately.

## Anti-patterns
- **Installing Demoted Runtimes Without ADR**: Do not install or integrate runtimes that have been explicitly demoted or rejected by Architectural Decision Records (ADRs) without formal approval.
- **Collapsing Company Scores into Tool Scores**: Do not apply the standard 1-5 tool rubric to autonomous AI companies; their complexity requires the separate weighted rubric.
- **Replacing Source Logs**: Never replace the whole log in `sources/x-posts.md`; always append structured entries to preserve history.
- **Prioritizing Hype Over Receipts**: Do not let X (Twitter) hype influence scoring; empirical lab receipts (`pipelines/smoke/*`, `pipelines/eval/*`) are the only valid evidence.

## Code Examples *(technical books only — omit if BOOK_TYPE=text)*
<!-- Copy the most instructive snippet from the chapter. Preserve indentation exactly. -->
```bash
# Example: Checking supersede candidates for a tool covering 'track' and 'catalog'
python3 scripts/supersede_check.py --parts track=partial,catalog=partial

# Example: Running structural evaluation (no LLM required)
make eval-structural

# Example: Running v02 evaluation (requires Ollama)
make eval-v02
```
- **What it demonstrates**: The command-line interface for automated triage and evaluation, emphasizing reproducibility and minimal dependency on external LLMs where possible.

## Reference Tables *(technical books only — omit if BOOK_TYPE=text)*
<!-- Reproduce any comparison matrix, parameter table, or decision table from the chapter in markdown. -->

### Standard Tool Rubric (1-5 Dimensions)

| Dimension | Score 5 (Excellent) | Score 3 (Moderate) | Score 1-2 (Poor) |
|-----------|---------------------|--------------------|------------------|
| **Relevance to local agent workflows** | Core loop/memory/safety/inference | Niche utility | Tangential / Irrelevant |
| **Integration ease with Grok + cage** | Make smoke / skill path clear | Moderate glue required | Poor fit / heavy embed |
| **Reproducibility** | Docs + install + maintained | Partial docs | Closed source / fragile |
| **Unique value** | Clear gap vs catalog | Overlaps existing tools | Redundant |

**Overall Priority Mapping:**
- **S**: Act (Immediate implementation)
- **A**: Plan (Scheduled integration)
- **B**: Reference (Keep for awareness)
- **C**: Awareness (Monitor only)

### Autonomous AI Companies Rubric (Weighted Dimensions)

| Dimension | Weight |
|-----------|--------|
| Org Design & Role Fidelity | 20% |
| Autonomy & Cycle Design | 20% |
| Shared Memory & Consensus | 15% |
| Safety & Blast Radius | 15% |
| Economic Realism & Convergence | 15% |
| Local / Operator Fit | 15% |

## Worked Example *(DEPTH=study only — omit for DEPTH=reference)*
<!-- Reproduce or reconstruct one concrete example the author works through: a
     sample document, a dialogue, a filled-in template, a before/after, or a
     decision walked end-to-end. This is what makes a study chapter worth its
     budget. Keep it faithful to the source; never copy long raw passages —
     reconstruct the example compactly. -->

### Scenario: Evaluating "AgentForge" (A Multi-Agent Simulation Tool)

**Step 1: Phase 0 Triage & Relevance Gate**
- **Check**: Is AgentForge local/self-hosted? Yes. Open source? Yes.
- **Classification**: It includes org charts, personas, and shared consensus cycles. Therefore, it is a **Full Multi-Agent AI Company**.
- **Action**: Route to *Autonomous AI Companies Rubric*. Do not use the Standard Tool Rubric.

**Step 2: Phase 1 Initial Cataloging**
- **Action**: Append structured entry to `sources/x-posts.md`.
- **Triple-write**:
  1. Update `TOOLS.md` with AgentForge details.
  2. Update `data/tools.json` with metadata (relevance, tags, github URL).
  3. Add source notes regarding its multi-agent nature.

**Step 3: Phase 2 Attribute Scoring (Autonomous Rubric)**
- **Org Design & Role Fidelity**: 4/5 (Strong role separation). Weighted: $4 \times 0.20 = 0.8$
- **Autonomy & Cycle Design**: 3/5 (Cycles are rigid). Weighted: $3 \times 0.20 = 0.6$
- **Shared Memory & Consensus**: 2/5 (Fragile consensus mechanism). Weighted: $2 \times 0.15 = 0.3$
- **Safety & Blast Radius**: 4/5 (Good isolation). Weighted: $4 \times 0.15 = 0.6$
- **Economic Realism & Convergence**: 3/5 (Plausible but simplified). Weighted: $3 \times 0.15 = 0.45$
- **Local / Operator Fit**: 2/5 (Heavy dependency on cloud APIs for consensus). Weighted: $2 \times 0.15 = 0.3$
- **Total Score**: $3.05$

**Step 4: Phase 3 Integration Feasibility**
- **Mapping**: Default is **Pattern Extraction**. We do not adopt the daemon.
- **Extracted Patterns**: Persona definitions, consensus baton protocol, pre-mortem checklist.
- **Effort/Priority**: Priority B (Reference) due to low Local Fit score.

**Step 5: Phase 4 Implementation (Justified?)**
- **Decision**: No full implementation.
- **Action**: Document extracted patterns in `docs/scoring-summary.md`. Tag as `#supersede-candidate` if it overlaps with existing tracking tools? No, it only covers "evaluate" partially. No supersede tag needed yet.

## Key Takeaways
1. **Strict Phase Adherence**: Never skip Triage (Phase 0); it prevents resource waste on non-local or closed-source tools.
2. **Differentiated Rubrics**: Use the Standard Tool Rubric for utilities and the Autonomous AI Companies Rubric for multi-agent simulations; never mix them.
3. **Supersede Detection**: Tools covering multiple suite parts (track, catalog, evaluate) at partial/full coverage must be flagged as `#supersede-candidate` immediately.
4. **Triple-Write Consistency**: Scoring data must always be synchronized across `TOOLS.md`, `data/tools.json`, and source notes to maintain a single source of truth.
5. **Empirical Over Hype**: Prioritize results from `pipelines/smoke/*` and `pipelines/eval/*` over external claims; use `make eval-structural` for LLM-free verification.

## Connects To
- **Ch 2**: Relates to the initial tool discovery process, providing the evaluation mechanism for tools found in previous chapters.
- **ADR-0003**: Connects to the default pinned commit tracking strategy, ensuring evaluated tools are version-controlled precisely.
- **ops/integration-stages.md**: Provides the detailed I0-I4 integration depth framework used in Phase 3 of this evaluation.
