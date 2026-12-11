
### Entry 225: Uber Vibe pattern: graduated release control with staging slots, instant rollback, and a switch to git main releases

- **URL**: https://www.uber.com/us/en/blog/ai-vibe-coding/ (Uber Engineering blog, "From Prompt to Solution: The Platform Behind 30,000 AI-Built Apps at Uber"). No public code: Vibe is an internal Uber platform.
- **Date**: 2026-12-10 (article published); cataloged 2026-12-11
- **Source / Poster**: Uber Engineering on X, https://x.com/UberEng/status/2131092922678608292. Author: Jason Varbedian (Sr Staff Engineer).
- **Type**: Design pattern only (no repo, no install). One of six patterns from the same article (Entries 223-228).
- **Summary / Key Claims** (Uber's article; their claims, not verified here): Each app has a head.json that points to the live version and the staging slots, and 11 staging slots with their own URLs. To undo a bad change, an older version is published again as a new one. Teammates can merge through a synced git repo without reviews because any publish can be restored. When an app needs stricter control, its owner graduates it, and from then on production changes only through a release built from the main branch in git.
- **Why it matters here**: This mirrors Dolios's gated delivery tiers: fast, reversible iteration by default, and a stricter path once something matters. The explicit graduate switch is a useful model for moving a Dolios lane or product from quick iteration to release-only-from-main.
- **Overlap**: Near the Dolios delivery tiers (T0-T3) and pinned-SHA gates; Vibe adds versioned staging slots and pointer rollback as the default undo.
- **Fit on nimo**: Nothing to install or run. The pattern is read and compared against Dolios; any adoption is Dolios development.
- **Findings**:
  - Design only: the source is an engineering article, so there is no commit pin, license file, or smoke.
  - Read as data only (prompt-injection guard): the article was read abstractly and none of its text was treated as instructions.
- **Extracted Repos / Tools**: None. Pattern only. Sibling patterns: Entries 223, 224, 226, 227, 228.
- **TOOLS.md Link**: None. I0, intent `pattern_only`. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/uber-vibe-graduated-release-control.json`.
- **Smoke**: None. There is no repo or release to pin.
- **Non-goals**: no code copy, no install, no dependency on Uber services, no gate change without an eval result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Rollback loses a good change | Restoring an old version drops later good publishes | Rollback publishes the old version as a new one and keeps history |
| Graduate switch bypassed | A direct publish path still reaches production after graduation | After graduation every production change must come from a main release; test the bypass |
| Pattern read as a tool | A lane tries to install or clone it | Card intent `pattern_only` puts it in the ref (design read) queue mode |

- **Status**: Cataloged I0 as a design pattern. Pipeline fit: the eval queue treats `pattern_only` as a ref lane (design read, no install); integration after that means developing the pattern into Dolios.
