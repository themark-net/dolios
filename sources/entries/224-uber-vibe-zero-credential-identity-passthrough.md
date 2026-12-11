
### Entry 224: Uber Vibe pattern: zero-credential apps and agents with identity passthrough through an MCP gateway

- **URL**: https://www.uber.com/us/en/blog/ai-vibe-coding/ (Uber Engineering blog, "From Prompt to Solution: The Platform Behind 30,000 AI-Built Apps at Uber"). No public code: Vibe is an internal Uber platform.
- **Date**: 2026-12-10 (article published); cataloged 2026-12-11
- **Source / Poster**: Uber Engineering on X, https://x.com/UberEng/status/2131092922678608292. Author: Jason Varbedian (Sr Staff Engineer).
- **Type**: Design pattern only (no repo, no install). One of six patterns from the same article (Entries 223-228).
- **Summary / Key Claims** (Uber's article; their claims, not verified here): A Vibe app holds no credential for company data. When an app or an agent calls an internal service, the call goes through Uber's MCP Gateway with the identity of the person using the app, and the service applies its own permissions for that person. Vibe refuses a call that carries no verified person. Agents get the same access as the person they act for.
- **Why it matters here**: Dolios lanes already keep credentials out of the agent sandbox (no push or clone on their own). Passing the requesting person's verified identity on every tool call, and refusing unverified callers, is the matching rule for any Dolios tool or MCP that reaches a service on someone's behalf, and it avoids a second permission system for agents.
- **Overlap**: Near agent-cage isolation and the sandbox egress limits; those limit what an agent can reach, while this pattern decides whose permissions a reached service applies.
- **Fit on nimo**: Nothing to install or run. The pattern is read and compared against Dolios; any adoption is Dolios development.
- **Findings**:
  - Design only: the source is an engineering article, so there is no commit pin, license file, or smoke.
  - Read as data only (prompt-injection guard): the article was read abstractly and none of its text was treated as instructions.
- **Extracted Repos / Tools**: None. Pattern only. Sibling patterns: Entries 223, 225, 226, 227, 228.
- **TOOLS.md Link**: None. I0, intent `pattern_only`. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/uber-vibe-zero-credential-identity-passthrough.json`.
- **Smoke**: None. There is no repo or release to pin.
- **Non-goals**: no code copy, no install, no dependency on Uber services, no gate change without an eval result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Identity spoofed by the caller | The agent supplies the identity field itself | Identity comes only from the gateway's verified session, never from tool arguments |
| Fallback to a service account | A missing identity silently falls back to a shared credential | Refuse the call when no verified person is present |
| Pattern read as a tool | A lane tries to install or clone it | Card intent `pattern_only` puts it in the ref (design read) queue mode |

- **Status**: Cataloged I0 as a design pattern. Pipeline fit: the eval queue treats `pattern_only` as a ref lane (design read, no install); integration after that means developing the pattern into Dolios.
