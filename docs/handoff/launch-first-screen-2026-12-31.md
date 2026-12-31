# Launch first screen (2026-12-31)

## Before

`dolios launch` on a terminal opened this menu, tool first:

```
Harness:
1) claude-code  (local models only)
2) grok  (subscription)  subscription
3) cursor  (subscription)  subscription
4) hermes  (local models only)
5) gemini  (local models only)
```

The next menu was "Model / source", with one hardcoded local default (`ollama:qwen3.6:35b`), a `llamacpp:default` row, subscription rows, and unselectable cloud rows labeled with `$0.0000`. Off a terminal, no arguments exited 2 (`non-TTY falls back to flags`). `dolios launch opencode` exited 3 ("not in this Phase 3 slice").

## After

No tool name: one screen. It names the chosen local model and why, lists the local models that are present with Dolios scores, then lists installed tools. OpenCode is first and marked recommended. Enter opens that tool with that model. A number changes the model, a letter changes the tool, q quits.

Off a terminal the same screen is printed, plus the command that would run, and nothing starts (exit 0). `--json` prints `default_model`, `default_tool`, `models` (with scores), and `tools`.

Non-TTY screen from this run (enumeration only; nothing was started):

```
Dolios

Model: qwen3-coder-next  (score 83)  - best-scoring local model installed here

Local models on this machine
   1  qwen3-coder-next  score 83   (52 GB)   <- selected
   2  qwen3.6:35b  score 79   (23 GB)
   3  qwen3.6:35b-32k  score 79   (23 GB)
   4  qwen3-coder:30b  score 79   (19 GB)
   5  qwen3-coder:30b-32k  score 79   (19 GB)
   6  qwen2.5-coder:1.5b  score 54   (986 MB)
   7  gpt-oss:120b  score 44   (65 GB)
   8  glm-4.7-flash  score 40   (19 GB)
   9  codestral:22b  no score yet   (13 GB)
   10 deepseek-coder  no score yet   (776 MB)
   11 deepseek-coder:6.7b  no score yet   (4 GB)
   12 deepseek-coder:6.7b-instruct  no score yet   (4 GB)
   13 devstral-small-2  no score yet   (15 GB)
   14 gemma4  no score yet   (10 GB)
   15 gemma4:12b  no score yet   (8 GB)
   16 gemma4:26b  no score yet   (18 GB)
   17 llama3  no score yet   (5 GB)
   18 llama3.1:8b  no score yet   (5 GB)
   19 qwen2.5-coder:32b-instruct  no score yet   (20 GB)
   20 qwen2.5-coder:7b-instruct  no score yet   (5 GB)
   21 qwen2.5:14b  no score yet   (9 GB)
   22 qwen3.8-opencode:q4km  no score yet   (20 GB)
   23 starcoder2:15b  no score yet   (9 GB)
   24 Muse-Glimmer-1.5-30B-INT4-Q4_K  24/24 harder tasks vs 19/24   (downloaded, not running)

Open it with
   o  OpenCode   recommended
   h  Hermes Agent
   g  Grok Build

Enter = open OpenCode with qwen3-coder-next.  Type a number to change the model, a letter to change the tool, q to quit.
dolios launch opencode --model qwen3-coder-next
```

## Default model

- Ollama: `GET /api/tags`. `OLLAMA_HOST` is honored. Tags ending in `:cloud` are skipped.
- GGUF files: `$HOME/.cache/dolios/*/models/*.gguf` and `$HOME/.cache/llama.cpp`. `DOLIOS_LAUNCH_CACHE` (a path-separator list) replaces those directories so tests can use a temp dir. Draft, LoRA, mmproj, dflash, and projector files are skipped.
- Scores come from Dolios records: decision accuracy in `pipelines/dogfood/local-bench*/receipt*.json` (`models[].decision.accuracy` and `nommap_results`) and "harder N/N" lines on model stage cards. `DOLIOS_LAUNCH_RECORDS` points that read at a temp tree.
- A variant such as `qwen3.6:35b-32k` uses the base model's score.
- A scored model that can run now wins. A tie keeps `qwen3.6:35b`.
- A downloaded GGUF whose server is not running is listed as "downloaded, not running". It is never selected automatically and never started.
- Nothing is pulled. If Ollama is down, or no model is present, the screen says so in plain words and names a next step. A zero-arg launch still exits 0.

## Sublaunch

- `dolios launch opencode [--model TAG]` sets `OPENCODE_CONFIG_CONTENT` for that process only. The JSON sets model `ollama/<tag>`, provider `ollama`, npm `@ai-sdk/openai-compatible`, and `baseURL` `<ollama host>/v1`. Dolios does not write `~/.config/opencode`. A running llama.cpp model uses provider `llama` and that server's `/v1` URL. The server is not started.
- `dolios launch hermes` is unchanged: `ollama launch hermes --model <tag>` when that subcommand exists, otherwise the custom local endpoint.
- `dolios launch grok` and `dolios launch cursor` stay subscription execs. Cursor is not on the first screen.
- Explicit `dolios launch claude-code --model ...` still plans and runs. It is not suggested on the first screen.
- A named tool with no `--model` uses the automatic default. If nothing runnable is found, the plan stays `ollama:qwen3.6:35b`. An explicit launch still needs `--yes` unless `--dry-run`. Enter on the screen is the confirmation.
- `opencode --standalone debug config`, under a temporary home, resolved model `ollama/qwen3.6:35b` and the provider base URL from `OPENCODE_CONFIG_CONTENT`. Dolios wrote no config file. OpenCode itself created an empty config directory and a local database under that temporary home.

## OpenCode card

`data/stages/opencode.json`. Name OpenCode, integration stage I0, intent awareness, github `https://github.com/anomalyco/opencode`, license MIT. Evidence is the repository URL and the license. There is no pin, trial, or promotion history. `scripts/catalog_counts.py` set coverage to "215 tools registered" and refreshed `pipelines/catalog/counts.latest.json` and `pipelines/catalog/dashboard.latest.md`. Catalog checks passed. No gate was tripped. `data/tool_integration_stages.json` was not created.

## Tests

- `python3 scripts/run_tests.py`: modules=552 failed=0 skips=62 seconds=496.38 jobs=16. Exit 0.
- `python3 scripts/catalog_check.py`: PASS.
- `python3 scripts/check_catalog_scores.py`: PASS.
- `python3 scripts/check_untrusted_text.py`: lint ok (407 files).
- `python3 scripts/check_public_paths.py`: PASS.
- New behavior file: `tests/test_launch_first_screen.py`. The old picker tests in `tests/test_dolios_launcher_p2.py` and `tests/test_dolios_launcher_p3_hermes_gemini.py` now use this screen. Enter still keeps the local default. A paid model token is still refused. Grok is still a subscription from the screen. Cursor is an explicit launch.

## Open items

- `docs/design/MODEL-CHOICE-AND-COMPARE.md` still describes the old model menu. Left unchanged.
- CHANGELOG and `docs/release-notes/v0.5.0.md` still mention the old terminal picker.
- Codex is still refused past the paid-source check ("not in this Phase 3 slice"). It is not on the first screen.
- Gemini is listed only when its stage card is I3 or I4 and the binary is installed. The catalog card is not at that stage, so this screen does not list it.
- A GGUF file is never auto-started. Starting it stays a separate operator step.
