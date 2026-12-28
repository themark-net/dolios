# X intake 2026-12-27: entry 250

Public catalog notes for this intake. Operator records stay in the private ops repo.
2026-12-27 daily X intake. One keeper from the @alex_verem watch list, I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/250-tinyasr.md`, I0, stage card `data/stages/tinyasr.json`.
  TinyASR. Code repo `dkaraush/tinyasr`, GPL-3.0, default branch `main`, pin
  `39021c5372df3d311c9968583c60331e03ab097b` (committed 2026-12-23T10:43:21Z;
  repo created 2026-11-09). Model repo `TelegramMessenger/TinyASR`, license
  `gpl-3.0`, not gated, sha `7a22af6ecb5b28aab96afb92be6b528b079a4d7d`
  (lastModified 2026-12-23T08:54:44Z), `LICENSE` in the file list. Demo
  https://dkaraush.github.io/tinyasr/web/ . Benchmark
  https://dkaraush.github.io/tinyasr/benchmark.html . Source: @alex_verem
  https://x.com/alex_verem/status/2137141195671478284.
- Smoke `examples/x-intake-local/smoke_250.py` (19 stub tests). The stub tests
  use no network. Nothing was installed. No model file was downloaded. The
  library was not built. No audio was transcribed.

## Why this passed triage

- Public code and a public model repo, not gated, no paid key to read either.
  Per-language packs are about 30-38 MiB, under the nimo carve-out and under
  the 25 GB pull hard stop. License is GPL-3.0 for the code and `gpl-3.0` for
  the model repo. That is copyleft: fine for local use, and a link into a
  distributed Dolios component would impose GPL terms.
- It is an on-device multilingual speech-to-text library (Rust, C API, CPU
  SIMD) and a later trial candidate beside the local speech-to-text path.
  Upstream WER and realtime figures are not a Dolios measurement.
- The library was not built here. The upstream build line was not run.

## Nimo fit

- AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no
  NVIDIA. Upstream is CPU-only, with AVX-512 VNNI and AVX2 kernels, so it can
  run on the Strix Halo Zen 5 CPU. Packs are about 30-38 MiB. Upstream says
  there are no external dependencies. This intake did not build the crate and
  did not download model files.
- A trial is a local build under `$DOLIOS_TMP`, then one short clip beside
  `examples/voice-stt-edge`. Not done at I0.

## Eval trial

- The local speech-to-text path is `examples/voice-stt-edge`.
  `make voice-stt-install` creates `examples/voice-stt-edge/.venv` with
  faster-whisper (openai-whisper or a whisper CLI are fallbacks). `stt_edge.py`
  defaults `VOICE_STT_WHISPER_MODEL` to `base.en` and loads faster-whisper with
  `device="cpu"`. This repo does not name whisper-large-v3-turbo.
- A later trial would compare TinyASR with that path on one short clip. The
  intake framing of an about 90x smaller footprint is against a large Whisper,
  which this tree does not load. It is not a measurement against `base.en`,
  and this intake does not claim a VRAM saving. The post says Whisper Large v3
  is still more accurate on English. A reply on the post said the comparison
  is INT4 single-language-pack models versus unquantized multilingual Whisper.
  Potential: medium.

## Queue mode

Regenerated queue: 196 data rows, excluded 12. Slug order of the previous rows
is unchanged. `tinyasr` was inserted in order, and later `n` values shifted.
No shared row changed except its `n`.

- 250 `tinyasr`: row n=72, mode `trial`. Not listed in
  `eval/catalog-queue/exclusions.tsv`. Optional keyless trial on nimo under
  `$DOLIOS_TMP` of a local build beside `examples/voice-stt-edge`
  (faster-whisper, default `base.en`) on one short clip. No file download in
  this intake. No Feature GO.

## Other candidates this run

This batch catalogs the one named entry only. Catalog HOLD 70-75 was not edited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_250
python3 examples/x-intake-local/smoke_250.py   # exit 2; metadata only; library not built
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

`python3 -m pytest` is not installed on this interpreter. The unittest module
is the same file.

## Smoke and test results (2026-12-27)

- `python3 -m unittest tests.test_x_intake_smoke_250`: 19 tests, all PASS,
  skips=0. No network. No model-file download. No library build. No audio
  transcribed. No package install.
- The same module inside `scripts/run_tests.py`, with the 17 modules
  `scripts/test_select.py` selected for this diff (`mode=affected`) plus the
  seven modules the 2026-12-24 intake ran for a `queue.tsv` change: 24 modules,
  failed=0, skips=0, seconds=32.83, jobs=16. The full `tests/test_*.py` suite
  was not run.
- Host smoke, receipt outside the repo, `HOME` and `DOLIOS_TMP` pointed at an
  empty temp dir: `smoke_250.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason:
  code pin `39021c5372df3d311c9968583c60331e03ab097b` (GPL-3.0) and model pin
  `7a22af6ecb5b28aab96afb92be6b528b079a4d7d` (`gpl-3.0`, LICENSE listed)
  matched; library not built and no audio transcribed. The fetch recorded
  commit type `commit`, default branch `main`, and `has_license_file` true.
  `built` false. `transcribed` false. No upstream program was executed.
- `scripts/catalog_check.py` PASS. Stage cards 56, stage-only 152, including
  TinyASR. No TOOLS.md row and no `data/tools.json` row.
- `scripts/check_untrusted_text.py` on the stage card, the entry, the smoke,
  the README section, and the stub tests: untrusted-text lint ok (5 files).
  `scripts/check_legacy_names.py` PASS. `scripts/check_public_paths.py --paths`
  on the changed files, including this note, PASS. The note was linted on its
  own and passed.
- Counts regenerated from the stage cards: 208 tools registered (was 207). I0
  98 (was 97). Awareness 100 (was 99). `tinyasr` is `trial`. It is not
  excluded. The new card has no `tier_ceiling`, so the missing-field count for
  that field went from 66 to 67. No ceiling was raised. `catalog_auto_raise.py
  --slug tinyasr --dry-run` printed skip, `R-modularity-gate: no verdict`, and
  wrote nothing. The card raises no hard stop.
- Checked on 2026-12-27 with no token: the GitHub API for `dkaraush/tinyasr`
  (pin commit reachable, SPDX `GPL-3.0`, default branch `main`) and the
  Hugging Face model API for `TelegramMessenger/TinyASR` (sha, license
  `gpl-3.0`, LICENSE in siblings). Model files were not downloaded.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- Stay at I0 until a later trial builds the library under `$DOLIOS_TMP` and
  transcribes one short clip beside `examples/voice-stt-edge`. Do not treat a
  metadata match as that trial.
- GPL-3.0 stays a local-use license. Do not link the library into a distributed
  Dolios component without a license decision.
- Do not download model files in a catalog pass. Do not run the upstream build
  line in a catalog pass.
