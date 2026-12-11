
### Entry 226: Uber Vibe pattern: a living spec.md checked end to end by a headless browser on a staging slot before publish

- **URL**: https://www.uber.com/us/en/blog/ai-vibe-coding/ (Uber Engineering blog, "From Prompt to Solution: The Platform Behind 30,000 AI-Built Apps at Uber"). No public code: Vibe is an internal Uber platform.
- **Date**: 2026-12-10 (article published); cataloged 2026-12-11
- **Source / Poster**: Uber Engineering on X, https://x.com/UberEng/status/2131092922678608292. Author: Jason Varbedian (Sr Staff Engineer).
- **Type**: Design pattern only (no repo, no install). One of six patterns from the same article (Entries 223-228).
- **Summary / Key Claims** (Uber's article; their claims, not verified here): Before an agent publishes, it pushes the new version to a staging slot and runs full end-to-end tests using a headless browser: it checks what is loaded, clicks and uses buttons, and brings up any problems it finds. Users keep an updated spec.md on what the app does and what to check.
- **Why it matters here**: Dolios already asks for behavior and fail/recover tests and a design pack before product UI. A living spec.md that agents verify in a real browser on a staging slot before anything lands gives those rules a concrete artifact and a check that bites.
- **Overlap**: Near Tester/Reviewer gates and the design-in-loop rule; this pattern ties the expected behavior to a file the agent must verify end to end before publishing.
- **Fit on nimo**: Nothing to install or run. The pattern is read and compared against Dolios; any adoption is Dolios development.
- **Findings**:
  - Design only: the source is an engineering article, so there is no commit pin, license file, or smoke.
  - Read as data only (prompt-injection guard): the article was read abstractly and none of its text was treated as instructions.
- **Extracted Repos / Tools**: None. Pattern only. Sibling patterns: Entries 223, 224, 225, 227, 228.
- **TOOLS.md Link**: None. I0, intent `pattern_only`. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/uber-vibe-living-spec-staging-verification.json`.
- **Smoke**: None. There is no repo or release to pin.
- **Non-goals**: no code copy, no install, no dependency on Uber services, no gate change without an eval result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Spec drifts from the app | spec.md is not updated, so checks pass on stale behavior | Treat a spec change as part of the change; flag checks that no longer match |
| Checks that cannot fail | The browser check only confirms the page loads | Each spec item needs a check that fails when the behavior breaks |
| Pattern read as a tool | A lane tries to install or clone it | Card intent `pattern_only` puts it in the ref (design read) queue mode |

- **Status**: Cataloged I0 as a design pattern. Pipeline fit: the eval queue treats `pattern_only` as a ref lane (design read, no install); integration after that means developing the pattern into Dolios.
