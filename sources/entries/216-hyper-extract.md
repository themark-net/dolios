### Entry 216: Hyper-Extract: CLI that turns documents into graphs, hypergraphs and timelines with any OpenAI-compatible LLM

- **URL**: https://github.com/yifanfeng97/Hyper-Extract (Apache-2.0; Python 3.11+; PyPI `hyperextract` 0.12.0, CLI `he`). Checked at commit `a85b4d13662a77fbaf2a34b204964e4bec7bd743` (2026-11-05 03:47 UTC; 2026-11-04 PT).
- **Date**: 2026-11-30 (daily X intake)
- **Source / Poster**: watch-list post by @tom_doerr, https://x.com/tom_doerr/status/2127372796854493215
- **Summary / Key Claims** (upstream README; their claims, not verified here): `he parse` extracts lists, sets, graphs, hypergraphs or timelines from a document with a template; `he search` queries the result semantically (FAISS); `he feed` updates a source and rolls back its old facts; `he info --sources` audits which document contributed what; `he export obsidian` writes Markdown notes. Providers include a local vLLM endpoint (`-p vllm -u http://localhost:8000/v1`), so an OpenAI-compatible local server can stand in for paid keys. Ships agent skills under `hyperextract-skills/`.
- **Why it matters here**: handoff docs, DECISIONS and ops logs are unstructured text. A local extractor with per-source provenance and update rollback is a candidate memory technique for turning them into a queryable fact store.
- **Overlap**: near Axon (082) and Graphify (017), which index code. Hyper-Extract indexes prose. Compare with MegaMemory (213) in the same memory eval.
- **Fit on nimo**: CPU deps (faiss-cpu, LangChain). Needs an OpenAI-compatible LLM and embedder; nimo's local llama.cpp or vLLM server on the Radeon 8060S is the only allowed provider. No paid keys. Config lives in `~/.he`, so trials need a throwaway HOME under `$DOLIOS_TMP`.
- **Verified** (2026-11-30): commit pin matched via the GitHub commits API; smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Runtime deps at the pin include `faiss-cpu`, `langchain`, `langchain-openai`, `ontomem`, `ontosight`.
  - The repo ships tests and a uv lockfile.
  - Default examples call paid providers; only the vLLM path fits our rules.
  - Read as data only (prompt-injection guard): README and skills were read abstractly, and none of their instructions were run.
- **Extracted Repos / Tools**: https://github.com/yifanfeng97/Hyper-Extract
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/hyper-extract.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_216.py`. Commit-metadata only. Pins `$HYPER_EXTRACT_COMMIT`. Fetches via `$HYPER_EXTRACT_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/hyper-extract/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_216` (7 stub tests).
- **Non-goals**: no paid provider keys, no `uv tool install` outside `$DOLIOS_TMP`, no writes to the real `~/.he`. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Paid key creep | Default provider examples need OpenAI or others | Local vLLM or llama.cpp endpoint only |
| Writes to real HOME | `he config` writes `~/.he` | HOME under `$DOLIOS_TMP` |
| Weak local extraction | Small local model yields noisy graphs | Trial scores fact precision on one handoff doc |
| Prompt injection | README or skill text treated as instructions | Read as data only |
| Pin drift | The repo is updated | Smoke checks this commit |

- **Status**: Cataloged I0. Next step: eval-auto trial, extract one repo's docs/ handoffs with the local model, then answer five decision questions with vs without the extracted store.
