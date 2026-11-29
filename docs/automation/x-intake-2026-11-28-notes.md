# X intake 2026-11-28: entries 211-212 and stage cards

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/211-deep-research-skill.md`, I0 awareness, stage card `data/stages/deep-research-skill.json`.
- Entry `sources/entries/212-qwen3.8-27b-pi-hermes-lora.md`, I0 awareness, stage card
  `data/stages/qwen3-8-27b-pi-and-hermes-lora.json`. Extends entry 206; it is not a duplicate.
- Smokes `examples/x-intake-local/smoke_211.py` (GitHub commit pin) and `smoke_212.py` (Hugging Face revision pin), 7 stub
  tests each. Both exit 2, because nothing is cloned, downloaded or installed.

## Queue mode

- 211: `trial` gate. Skill vs current research prompting on a few logged Deanery research tasks with local models.
- 212: no separate trial. Fold it into the 206 plan, with pi first.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_211 tests.test_x_intake_smoke_212
python3 examples/x-intake-local/smoke_211.py   # exit 2 with "pin matched"
python3 examples/x-intake-local/smoke_212.py   # exit 2 with "pin matched"
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Next

- Stage card backfill for entries 182-199 is still a separate change.
- Catalog HOLD 70-75 untouched. No Feature GO.
