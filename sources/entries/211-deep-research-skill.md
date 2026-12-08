### Entry 211: Deep Research skill: a short, budget-capped lead-researcher skill with parallel subagents

- **URL**: https://github.com/google-gemini/demolab/blob/199811528de7dab339492ea05036cccbd73e27de/skills/deep-research/SKILL.md (Apache-2.0; single Markdown skill file in a plugin repo). Checked at commit `199811528de7dab339492ea05036cccbd73e27de` (2026-11-27 13:33 UTC; 2026-11-27 PT), "feat: add deep-research skill" by philschmid. About 1.9k stars on google-gemini/demolab at this read.
- **Date**: 2026-11-28 (daily X intake)
- **Source / Poster**: watch-list post by @DanKornas reposting @_philschmid, https://x.com/DanKornas/status/2126773347920773447 (original https://x.com/_philschmid/status/2126312943520243885)
- **Summary / Key Claims** (upstream SKILL.md and poster; their claims, not verified here): a lead-researcher skill in five steps. Broad topics split into 3 to 5 non-overlapping sub-questions (2 to 3 on slow or high-thinking models). Parallel `research` or `browser` subagents, each capped at 8 to 12 searches or tool steps. Evidence from primary sources, not search snippets. Stalled workers are cancelled, with at most one follow-up pass. The report has a 2-sentence summary, inline citations and an Unresolved section when sources conflict. The poster says it was preferred over 90% of the time against no skill in hundreds of blind evals (their claim).
- **Why it matters here**: Dolios agents and Build lanes run research tasks with unstructured prompts today. A tiny, evaluated, budget-capped research skill is a cheap eval-auto candidate against that. The text is model-agnostic, though the poster says it is tuned for Gemini 4 Neon.
- **Fit on nimo**: prompt only, no GPU need. Works with local models through any harness that has subagents. The skill needs no key. Gemini is not required, and paid Gemini is out of scope. Upstream install is `npx skills add google-gemini/demolab --skill deep-research`; any trial must target a throwaway HOME under `$DOLIOS_TMP`, never real agent homes.
- **Verified** (2026-11-28): commit pin matched via the GitHub commits API; smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - SKILL.md is 21 lines at the pin (9 of them front matter); the commit also touches plugin manifests for Claude, Codex and Cursor.
  - Has a fallback when no subagent tool exists: run the search tracks directly.
  - Read as data only (prompt-injection guard): the SKILL.md was read abstractly, and none of its instructions were run.
  - Related: Council of High Intelligence (entry 210), another skill-file pattern for the decision layer.
- **Extracted Repos / Tools**: https://github.com/google-gemini/demolab
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/deep-research-skill.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_211.py`. Commit-metadata only. Pins `$DEEP_RESEARCH_SKILL_COMMIT`. Fetches via `$DEEP_RESEARCH_SKILL_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/deepresearch/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_211` (7 stub tests).
- **Non-goals**: no install into real agent homes, no paid Gemini or other paid model, no change to lane prompts without an eval-auto result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Eval claim taken as ours | Poster's 90% blind-eval figure read as our result | Trial on our own research tasks against the current prompting |
| Prompt injection | Skill text treated as instructions | Read as data; copy only the pinned text into a throwaway HOME |
| Writes to real agent homes | `npx skills add` targets the default home | Set HOME under `$DOLIOS_TMP` first |
| Pin drift | The repo is updated | Smoke checks this commit |

- **Status**: Cataloged I0. Next step: eval-auto trial on a few logged Dolios research tasks with local models, skill vs current prompting, under `$DOLIOS_TMP`.
