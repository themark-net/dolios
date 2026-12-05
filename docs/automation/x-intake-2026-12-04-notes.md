# X intake 2026-12-04: entries 217-219 and stage cards

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/217-qwen4-35b-a3b.md`, I0 awareness, stage card `data/stages/qwen4-35b-a3b.json`. Open-weight
  35B-A3B MoE; successor candidate for the local `qwen3.6:35b` lane default.
- Entry `sources/entries/218-nightshift.md`, I0 awareness, stage card `data/stages/nightshift.json`. Plan room, autonomous
  shift, parking lot and per-item receipts; a reference for our handoff format.
- Entry `sources/entries/219-openshell.md`, I0 awareness, stage card `data/stages/openshell.json`. Policy-enforced agent
  sandbox with credential placeholders.
- Smokes `examples/x-intake-local/smoke_217.py` (Hugging Face revision pin), `smoke_218.py` and `smoke_219.py` (GitHub
  commit pins), 7 stub tests each. All exit 2, because nothing is downloaded, cloned or installed.

## Queue mode

- 217: `trial` gate. Q4_K_M vs `qwen3.6:35b` in the OpenCode lane on the same small task set.
- 218: `study` gate. Compare receipt and parking-lot fields with HANDOFF/DECISIONS.
- 219: `trial` gate. One catalog smoke inside a network-denied sandbox; no nimo system changes.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_217 tests.test_x_intake_smoke_218 tests.test_x_intake_smoke_219
python3 examples/x-intake-local/smoke_217.py   # exit 2
python3 examples/x-intake-local/smoke_218.py   # exit 2
python3 examples/x-intake-local/smoke_219.py   # exit 2
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Not kept this run

- Trialoom (smlayero/Trialoom): agent test environments with evidence reports; Commons Clause license, 9 commits old. Note only.
- FITQ trellis quant format: no repo or weights link yet. Note only.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO.
