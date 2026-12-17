# X intake 2026-12-16 (daily run): entries 234 and 235

Public catalog notes for this intake batch. Operator records stay in the private ops repo.
The 2026-12-14 and 2026-12-15 runs did not run; this run covers that window.

## What landed

- Entry `sources/entries/234-omega.md`, I0 awareness, stage card `data/stages/omega.json`.
  TypeScript framework for long-running, self-improving agent teams (future-agi/omega, Apache-2.0, tag v1.4.1,
  commit 1e03d0e). npm `@future-agi/omega` dist-tag latest was 1.4.2 at check time (ahead of the tag; note only).
  Source: @alex_verem's post https://x.com/alex_verem/status/2133155689434591540 (watch list).
  README timing figures are the vendor's claims, not verified.
- Entry `sources/entries/235-goose.md`, I0 awareness, stage card `data/stages/goose.json`.
  Extensible open agent, desktop and CLI, MCP and ACP, local Ollama (aaif-goose/goose, formerly block/goose,
  Apache-2.0, tag v1.63.0, commit b36eb94). Part of the Agentic AI Foundation at the Linux Foundation.
  Source: @alex_verem's post https://x.com/alex_verem/status/2132883707350659370 (watch list).
  The documented CLI installer is a piped shell script and was not run.
- Smokes `examples/x-intake-local/smoke_234.py` and `smoke_235.py`, stub tests (no network). GitHub metadata only
  (tag ref type commit at the pin, license spdx_id Apache-2.0). Exit 2: the tool is not run. Never imports Node, npm,
  a Rust toolchain, or the upstream tree. Omega may record the npm dist-tag latest; that value is not a verdict.

## Queue mode

- 234 Omega: `trial`. Optional keyless trial on nimo under `$DOLIOS_TMP` with Node.js 22.18+, provider
  `ollama:<local model>` (or an OpenAI-compatible llama.cpp server), one small verified-outcome task beside the
  current Dolios harness. No paid key, no account, no OAuth sign-in, no Feature GO. Not listed in
  `eval/catalog-queue/exclusions.tsv`.
- 235 goose: `trial`. Optional keyless trial on nimo under `$DOLIOS_TMP` using the pinned release tarball (verify
  against release checksums), provider Ollama with a local model, one small task. No piped-shell installer, no
  Feature GO. Not excluded.

## Other candidates this run

- SurfSense (Apache-2.0 local NotebookLM-style app): LATER.
- LibreDesk, PdfCraft, DocuSeal, Grist, Docmost, ERPNext (same thread as goose): SKIP, off-core.
- Epochal Search/Fetch APIs: SKIP, needs API key signup.
- RetoolOS: SKIP, hosted product.
- NostrFace model mirror: SKIP, not a Dolios tool.
- trading/money, AI video/music/drug-discovery models, OWASP list, n8n/Cloudflare Workers tutorials, model reviews, opinion, travel: SKIP.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_234 tests.test_x_intake_smoke_235
python3 examples/x-intake-local/smoke_234.py   # exit 2: metadata only, tool not run
python3 examples/x-intake-local/smoke_235.py   # exit 2: metadata only, tool not run
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
```

## Next (234, 235)

- Catalog HOLD 70-75 untouched. No Feature GO.
