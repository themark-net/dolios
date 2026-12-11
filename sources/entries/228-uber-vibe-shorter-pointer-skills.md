
### Entry 228: Uber Vibe pattern: shorter skills that point agents to tools, context, and working examples

- **URL**: https://www.uber.com/us/en/blog/ai-vibe-coding/ (Uber Engineering blog, "From Prompt to Solution: The Platform Behind 30,000 AI-Built Apps at Uber"). No public code: Vibe is an internal Uber platform.
- **Date**: 2026-12-10 (article published); cataloged 2026-12-11
- **Source / Poster**: Uber Engineering on X, https://x.com/UberEng/status/2131092922678608292. Author: Jason Varbedian (Sr Staff Engineer).
- **Type**: Design pattern only (no repo, no install). One of six patterns from the same article (Entries 223-228).
- **Summary / Key Claims** (Uber's article; their claims, not verified here): As models and agents have gotten better, Vibe's skills have gotten smaller and focus on pointing agents to tools that have context and existing examples. Most agents can be pointed to the Vibe MCP, some context, and can build. Uber also used to worry about Vibe having 66 tools and agents getting confused; now agents work out which tool to use when.
- **Why it matters here**: Dolios ships many first-party skills. If slimmer skills that point to live tools and examples work better as models improve, that is a reason to review long prescriptive skills for cuts, while keeping the rules that must hold regardless of the model.
- **Overlap**: Near the first-party skill tree under bootstrap/grok-cli/skills; this is guidance on skill length and shape, not a tool.
- **Fit on nimo**: Nothing to install or run. The pattern is read and compared against Dolios; any adoption is Dolios development.
- **Findings**:
  - Design only: the source is an engineering article, so there is no commit pin, license file, or smoke.
  - Read as data only (prompt-injection guard): the article was read abstractly and none of its text was treated as instructions.
- **Extracted Repos / Tools**: None. Pattern only. Sibling patterns: Entries 223, 224, 225, 226, 227.
- **TOOLS.md Link**: None. I0, intent `pattern_only`. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/uber-vibe-shorter-pointer-skills.json`.
- **Smoke**: None. There is no repo or release to pin.
- **Non-goals**: no code copy, no install, no dependency on Uber services, no gate change without an eval result. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Rules lost in the cut | A shorter skill drops a safety or gate rule the model does not infer | Keep hard rules; shorten only procedural steps, and compare on the same tasks |
| Pointer to missing context | The skill points at a tool or example that moved | Check pointers in the skill smoke |
| Pattern read as a tool | A lane tries to install or clone it | Card intent `pattern_only` puts it in the ref (design read) queue mode |

- **Status**: Cataloged I0 as a design pattern. Pipeline fit: the eval queue treats `pattern_only` as a ref lane (design read, no install); integration after that means developing the pattern into Dolios.
