# X intake 2026-11-30: entries 215-216 and stage cards

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/215-nano-onto.md`, I0 awareness, stage card `data/stages/nano-onto.json`. Rule-checked agent
  actions and approvals over MCP; a pattern for moving tier rules from prose into code.
- Entry `sources/entries/216-hyper-extract.md`, I0 awareness, stage card `data/stages/hyper-extract.json`. Document to
  graph extraction with a local OpenAI-compatible model.
- Smokes `examples/x-intake-local/smoke_215.py` and `smoke_216.py` (GitHub commit pins), 7 stub tests each. Both exit 2,
  because nothing is cloned or installed.

## Queue mode

- 215: `trial` gate. One T3 landing rule as a nano-onto action; refusal rate rule-in-prompt vs rule-in-code.
- 216: `trial` gate. Extract one repo's handoffs locally; compare with MegaMemory (213) in one memory eval.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_215 tests.test_x_intake_smoke_216
python3 examples/x-intake-local/smoke_215.py   # exit 2 with "pin matched"
python3 examples/x-intake-local/smoke_216.py   # exit 2 with "pin matched"
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Next

- Catalog HOLD 70-75 untouched. No Feature GO.
