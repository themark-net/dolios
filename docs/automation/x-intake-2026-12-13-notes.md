# X intake 2026-12-13 (daily run): entry 233 and stage card

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/233-clef-2.md`, I0 awareness, stage card `data/stages/clef-2.json`.
  Open-weight multimodal typed-decision model: state plus typed questions (`noul` / `choice` / `score`) to option
  probabilities in one forward pass, with a `systemone()` adapter for the Jev/SystemOne `POST /v1/systemone` body, the
  same wire as Entry 086 Laya and the ADR-0016 decision layer (Cloudflare/clef-2, Apache-2.0, ungated, HF revision 0fe0dd3,
  about 113.9 GB BF16). Sibling Clef v1 (Cloudflare/clef, revision 171287b, about 55.0 GB) is noted in the entry, not
  cataloged separately. Source: @victormustar's post https://x.com/victormustar/status/2131676479821955304 (bookmark);
  the "12/12 wins vs Jev 1.14" figure is Cloudflare's claim, not verified.
- Smoke `examples/x-intake-local/smoke_233.py`, 12 stub tests (no network). Hugging Face metadata only; exits 2 because
  the files total 113870203964 bytes, over the nimo 64 GiB VRAM budget, and nothing is downloaded. Never imports torch.

## Queue mode

- 233 Clef-2: `catalog-only`. Too big for nimo (BF16 files alone exceed the VRAM carve-out; no quantized weights).
  Listed in `eval/catalog-queue/exclusions.tsv` so no trial lane starts, like the Entry 153 GGUF.
- 233 sibling Clef v1: `trial` gate. Read `joint_schema_model.py` and the processor/tokenizer `.py` files at the pin
  first (loading uses `trust_remote_code`). Then, after an approved over-25 GB GPU pull, on nimo under `$DOLIOS_TMP` with
  ROCm torch: call `systemone()` on the existing typed-decisions trial (`examples/typed-decisions-local`,
  `data/decision-gates/laya-trial.cases.v0.json`, 48 labeled cases, gate 0.85) beside the current ADR-0016 lane and Laya.
  No HF token, no account, no key.

## Other candidates this run

- git-bolt: DUP, Entry 232.
- Orca: DUP, Entry 229.
- MiniCPM5: DUP, Entry 220.
- llama.cpp: DUP, already cataloged.
- Graphify: DUP, Entry 121.
- Demolab: DUP, Entry 211.
- VoiceStudio: SKIP, off-core and seen before.
- Forma (agent 3D modeling): SKIP, off-core.
- awesome-free-ai-apis: SKIP, needs sign-ups and keys.
- hire-your-mck (Claude-skill consulting decks): SKIP, off-core.
- llm.asm (bare-metal assembly LLM): NOTE, novelty; overlaps an earlier asm LLM OS note.
- "Plumb" 51-agent offensive hacking factory: SKIP, no link and offensive security.
- KV-cache techniques explainer: NOTE only, no repo.
- Braintrust MCP `send_feedback` tip: NOTE only, hosted service.
- SEO, marketing, money and trading posts: SKIP.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_233
python3 examples/x-intake-local/smoke_233.py   # exit 2: metadata only, over the nimo budget
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
```

## Next (233)

- Catalog HOLD 70-75 untouched. No Feature GO. CUA-S1-FORMS stays primary local.
