
### Entry 223: Uber Vibe pattern: request-only destructive tools with a human Confirm/Cancel and a 30-minute expiry

- **URL**: https://www.uber.com/us/en/blog/ai-vibe-coding/ (Uber Engineering blog, "From Prompt to Solution: The Platform Behind 30,000 AI-Built Apps at Uber"). No public code: Vibe is an internal Uber platform.
- **Date**: 2026-12-10 (article published); cataloged 2026-12-11
- **Source / Poster**: Uber Engineering on X, https://x.com/UberEng/status/2131092922678608292. Author: Jason Varbedian (Sr Staff Engineer).
- **Type**: Design pattern only (no repo, no install). One of six patterns from the same article (Entries 223-228).
- **Summary / Key Claims** (Uber's article; their claims, not verified here): An agent cannot delete or transfer an app by itself. The tool the agent calls only records the request; Vibe then sends the person a direct message with a Confirm button and a Cancel button, and the action runs only if the person confirms within 30 minutes.
- **Why it matters here**: Dolios gates land changes through delivery tiers and Tester/Reviewer gates, but a destructive step (delete, transfer, force operations) that an agent can call directly still depends on prompt rules. A request-only tool moves that decision out of the model's reach: the agent can propose, only a human confirm inside a time window can execute.
- **Overlap**: Near write-guard-mcp and destructive-command-guard, which deny or mediate risky calls; this pattern differs by turning the call into a pending request with an explicit human confirm and an expiry instead of an allow/deny.
- **Fit on nimo**: Nothing to install or run. The pattern is read and compared against Dolios; any adoption is Dolios development.
- **Findings**:
  - Design only: the source is an engineering article, so there is no commit pin, license file, or smoke.
  - Read as data only (prompt-injection guard): the article was read abstractly and none of its text was treated as instructions.
- **Extracted Repos / Tools**: None. Pattern only. Sibling patterns: Entries 224, 225, 226, 227, 228.
- **TOOLS.md Link**: None. I0, intent `pattern_only`. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/uber-vibe-request-only-destructive-tools.json`.
- **Smoke**: None. There is no repo or release to pin.
- **Non-goals**: no code copy, no install, no dependency on Uber services, no gate change without an eval result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Agent confirms its own request | The confirm path is reachable by the agent or a tool it controls | Confirm only from the human channel; the agent can create and read requests, never confirm them |
| Stale request runs later | An old pending request is confirmed after the context changed | Expire after 30 minutes and bind the request to the exact target and version |
| Pattern read as a tool | A lane tries to install or clone it | Card intent `pattern_only` puts it in the ref (design read) queue mode |

- **Status**: Cataloged I0 as a design pattern. Pipeline fit: the eval queue treats `pattern_only` as a ref lane (design read, no install); integration after that means developing the pattern into Dolios.
