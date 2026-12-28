# Glossary

**ADR (Architecture Decision Record)** — Formal record of an architectural choice, rationale, and rejected alternatives; immutable precedent for the system. (Ch 1, Ch 2)

**Agent-Cage** — The primary container harness/lab environment used for evaluation and isolation of agent workflows. (Ch 3)

**Autonomous AI Company Rubric** — A weighted dimensional assessment (6 dimensions) for evaluating multi-agent systems involving org charts, personas, and consensus cycles; distinct from standard tool scoring. (Ch 3)

**Catalog Methodology** — The structured approach to evaluating tools using a scored catalog (`TOOLS.md`) and machine-readable subset (`data/tools.json`), governed by `CATEGORIZATION.md` rubrics. (Ch 2)

**CATEGORIZATION.md** — The document defining the rubric used to score and categorize tools into Stages 0–4. (Ch 2, Ch 3)

**DESIGN.md** — The master design document governing architectural decisions, layering boundaries, and primary goals; serves as the Design Authority. (Ch 1, Ch 2)

**FreeToken** — A lightweight local inference engine prioritized as the primary spine in the detection order (ADR-0014). (Ch 1, Ch 2)

**G8 (Simple Deploy Path)** — The goal of achieving a bare-clone-to-running state with minimal configuration steps (`./dolios setup` → `./dolios start`). (Ch 2)

**Golden-task Model Eval** — A specific evaluation protocol (`make eval-golden`) used to verify local model storage and performance against a golden standard. (Ch 3)

**Grok CLI** — The primary interface/monitor harness for the operator stack; default agent interface. (Ch 2, Ch 3)

**Honest Stubbing** — A failure mode strategy where missing components return exit code 2 with a specific issue pointer rather than failing silently or crashing. (Ch 1, Ch 2)

**Integration Feasibility Mapping** — The process of determining how a tool connects to the stack (Grok skill, cage smoke, eval task, LiteLLM recipe, or docs-only). (Ch 3)

**LiteLLM Profiles** — Configuration profiles used to route requests to different LLM providers or local instances; enables OpenAI-compatible worker interface. (Ch 1, Ch 2)

**Living Catalog** — A dynamic repository (`TOOLS.md`) that scores and categorizes tools over time, rather than a static list. (Ch 2)

**llama-swap** — A proxy-based local inference engine checked second in the detection priority order (port :9292). (Ch 1, Ch 2)

**llama-server** — A direct cpp server local inference engine checked third in the detection priority order (port :8080). (Ch 1, Ch 2)

**Local Inference Detection (ADR-0014)** — A priority-based detection spine for selecting local LLM backends; "first live wins" logic. (Ch 1, Ch 2)

**MCP-style Code Memory** — State management mechanism used in the operator stack for agent memory. (Ch 2)

**Operator Stack (`./dolios`)** — A unified command-line interface for onboarding, staging, and shipping local LLM pipelines; abstracts tool configuration complexity. (Ch 2)

**Open Questions (OQ)** — Unsettled TBDs recorded in `docs/OPEN_QUESTIONS.md`; answered OQs are promoted to ADRs. (Ch 2)

**Pattern Extraction** — The default integration method for autonomous AI companies, focusing on extracting structure (personas, consensus baton) rather than full daemon adoption. (Ch 3)

**Product Loop Lifecycle** — The linear operational flow: `setup` → `start`/`up` → `stage` → `ship`. (Ch 1, Ch 2)

**Shimmy** — An optional, last-resort inference engine candidate in the detection order; not a primary free-forever candidate. (Ch 1, Ch 2)

**Standard Tool Rubric** — A quantitative scoring matrix (1-5 scale) for individual tools focusing on relevance, integration ease, reproducibility, and unique value. (Ch 3)

**SUBTREES.md** — The policy document defining criteria for embedding external code; large upstream runtimes are pinned via SHA or shallow clone unless criteria are met. (Ch 2)

**Supersede Candidate** — A tool covering multiple parts of the existing suite (track, catalog, evaluate, integrate) at partial or full coverage; flagged as `#supersede-candidate`. (Ch 3)

**TOOLS.md** — The primary scored catalog document; source of truth for tool scores and metadata. (Ch 1, Ch 2, Ch 3)

**Triple-write** — The requirement to update three data stores simultaneously during scoring: `TOOLS.md`, `data/tools.json`, and source notes. (Ch 3)

**Write-guard MCP** — A mechanism (ADR-0007) that enforces safety boundaries on agent write operations within the catalog or system files. (Ch 2)
