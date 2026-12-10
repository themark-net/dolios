# X intake 2026-12-09: entry 222 and stage card

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/222-domyn-agents.md`, I0 awareness, stage card `data/stages/domyn-agents.json`.
  Open source coding-agent harness: tools run in a project-only container, policy enforced by code hooks before each tool call.
- Smoke `examples/x-intake-local/smoke_222.py` (GitHub commit pin bf87677), 7 stub tests. Exits 2, because nothing is
  installed.

## Queue mode

- 222: `trial` gate. On nimo, a venv under `$DOLIOS_TMP` pointed at the local OpenAI-compatible endpoint: same model and task
  set vs the current lane harness, plus one hook case that must block under a prompt-injection attempt. The `curl | sh` and
  `uv tool install` paths are not used.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_222
python3 examples/x-intake-local/smoke_222.py   # exit 2
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_eval_queue.py
```

## Next

- Catalog HOLD 70-75 untouched. No Feature GO.
