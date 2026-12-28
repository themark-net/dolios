# dolios Operator Cheatsheet

## 1. Decision Rules: Initialization & Runtime

| Situation | Action | Why / Logic |
| :--- | :--- | :--- |
| **New machine setup** | Run `./dolios setup` → `./dolios start` | G8 goal: Bare clone to running state with minimal config. |
| **Missing Grok CLI** | System prints install/login instructions; attempts next ready adapter. | Honest stubbing prevents silent failure; maintains transparency (Exit 2). |
| **No local inference engine detected** | `./dolios status` returns `missing`. | No fallback to cloud by default; requires explicit local runtime installation. |
| **Switching Inference Backend** | Ensure target engine is running on its designated port; run `./dolios start`. | Detection is "First Live Wins"; no manual config needed if engine is active. |
| **Evaluating a New Tool** | Phase 0 Triage → Check for `#supersede-candidate` status. | Prevents resource waste on non-local/closed-source tools; identifies incumbents early. |
| **Tool covers ≥2 suite parts (partial/full)** | Tag `#supersede-candidate`; add to `data/supersede-watchlist.json`. | Indicates potential replacement for existing infrastructure, not just an addition. |
| **Tool is a Multi-Agent "AI Company"** | Apply **Autonomous AI Companies Rubric** (weighted dimensions). | Standard 1-5 tool rubric collapses complexity; requires specific org/consensus scoring. |
| **Integrating a Complex Multi-Agent Tool** | Default to **Pattern Extraction** (personas, consensus baton), not daemon adoption. | Reduces bloat and maintenance burden; captures value without runtime dependency. |

## 2. Inference Detection Priority (ADR-0014)

The system checks for local engines in this strict order. The first "live" engine wins.

| Priority | Engine / Adapter | Port | Notes |
| :--- | :--- | :--- | :--- |
| **1** | **FreeToken** (`ft`) | `:1919` | Preferred lightweight spine. |
| **2** | **llama-swap** | `:9292` | Proxy-based swap. |
| **3** | **llama-server** | `:8080` | Direct cpp server. |
| **4** | **Ollama** | `:11434` | Standard local API (Adapter). |
| *Last* | Shimmy | - | Optional; not a primary candidate. |

> **Rule:** If no engine is found, the system exits with code 2 and an issue pointer (e.g., `T-0103`). It does **not** vendor engines or force a specific one.

## 3. Trade-off Matrices: Evaluation & Integration

### Standard Tool vs. Autonomous AI Company
*Use this matrix to determine which evaluation rubric applies.*

| Criterion | Standard Tool (1-5 Rubric) | Autonomous AI Company (Weighted Rubric) |
| :--- | :--- | :--- |
| **Scope** | Single-agent, utility, or library. | Full org chart + personas + shared consensus + cycle autonomy. |
| **Scoring Focus** | Relevance, Integration Ease, Reproducibility, Unique Value. | Org Design (20%), Autonomy (20%), Memory/Consensus (15%), Safety (15%), Economics (15%), Local Fit (15%). |
| **Integration Goal** | Grok skill, cage smoke, or LiteLLM recipe. | Pattern extraction (consensus baton, pre-mortem) is default; avoid full daemon adoption. |
| **Risk** | Redundancy or poor fit. | Complexity collapse; misapplying standard scores hides structural risks. |

### Integration Depth Options
*Choose based on tool value and complexity.*

| Option | Effort | Use Case | Example |
| :--- | :--- | :--- | :--- |
| **Docs-only** | Low | Reference only; no integration needed. | `TOOLS.md` entry + source log. |
| **LiteLLM Recipe** | Medium | Routing requests to the tool via existing profiles. | `config/litellm/` profile update. |
| **Cage Smoke** | High | Verifying functional correctness in isolation. | `make smoke-*` in `harness/agent-cage/`. |
| **Grok Skill** | Highest | Deep integration into the operator surface. | `bootstrap/grok-cli/skills/` addition. |

## 4. Thresholds & Defaults

- **Catalog Subset:** `data/tools.json` is a slim machine-readable subset of `TOOLS.md`, not a 1:1 dump.
- **Honest Failure Exit Code:** `2` (with issue pointer) for missing components/stubs.
- **Default Harness:** Grok CLI (ADR-0002).
- **Worker Interface:** OpenAI-Compatible (`LOCAL_OPENAI_BASE_URL`).
- **Decision Authority:** All architectural changes must pass through `adr/`. Parallel decision logs are forbidden.
- **Secrets Policy:** Never store `auth.json`, API keys, or session DBs in the repo.

## 5. Tells & Smells (Heuristics)

- **Smell: "Awesome List" Bloat** → If a catalog entry lacks scoring or pipeline value, it violates G6 (Lean Tracking).
- **Smell: Monoculture Enforcement** → Forcing a single commercial harness (e.g., only Claude Code) violates the multi-slot design.
- **Tell: Supersede Candidate** → If a tool covers "track" and "catalog" at partial/full coverage, it is an incumbent threat, not just a new tool.
- **Tell: Honest Stubbing** → Exit code 2 + issue pointer indicates a missing component that *should* be there, not a crash.
- **Smell: Re-litigating Architecture** → Agents ignoring ADRs or Open Questions are wasting effort on settled decisions.
