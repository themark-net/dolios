# Chapter 3: Evaluation Framework for Local LLM Dev Tools Catalog

## Core Idea
A deterministic, five-phase pipeline for triaging, scoring, and integrating local LLM tools into the **Grok + agent-cage** operator stack, utilizing distinct rubrics for standard tools versus autonomous AI companies to ensure reproducible, low-friction adoption.

## Frameworks Introduced
- **The 5-Phase Evaluation Pipeline**: A sequential gatekeeping process (Triage → Cataloging → Scoring → Integration Feasibility → Implementation) that prevents premature integration and ensures only high-value tools enter the operator stack.
  - When to use: Evaluating any new local LLM tool, library, or multi-agent system for inclusion in the development workflow.
  - How: Execute each phase strictly; stop if the item fails the Triage gate or lacks clear integration paths.

- **Standard Tool Rubric (1-5 Scale)**: A four-dimension scoring matrix for individual tools/libraries.
  - When to use: For single-purpose tools, libraries, or utilities that do not constitute a full multi-agent organization.
  - How: Score Relevance, Integration Ease, Reproducibility, and Unique Value on a 1-5 scale; determine Overall Priority (S/A/B/C).

- **Autonomous AI Companies Rubric**: A weighted dimension scoring system for complex, simulated multi-agent organizations.
  - When to use: For "full multi-agent AI companies" involving org charts, personas, shared consensus, and cycle autonomy.
  - How: Apply six weighted dimensions (Org Design, Autonomy, Memory, Safety, Economics, Local Fit); do not collapse into standard Stage 1-4 scores.

- **Supersede Candidate Logic**: A mechanism to identify tools that overlap significantly with existing suite capabilities.
  - When to use: When a tool covers two or more parts of the suite (track, catalog, evaluate, integrate) at "partial" or "full" coverage.
  - How: Tag `#supersede-candidate`, add to `data/supersede-watchlist.json`, and run `python3 scripts/supersede_check.py`.

## Key Concepts
- **Triage Gate**: The initial filter determining if a tool has local/self-hosted value, is open-source/reproducible, and fits the pipeline.
- **Triple-write**: The requirement to update three locations simultaneously during scoring: `TOOLS.md`, `data/tools.json`, and sources notes.
- **Integration Depth (I0-I4)**: A scale defined in `ops/integration-stages.md` mapping tools from docs-only to full daemon adoption.
- **Golden-task Model Eval**: The standard for empirical validation, executed via `make eval-golden`.
- **Pattern Extraction**: The default integration strategy for autonomous AI companies, focusing on personas and consensus mechanisms rather than full daemon adoption.

## Mental Models
- Use the **Pipeline as a Funnel**: Treat evaluation as a series of hard gates; if a tool fails Phase 0 (Triage), it never reaches scoring, saving operator time.
- Think of **Supersede Logic** as a redundancy detector: If a new tool covers multiple existing suite parts, it is likely a replacement candidate, not just an addition.
- Use **Empirical Receipts over Hype**: Prioritize `pipelines/smoke/*` and `pipelines/eval/*` results over external claims; local validation is the only truth.

## Anti-patterns
- **Installing Demoted Runtimes Without ADR**: Avoid installing or adopting runtimes that have been explicitly rejected or demoted in the Architecture Decision Records (e.g., AgenC primary runtime).
- **Collapsing Company Scores to Tool Scores**: Do not apply the standard 1-5 tool rubric to full multi-agent companies; their complexity requires the separate weighted rubric.
- **Replacing Source Logs**: Never replace the whole log in `sources/x-posts.md`; always append structured entries to maintain history.

## Code Examples *(technical books only — omit if BOOK_TYPE=text)*
```bash
# Check for supersede candidates if a tool covers multiple suite parts
python3 scripts/supersede_check.py --parts track=partial,catalog=partial

# Run structural evaluation (no LLM required)
make eval-structural

# Run v02 evaluation (requires Ollama)
make eval-v02

# Execute golden-task model evaluation
make eval-golden
```
- **What it demonstrates**: The specific CLI commands and scripts used to automate the triage, scoring verification, and validation phases of the framework.

## Reference Tables *(technical books only — omit if BOOK_TYPE=text)*
### Standard Tool Rubric (1-5 Dimensions)

| Dimension | Score 5 (Excellent) | Score 3 (Moderate) | Score 1-2 (Poor) |
|-----------|---------------------|--------------------|------------------|
| **Relevance to local agent workflows** | Core loop/memory/safety/inference | Niche use case | Tangential / Irrelevant |
| **Integration ease with Grok + cage** | Make smoke / skill path clear | Moderate glue required | Poor fit / heavy embed |
| **Reproducibility** | Docs + install + maintained | Partial docs | Closed source / fragile |
| **Unique value** | Clear gap vs catalog | Overlaps existing tools | Redundant |

### Overall Priority Mapping

| Priority | Action Required |
|----------|-----------------|
| **S** | Act (Immediate implementation) |
| **A** | Plan (Scheduled integration) |
| **B** | Reference (Keep for awareness) |
| **C** | Awareness (Low priority monitoring) |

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
*(Omitted: This chapter is a reference framework document. No worked example or narrative walkthrough is present in the source text. The content is strictly procedural and tabular.)*

## Key Takeaways
1. **Strict Phase Adherence**: Tools must pass the Phase 0 Triage Gate (local value, open source, pipeline fit) before any scoring occurs to prevent resource waste on irrelevant items.
2. **Distinct Rubrics for Distinct Entities**: Use the standard 1-5 rubric for tools/libraries and the weighted 6-dimension rubric for full multi-agent "AI companies"; never mix them.
3. **Supersede Detection is Automated**: If a tool covers two or more suite parts (track, catalog, evaluate, integrate) at partial/full coverage, it triggers a `#supersede-candidate` tag and requires specific script verification.
4. **Triple-write Integrity**: Scoring updates must be synchronized across `TOOLS.md`, `data/tools.json`, and source notes to maintain data consistency.
5. **Empirical Validation is Mandatory**: Integration decisions should be driven by results from `pipelines/smoke/*` and `make eval-golden`, not by external claims or documentation alone.

## Connects To
- **Ch 2 (Grok CLI)**: The pipeline relies on Grok Build CLI as the primary operator interface for execution.
- **ADR-0003**: Integration depth preferences are governed by the default pinned commit tracking strategy.
- **ADR-0010/0013**: Explicitly rejects AgenC as the primary runtime, influencing integration feasibility assessments.
- **ops/integration-stages.md**: Provides the I0-I4 scale for mapping tool integration depth.
