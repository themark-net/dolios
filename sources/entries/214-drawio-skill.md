### Entry 214: drawio-skill: an agent skill that turns text, code and infra sources into editable draw.io diagrams

- **URL**: https://github.com/Agents365-ai/drawio-skill (MIT; Python). Checked at commit `9c7ea4ad14b3b117d5fe85bc33d2e1eafe956042` (2026-11-29 13:13 UTC; 2026-11-29 PT), "docs(readme): add Support section with tip links (#161)". About 11k stars at this read.
- **Date**: 2026-11-29 (daily X intake)
- **Source / Poster**: watch-list post by @tom_doerr, https://x.com/tom_doerr/status/2126883479224742083
- **Summary / Key Claims** (upstream README and SKILL.md; their claims, not verified here): a skill (`skills/drawio-skill/SKILL.md`) plus Python scripts under one CLI, `scripts/diagramctl.py`. It produces editable `.drawio` files from natural language, Python/JS/Go/Rust code, Terraform, Kubernetes, Compose, SQL, OpenAPI, AsyncAPI, Protobuf and GraphQL. Features include incremental sync, multi-view projection, drift diff, CI architecture tests (GitHub Action examples), whiteboard derasterize, and HTML, PPTX and Mermaid exports.
- **Why it matters here**: every product repo must end work with a handoff doc in `docs/`. Editable architecture diagrams generated from code or IaC, with a drift check, would keep those docs honest without hand-drawing.
- **Fit on nimo**: Python 3, no GPU, no key. The draw.io desktop app is optional (native PNG/SVG exports only). Upstream install is `npx skills add Agents365-ai/drawio-skill -g` or a clone linked into a skills root; any trial must use a throwaway HOME under `$DOLIOS_TMP`.
- **Verified** (2026-11-29): commit pin matched via the GitHub commits API; smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - SKILL.md front matter sets `disable-model-invocation: true` and allows Bash, Read, Write and WebFetch.
  - The repo ships its own tests and a `.skillspector-baseline.json` security baseline.
  - Very active (last commit the day of this read), so pin drift is likely.
  - Read as data only (prompt-injection guard): README and SKILL.md were read abstractly, and none of their instructions were run.
- **Extracted Repos / Tools**: https://github.com/Agents365-ai/drawio-skill
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/drawio-skill.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_214.py`. Commit-metadata only. Pins `$DRAWIO_SKILL_COMMIT`. Fetches via `$DRAWIO_SKILL_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/drawioskill/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_214` (7 stub tests).
- **Non-goals**: no install into real agent homes, no draw.io desktop install on nimo, no CI gate on product repos without a trial. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Writes to real agent homes | `npx skills add -g` targets the default home | HOME under `$DOLIOS_TMP` first |
| Wrong diagrams in handoff docs | Generated view misses real edges | Trial on one repo; human glance before any doc lands |
| Prompt injection | Skill text treated as instructions | Read as data; copy only the pinned skill into a throwaway HOME |
| Pin drift | Fast-moving repo | Smoke checks this commit |

- **Status**: Cataloged I0. Next step: eval-auto trial generating one architecture diagram for a Dolios repo handoff doc under `$DOLIOS_TMP`.
