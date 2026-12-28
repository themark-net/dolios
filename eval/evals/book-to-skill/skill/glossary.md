# glossary.md

**ADR (Architectural Decision Record)** — A formal document in `adr/` that captures settled architectural choices, rationale, and rejected paths; supersedes previous decisions and overrides DESIGN.md when conflicts arise (Ch 1)

**Agent-cage** — The primary container harness for the operator environment, used for lab testing and running Grok-in-cage workflows (Ch 3)

**Autonomous AI Companies Rubric** — A weighted scoring system (6 dimensions: Org Design, Autonomy, Memory, Safety, Economics, Local Fit) for evaluating full multi-agent simulated organizations; distinct from standard tool rubrics (Ch 3)

**Catalog Methodology** — The set of rules in `CATEGORIZATION.md` and `SUBTREES.md` governing how tools are scored, categorized, and tracked via pinned SHAs or rare subtree embeddings (Ch 2)

**DESIGN.md** — The master design document holding high-level goals, system shape, and boundaries; serves as the primary reference for architectural intent but is overridden by ADRs (Ch 1)

**Detection Order** — The priority queue for local inference runtimes: FreeToken → llama-swap → llama-server → Ollama; ensures deterministic runtime selection without complex config files (Ch 2)

**FreeToken** — The preferred local inference spine/runtime, detected first in the ADR-0014 order (Ch 1)

**G8 Harness-Agnostic Simplicity** — A deployment model abstracting underlying inference engines while keeping Grok CLI as the default control plane; enables swapping backends without changing the agent interface (Ch 2)

**Golden-task Model Eval** — The standard for empirical validation of tools, executed via `make eval-golden` (Ch 3)

**Grok-first Interface** — The operational philosophy where Grok CLI is the default monitor harness and primary operator surface, though other harnesses are supported via slots (Ch 2)

**Honest Stubs** — Code placeholders that explicitly fail with exit code 2 and an issue pointer when a feature is incomplete; prevents silent failures and ensures operators know exactly what needs attention (Ch 1)

**Integration Depth (I0-I4)** — A scale mapping tools from docs-only to full daemon adoption, defined in `ops/integration-stages.md` (Ch 3)

**LiteLLM** — A profile router used for inference recipes and cage smoke testing; not yet a default always-on daemon (Ch 1)

**Living Catalog** — A dynamic index (`TOOLS.md`) that scores tools against a consistent rubric (Stages 0–4) rather than serving as a static list; drives integration recommendations (Ch 2)

**MCP-style Code Memory** — Model Context Protocol integration for code memory in the loop, part of the primary interface vision (Ch 2)

**Open Questions (OQ)** — Unsettled TBDs tracked in `docs/OPEN_QUESTIONS.md`; answered OQs must be promoted to ADRs (Ch 2)

**Operator Stack** — The modular deployment profile shipped as `./dolios`; the product is the stack itself, not an end-user application (Ch 2)

**Pluggable Local Runtime** — The architectural spine (ADR-0014) allowing dolios to detect and switch between inference providers based on host availability (Ch 2)

**Process Model** — A mandatory workflow requiring agents to consult Design, ADRs, and Open Questions before making architectural changes or recording new decisions (Ch 2)

**Shimmy** — An optional local runtime adapter; excluded from the free-forever candidate list and placed last in detection order (Ch 1)

**SoT (Source of Truth)** — `TOOLS.md` and `data/tools.json` serve as the authoritative record for tool scores, catalog data, and integration status (Ch 1)

**Standard Tool Rubric** — A four-dimension scoring matrix (Relevance, Integration Ease, Reproducibility, Unique Value) on a 1-5 scale for individual tools/libraries; determines Overall Priority (S/A/B/C) (Ch 3)

**Supersede Candidate** — A tool covering two or more suite parts (track, catalog, evaluate, integrate) at partial/full coverage; triggers `#supersede-candidate` tag and automated verification via `scripts/supersede_check.py` (Ch 3)

**Triage Gate** — The initial Phase 0 filter determining if a tool has local/self-hosted value, is open-source/reproducible, and fits the pipeline; prevents premature integration (Ch 3)

**Triple-write** — The requirement to update `TOOLS.md`, `data/tools.json`, and source notes simultaneously during scoring to maintain data consistency (Ch 3)

**Write-guard MCP** — A safety mechanism (ADR-0007) preventing agents from accidentally modifying critical system state or user secrets during operation (Ch 2)
