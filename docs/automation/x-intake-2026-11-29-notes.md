# X intake 2026-11-29: entries 213-214 and stage cards

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/213-megamemory.md`, I0 awareness, stage card `data/stages/megamemory.json`. Complements
  codebase-memory-mcp (concepts and decisions vs symbols); it does not replace it.
- Entry `sources/entries/214-drawio-skill.md`, I0 awareness, stage card `data/stages/drawio-skill.json`.
- Smokes `examples/x-intake-local/smoke_213.py` and `smoke_214.py` (GitHub commit pins), 7 stub tests each. Both exit 2,
  because nothing is cloned or installed.

## Queue mode

- 213: `trial` gate. Decision recall with vs without MegaMemory on one Deanery repo; compare with codebase-memory-mcp and
  Graphify in one memory eval.
- 214: `trial` gate. One generated architecture diagram for a Deanery repo handoff doc.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_213 tests.test_x_intake_smoke_214
python3 examples/x-intake-local/smoke_213.py   # exit 2 with "pin matched"
python3 examples/x-intake-local/smoke_214.py   # exit 2 with "pin matched"
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Next

- Stage card backfill for entries 182-199 is still a separate change.
- Catalog HOLD 70-75 untouched. No Feature GO.
