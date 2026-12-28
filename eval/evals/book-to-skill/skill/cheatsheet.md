# dolios Operator Stack Cheatsheet

## 1. Decision Rules: Environment & Runtime

| Situation | Action | Why / Logic |
|-----------|--------|-------------|
| **Starting the operator** | Run `./dolios start` (or `up`) | Brings up inference, env-stage, and active harness in one shot. Do not run components individually. |
| **Local Inference Selection** | Use **First-Live-Wins** detection order | Avoids config bloat; adapts to host state automatically. |
| **Missing Default Harness (Grok)** | Print install/login prompt → Try next ready adapter | Ensures the operator stack remains functional even if the primary interface is unavailable. |
| **Incomplete Feature/Adapter** | Use "Honest Stub" (exit code 2 + issue pointer) | Prevents silent failures; gives immediate, actionable feedback to the operator. |
| **New Tool Intake** | Score → Update `TOOLS.md` + `data/tools.json` + source log | Maintains "Triple-write" integrity for the living catalog. |
| **Architectural Change** | Create ADR in `adr/` → Update `DESIGN.md` | Preserves decision authority; prevents conflicting architectural truths. |

## 2. Local Inference Detection Order (ADR-0014)

*Execute sequentially; first "live" engine wins. Do not hardcode preferences.*

| Priority | Runtime | Default Port | Notes |
|----------|---------|--------------|-------|
| **1** | **FreeToken** (`ft`) | :1919 | Preferred spine; free-forever candidate. |
| **2** | **llama-swap** | :9292 | Shimmy optional; not the primary free candidate. |
| **3** | **llama-server** | :8080 | Standard cpp backend. |
| **4** | **Ollama** | :11434 | Fallback adapter; do not delete. |

*Note: Shimmy is optional last. Engines are not vendored.*

## 3. Decision Trees: Tool Evaluation & Integration

### Phase 0: Triage Gate
```text
Is it local/self-hosted? ─No─→ Reject
      │
     Yes
      ▼
Is it open-source/reproducible? ─No─→ Reject
      │
     Yes
      ▼
Does it fit the pipeline? ─No─→ Defer
      │
     Yes
      ▼
Check Suite Overlap:
├── Covers ≥2 parts (track/catalog/evaluate/integrate) at partial/full?
│   ├── Yes → Tag `#supersede-candidate`, add to `data/supersede-watchlist.json`
│   └── No  → Proceed to Phase 1
```

### Integration Strategy Selection
```text
Is the item a "Full Multi-Agent AI Company"? (Org chart + personas + consensus)
├── Yes → Apply **Autonomous AI Companies Rubric** (Weighted Dimensions)
│         Strategy: Pattern extraction (personas, consensus baton), NOT full daemon adoption.
│
└── No  → Apply **Standard Tool Rubric** (1-5 Scale)
          Strategy: Map to Grok skill, cage smoke, eval task, or LiteLLM recipe.
```

## 4. Trade-off Matrices: Catalog vs. Monorepo

| Dimension | Living Catalog (`dolios`) Approach | Anti-Pattern (Monorepo/Static List) |
|-----------|------------------------------------|-------------------------------------|
| **Data Format** | `TOOLS.md` (Human) + `data/tools.json` (Slim Machine Subset) | 1:1 dump of all ~79 rows or raw JSON bloat |
| **Dependency Mgmt** | Pinned SHAs + Shallow Clones | Embedding large upstream histories/engines |
| **Decision History** | ADRs in `adr/` (Settled *Why*) + TODOs (Next *What*) | Parallel decision logs or ad-hoc comments |
| **Secrets** | Config fragments only; secrets kept out of repo | Storing `auth.json` or API keys in catalog/docs |
| **Evaluation** | Empirical receipts (`pipelines/smoke/*`, `make eval-golden`) | External claims / "Awesome List" hype |

## 5. Thresholds & Defaults

- **Grok CLI**: Default monitor harness (ADR-0002). Not mandatory, but primary interface.
- **Integration Depth Scale**: I0 (Docs-only) to I4 (Full daemon adoption). Use `ops/integration-stages.md` for mapping.
- **Priority Tiers**:
  - **S**: Act (Immediate implementation)
  - **A**: Plan (Scheduled integration)
  - **B**: Reference (Keep for awareness)
  - **C**: Awareness (Low priority monitoring)
- **Status Reporting**: `./dolios status` returns `ready | partial | stub | missing`. "Missing" ≠ "Partial".

## 6. Tells & Smells: Process Health

| Signal | Diagnosis | Corrective Action |
|--------|-----------|-------------------|
| **Silent failure** in incomplete feature | Missing "Honest Stub" | Implement exit code 2 + issue pointer immediately. |
| **Conflicting architectural truths** | Parallel decision logs outside `docs/adr/` | Consolidate into `adr/`; update `DESIGN.md`. |
| **Repo bloat** | Large upstream histories embedded | Check `SUBTREES.md`; use pins/shallow clones instead. |
| **Stale catalog scores** | Triple-write violation | Ensure updates hit `TOOLS.md`, `data/tools.json`, and source logs simultaneously. |
| **Premature integration** | Tool skipped Phase 0 Triage | Re-run triage; reject or defer if it fails local/self-hosted gate. |
