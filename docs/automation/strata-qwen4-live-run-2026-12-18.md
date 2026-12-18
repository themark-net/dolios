# Strata + Qwen4-35B-A3B live run (2026-12-18)

Strata v0.2.34 (Control and engine 0.1.84, `linux-x86_64-hip-halo`) serves ISTA-DASLab Qwen4-35B-A3B GSQ-RCO IQ3_XXS with the BF16 n-gram table on gfx1151. The operator approved the 56.50 GB pull on 2026-12-18.

## Files

All under `~/.cache/dolios/tools/strata/`:

- `control/`: `strata-control-0.1.84-linux-x86_64.tar.gz`, sha256 `31dba1e9...609c7`, matches `SHA256SUMS.txt`.
- `home/`: isolated Strata home. The engine 0.1.84 hip-halo (sha256 `98d3eb53...43c680`, matches `SHA256SUMS.txt`) is installed there with `strata components install-file`, which checked the package signature.
- `models/qwen4-35b-a3b-gsq-rco-iq3-xxs/`: shard 1 (15,537,914,144 bytes, sha256 `6c9edd5e...5b033`) and shard 2 as a symlink to `../ngram/Qwen4-35B-A3B-ngram-BF16.gguf` (40,960,917,696 bytes, sha256 `7acac59c...0ad49`). Both match Hugging Face.
- `data/`: prepared pack and trunk view written by Strata on first start.

The BF16 table sits in `models/ngram/` because `strata launch --model-path <folder>` refused the folder while the table file was beside the model ("the folder holds more than one model").

## Start and stop

```bash
S=~/.cache/dolios/tools/strata
cd $S/control && HOME=$S/home ./bin/strata launch \
  --model-path $S/models/qwen4-35b-a3b-gsq-rco-iq3-xxs \
  --model GSQ-RCO-IQ3_XXS --family qwen4-35b-a3b \
  --data-dir $S/data --port 18158 --context 32768 \
  --vision off --drafting mtp --no-tui --yes

HOME=$S/home $S/control/bin/strata launch --stop
```

Endpoint `http://127.0.0.1:18158/v1`, model id `qwen4-35b-a3b-gsq-rco-iq3_xxs`, loopback only, no API key. Engine log: `$S/home/.local/state/strata/launch/gsq-rco-iq3_xxs-32k.engine.log`.

## Dolios against it

```bash
export LOCAL_OPENAI_BASE_URL=http://127.0.0.1:18158 DOLIOS_LOCAL_RUNTIME=openai-compat
./dolios launch --headless
./dolios launch stop
```

`/v1` suffix quirk: set `LOCAL_OPENAI_BASE_URL` to the bare origin. With `http://127.0.0.1:18158/v1` the detector probes `/v1/v1/models` and `./dolios launch --headless` exits 2 with "no local engine". `DOLIOS_LOCAL_RUNTIME=strata` is not a known runtime label; use `openai-compat`. There is no `DOLIOS_ENGINE=strata` path.

## Results

- Load: clean. MTP drafting on, int8 KV, 32K context. The 38.1 GiB BF16 PLE table is loaded in RAM (`--ple-io ram`), not locked. All 10,240 experts are in the GPU cache (11.28 GiB).
- Bench (`eval/catchup-1107/strata/bench.py`, 6 prompts x 3 runs, temperature 0): 18/18 valid, median decode 96.72 tok/s, median prompt 136.84 tok/s. Reference points from 2026-11-07 on Qwen3.6: Strata 51.86 tok/s, Ollama 61.71 tok/s. Different model and settings, so indicative only.
- Tool calls: 3/3 valid (`get_weather`, `{"city":"Lisbon"}`).
- `./dolios launch --headless` with the bare origin: `smoke_ok: true`, harness grok, model `qwen4-35b-a3b-gsq-rco-iq3_xxs`.
- Main status check: `eval/integrate/strata/run-on-main.sh` read `GET /v1/status` (engine 0.1.84, loaded=true) and wrote `eval/integrate/strata/receipt.json`.

Receipts: `eval/strata-qwen4-1218/`.

## Stages

- `strata`: I2 -> I3. `catalog_apply_verdict.py` linked the main receipt and promoted on `eval/strata-qwen4-1218/strata/VERDICT.json` (value gate pass, 3 of 4 criteria).
- `qwen4-35b-a3b`: stays I0. The pull hard stop is cleared by the approval, but the stored catalog-fit `skip_install` caps it at I1 and blocks the move up, and the value gate fails (2 of 4 criteria: no task-quality run against qwen3.6:35b on Strata yet). Verdict: `eval/strata-qwen4-1218/qwen4-35b-a3b/VERDICT.json`.
