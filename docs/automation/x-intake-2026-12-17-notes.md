# X intake 2026-12-17 (daily run): entries 236, 237, and 238

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/236-sabi-noema-1-5.md`, I0 awareness, stage card `data/stages/sabi-noema-1-5.json`.
  27B open-weight agentic coding model on Qwen3.8-27B with LoopRes (middle 32 layers run twice, 96 layers of
  compute at a 27B footprint). GGUF repo sabicap/sabi-noema-1.5-GGUF, Apache-2.0 (`cardData.license` apache-2.0),
  commit 87a26989 (lastModified 2026-12-16T19:29:16Z). BF16 repo sabicap/sabi-noema-1.5, same license, commit
  5124b31c. The smoke pins the GGUF repo. Source: @alex_verem's post
  https://x.com/alex_verem/status/2133504436139856008 quoting @sabi
  https://x.com/sabi/status/2133358778930385115 (watch list). Author tok/s figures are theirs, not verified.
- Entry `sources/entries/237-solospec.md`, I0 awareness, stage card `data/stages/solospec.json`.
  Lossless LoRA self-drafting speculative decoding (NVlabs/SoloSpec, MIT, commit da016f39, 2026-12-15T23:10:45Z).
  No separate draft model. Sources: @yume_arasaki
  https://x.com/yume_arasaki/status/2133602719441342801 and
  https://x.com/yume_arasaki/status/2133603057636417879 quoting @PavloMolchanov
  https://x.com/PavloMolchanov/status/2132752843060720071 (watch list). Author speedups are theirs, not verified.
- Entry `sources/entries/238-code-proof.md`, I0 awareness, stage card `data/stages/code-proof.json`.
  Lean 4 / Leanified Hoare Logic skill for finding bugs and proving their absence in sequential C
  (facebookresearch/code-proof, commit cfc46164, 2026-12-15T11:08:57Z). LICENSE is Apache-2.0 plus a header:
  the codebase is not for training, fine-tuning, distillation, evaluation, or other ML-model development.
  GitHub `license.spdx_id` is `NOASSERTION` because of that header. The smoke reads LICENSE at the pin and
  requires the Apache License Version 2.0 text. Source: @alex_verem's post
  https://x.com/alex_verem/status/2133592893822824682 in the thread
  https://x.com/alex_verem/status/2133592821722747385 (watch list).
- Smokes `examples/x-intake-local/smoke_236.py`, `smoke_237.py`, and `smoke_238.py`, stub tests (no network).
  236 is Hugging Face metadata only. 237 and 238 are GitHub metadata only. Exit 2: nothing is downloaded and
  nothing upstream is run. 238 records `NOASSERTION` and the header restriction as notes, not as a pass.

## Why these three passed triage

- Each has a public repo, a permissive license (Apache-2.0 or MIT), and no account, key, or spend.
- 236 is a local coding model with an explicit AMD Strix Halo timing claim and a GGUF build that fits the
  nimo memory class. That is a direct comparison with the current local coding model.
- 237 is a decode method whose adapters (92M-402M) and 26B-30B targets fit the same memory class. It stays
  catalog-only until a non-NVIDIA serving path is checked. NVFP4 checkpoints are NVIDIA-only.
- 238 is a CPU proof skill. Lean 4 does not need a GPU. The license header limits use to code verification.

## Nimo fit

- 236 Sabi-Noema-1.5: direct fit (AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no NVIDIA).
  Authors report 12-13 tok/s base and 36-40 tok/s with DFlash2 drafters on that class of machine. A trial has
  to apply `llama_cpp_loopres.patch` so 23 LoopRes router tensors stay in FP32. Not tried in this intake.
- 237 SoloSpec: partial. Adapter size and the 26B-30B targets fit the carve-out, and BF16 PyTorch / vLLM paths
  exist on paper. ROCm vLLM and SGLang speculative serving are unverified. Catalog-only at I0.
- 238 code-proof: direct CPU/RAM fit. Proof checking is local and does not need NVIDIA. Use only as a
  code-verification skill. Do not use it to train, fine-tune, distill, evaluate, or develop ML models.

## Queue mode

- 236 Sabi-Noema-1.5: `trial`. High-priority eval candidate. Optional keyless trial on nimo under `$DOLIOS_TMP`
  against the current local coding model on one small task, after llama.cpp in that tree has the LoopRes patch.
  No file download in this intake. No paid key, no account, no HF token, no Feature GO. Not listed in
  `eval/catalog-queue/exclusions.tsv`.
- 237 SoloSpec: `trial` row, gate text is catalog-only. Do not start a serving trial until a non-NVIDIA path is
  checked on nimo under `$DOLIOS_TMP`. Not excluded. No Feature GO.
- 238 code-proof: `trial`. Optional keyless CPU trial on nimo under `$DOLIOS_TMP` as a code-verification skill
  with Lean 4. The license header still applies. Not excluded. No Feature GO.

## Eval trial note (236)

Sabi-Noema-1.5 is the one to try first. The comparison is the current local coding model on nimo, one small
task, keyless, under `$DOLIOS_TMP`. Author Strix Halo speeds (12-13 tok/s, 36-40 tok/s with DFlash2) stay
unverified until that trial measures them. The GGUF pin is 87a26989. Do not pull the BF16 repo for that trial
unless the quant is too weak. Do not run `setup_llamacpp.sh`.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_236 tests.test_x_intake_smoke_237 tests.test_x_intake_smoke_238
python3 examples/x-intake-local/smoke_236.py   # exit 2: metadata only, model not run
python3 examples/x-intake-local/smoke_237.py   # exit 2: metadata only, serving engine not run
python3 examples/x-intake-local/smoke_238.py   # exit 2: metadata only, skill not run
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
```

## Smoke and test results (2026-12-17)

- Stub tests: `python3 -m unittest tests.test_x_intake_smoke_236 tests.test_x_intake_smoke_237 tests.test_x_intake_smoke_238` ran 43 tests, OK (14 + 14 + 15). No network.
- `smoke_236.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Pin 87a26989, license apache-2.0, and `llama_cpp_loopres.patch` matched. Weights were not downloaded and the model was not run. A `llama-cli` binary was already on PATH; it was not run.
- `smoke_237.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Commit da016f39 and MIT matched. Serving engine not installed and not run.
- `smoke_238.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Commit cfc46164 matched. LICENSE body is Apache-2.0. Recorded `spdx_id` `NOASSERTION` and the header restriction. Lean 4 / the skill not installed and not run.

## Next (236, 237, 238)

- Catalog HOLD 70-75 untouched. No Feature GO.
