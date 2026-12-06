# X intake 2026-12-05: entry 220 and stage card

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/220-minicpm5-15b-a2-5b.md`, I0 awareness, stage card `data/stages/minicpm5-15b-a2-5b.json`.
  Open-weight 15B-A2.5B MoE for on-device agents; claims to beat `qwen3.6:35b` at under half the size.
- Smoke `examples/x-intake-local/smoke_220.py` (Hugging Face revision pin), 7 stub tests. Exits 2, because nothing is
  downloaded.

## Queue mode

- 220: `trial` gate. Q8_0 vs `qwen3.6:35b` in the OpenCode lane on the same small task set (can share a run with 217).

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_220
python3 examples/x-intake-local/smoke_220.py   # exit 2
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Not kept this run

- L0p4Map (passive ARP/mDNS network topology mapper): network tooling, not agent work. Skip.
- Custom inference server for a DeepSeek model on a DGX Station: NVIDIA-only hardware. Skip.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO.
