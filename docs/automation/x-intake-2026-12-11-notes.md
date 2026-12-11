# X intake 2026-12-11: entries 223-228, Uber Vibe design patterns

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Six design-pattern entries from the Uber Engineering article on Vibe (https://www.uber.com/us/en/blog/ai-vibe-coding/, 2026-12-10; X: https://x.com/UberEng/status/2131092922678608292).
  Vibe is internal to Uber and has no public code, so these are design-only entries.
- Entries `sources/entries/223-uber-vibe-request-only-destructive-tools.md` through
  `sources/entries/228-uber-vibe-shorter-pointer-skills.md`, each with a stage card `data/stages/uber-vibe-*.json`.
- Stage I0, intent `pattern_only`. That intent is already used by MUE-X and claude-codex-settings, and the eval queue
  puts it in `ref` mode (a design read with no install). No new type or schema change.
- No smoke and no stub tests: there is no repo or release to pin.

## Patterns

- 223: request-only destructive tools (pending request, human Confirm/Cancel, 30-minute expiry).
- 224: zero-credential apps with identity passthrough through the MCP gateway; unverified callers refused.
- 225: graduated release control (staging slots, pointer rollback, graduate switch to git main releases).
- 226: living spec.md verified end to end by a headless browser on a staging slot before publish.
- 227: second-agent audit loop over past runs for unresolved issues and tool-call failures.
- 228: shorter pointer-style skills that point agents to tools, context, and examples.

## How to check

```
python3 scripts/catalog_check.py
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Next

- Ref-lane design reads per pattern; integration means developing the pattern into Dolios.
- Catalog HOLD 70-75 untouched. No Feature GO.
