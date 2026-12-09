# X intake 2026-12-08: entry 221 and stage card

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/221-magnitude.md`, I0 awareness, stage card `data/stages/magnitude.json`.
  Open source MoE inference engine that tiers experts across VRAM, RAM and SSD; claims AMD support.
- Smoke `examples/x-intake-local/smoke_221.py` (GitHub commit pin 5685ec5), 7 stub tests. Exits 2, because nothing is
  installed.

## Queue mode

- 221: `trial` gate. On nimo (Radeon 8060S, no NVIDIA), a carve-out-sized MoE GGUF vs llama.cpp/Ollama, then one MoE
  bigger than the carve-out. Source build or release artifact under `$DOLIOS_TMP`; the `curl | sh` installer is not used.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_221
python3 examples/x-intake-local/smoke_221.py   # exit 2
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Next

- Catalog HOLD 70-75 untouched. No Feature GO.
