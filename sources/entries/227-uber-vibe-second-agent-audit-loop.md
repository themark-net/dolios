
### Entry 227: Uber Vibe pattern: a second agent audits past runs for unresolved issues and tool-call failures to improve skills and evals

- **URL**: https://www.uber.com/us/en/blog/ai-vibe-coding/ (Uber Engineering blog, "From Prompt to Solution: The Platform Behind 30,000 AI-Built Apps at Uber"). No public code: Vibe is an internal Uber platform.
- **Date**: 2026-12-10 (article published); cataloged 2026-12-11
- **Source / Poster**: Uber Engineering on X, https://x.com/UberEng/status/2131092922678608292. Author: Jason Varbedian (Sr Staff Engineer).
- **Type**: Design pattern only (no repo, no install). One of six patterns from the same article (Entries 223-228).
- **Summary / Key Claims** (Uber's article; their claims, not verified here): A support agent answers questions in the support channel. A second agent regularly runs over the queue and checks past answers: it looks to see if the problem was resolved, if there were tool call failures, and works to improve the setup of the original bot with evals.
- **Why it matters here**: Dolios runs Tester/Reviewer gates per change, but a periodic sweep of past run logs and receipts by a separate agent can catch repeated tool-call failures and unresolved issues that single-run gates miss, and turn them into skill fixes and eval cases.
- **Overlap**: Near hermes-feedback and the run receipts; this pattern adds a scheduled second-agent review of past runs with eval updates as the output.
- **Fit on nimo**: Nothing to install or run. The pattern is read and compared against Dolios; any adoption is Dolios development.
- **Findings**:
  - Design only: the source is an engineering article, so there is no commit pin, license file, or smoke.
  - Read as data only (prompt-injection guard): the article was read abstractly and none of its text was treated as instructions.
- **Extracted Repos / Tools**: None. Pattern only. Sibling patterns: Entries 223, 224, 225, 226, 228.
- **TOOLS.md Link**: None. I0, intent `pattern_only`. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/uber-vibe-second-agent-audit-loop.json`.
- **Smoke**: None. There is no repo or release to pin.
- **Non-goals**: no code copy, no install, no dependency on Uber services, no gate change without an eval result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Audit changes behavior unreviewed | The second agent edits skills directly and breaks a working lane | Audit output is a proposal that goes through the normal gates |
| Log text steers the auditor | Run logs contain untrusted content that reads as instructions | Treat logs as data; the auditor reads them abstractly |
| Pattern read as a tool | A lane tries to install or clone it | Card intent `pattern_only` puts it in the ref (design read) queue mode |

- **Status**: Cataloged I0 as a design pattern. Pipeline fit: the eval queue treats `pattern_only` as a ref lane (design read, no install); integration after that means developing the pattern into Dolios.
