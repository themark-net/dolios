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

No tool name: one screen. It names the chosen local model and why, lists the practical local models (five, unless fewer are installed), then lists installed tools. OpenCode is first and marked recommended. Enter opens that tool with that model. A number changes the model, `a` or `all` shows every model, a letter changes the tool, q quits.

Off a terminal the same compact screen is printed, plus the command that would run, and nothing starts (exit 0). `--json` still lists every model, with scores, plus `default_model`, `default_tool`, and `tools`.

Non-TTY screen from this run (enumeration only; nothing was started):

```
Dolios

Model: qwen3.6:35b  (score 79)  - best score among fast, reliable models here

Local models on this machine
   1  qwen3.6:35b  score 79   (23 GB)   <- selected
   2  qwen3-coder:30b  score 79   (19 GB)
   3  qwen2.5-coder:1.5b  score 54   (986 MB)
   4  glm-4.7-flash  score 40   (19 GB)
   5  codestral:22b  no score yet   (13 GB)
   a = show all 24 models

Open it with
   o  OpenCode   recommended
   h  Hermes Agent
   g  Grok Build   uses its own subscription model

Enter = open OpenCode with qwen3.6:35b.  Type a number to change the model, a letter to change the tool, q to quit.
dolios launch opencode --model qwen3.6:35b --yes
```

## Default model

- Ollama: `GET /api/tags`. `OLLAMA_HOST` is honored. Tags ending in `:cloud` are skipped.
- GGUF files: `$HOME/.cache/dolios/*/models/*.gguf` and `$HOME/.cache/llama.cpp`. `DOLIOS_LAUNCH_CACHE` (a path-separator list) replaces those directories so tests can use a temp dir. Draft, LoRA, mmproj, dflash, and projector files are skipped.
- Scores come from Dolios records: decision accuracy in `pipelines/dogfood/local-bench*/receipt*.json` (`models[].decision.accuracy` and `nommap_results`) and "harder N/N" lines on model stage cards. `DOLIOS_LAUNCH_RECORDS` points that read at a temp tree.
- A variant such as `qwen3.6:35b-32k` uses the base model's score, and the same base name for cold-load results and decode speed.
- The automatic default is the best score among models that are fast and reliable on the runtime that would serve them. A model stays selectable, but is not the default, when its latest real bench on that runtime failed (cold-load timeout or the same kind of failure), when the installed weights are larger than about 40 GB, or when the median decode speed for that runtime is below about 40 tok/s. The median is one number per bench run, not every sample inside a run, so one slow run under load does not drop a model that is usually fast. No speed figure does not exclude a model. A later successful run clears an older failure. A success on a different runtime does not.
- A tie among those models keeps `qwen3.6:35b`.
- If every runnable model fails that check, Dolios still picks the best score it can run and says that no fast, reliable model is installed. It does not crash.
- The compact screen shows the top five practical models. Context-size variants (for example qwen3.6:35b-32k) collapse into their base row, so these are distinct models; every variant remains in the full list. `a` or `all` shows the full list. The count on that line is computed. Five or fewer models omit the line. A model the user selects stays visible after the list folds back. `a` is not given to a tool.
- A downloaded GGUF whose server is not running is listed as "downloaded, not running". It is never selected automatically and never started.
- Nothing is pulled. If Ollama is down, or no model is present, the screen says so in plain words and names a next step. A zero-arg launch still exits 0.

## Sublaunch

- `dolios launch opencode [--model TAG]` sets `OPENCODE_CONFIG_CONTENT` for that process only. The JSON sets model `ollama/<tag>`, provider `ollama`, npm `@ai-sdk/openai-compatible`, and `baseURL` `<ollama host>/v1`. Dolios does not write `~/.config/opencode`. A running llama.cpp model uses provider `llama` and that server's `/v1` URL. The server is not started.
- When the installed OpenCode supports `--standalone`, Dolios passes it. OpenCode 2's shared background server ignores `OPENCODE_CONFIG_CONTENT`; a private server applies the chosen model. Older OpenCode builds launch as before.
- Opening the screen with `dolios launch --model TAG` selects that installed model. The command printed off a terminal includes `--yes` so copying it starts the session.
- `dolios launch hermes` is unchanged: `ollama launch hermes --model <tag>` when that subcommand exists, otherwise the custom local endpoint.
- `dolios launch grok` and `dolios launch cursor` stay subscription execs. On the screen, Grok Build and Cursor (when `cursor-agent` is installed) are labeled as using their own subscription model. Enter on those rows does not pass the local model.
- Explicit `dolios launch claude-code --model ...` still plans and runs. It is not suggested on the first screen.
- A named tool with no `--model` uses the automatic default. If nothing runnable is found, the plan stays `ollama:qwen3.6:35b`. An explicit launch still needs `--yes` unless `--dry-run`. Enter on the screen is the confirmation.
- `opencode --standalone debug config`, under a temporary home, resolved model `ollama/qwen3.6:35b` and the provider base URL from `OPENCODE_CONFIG_CONTENT`. Dolios wrote no config file. OpenCode itself created an empty config directory and a local database under that temporary home.

## OpenCode card

`data/stages/opencode.json`. Name OpenCode, integration stage I0, intent awareness, github `https://github.com/anomalyco/opencode`, license MIT. Evidence is the repository URL and the license. There is no pin, trial, or promotion history. `scripts/catalog_counts.py` set coverage to "215 tools registered" and refreshed `pipelines/catalog/counts.latest.json` and `pipelines/catalog/dashboard.latest.md`. Catalog checks passed. No gate was tripped. `data/tool_integration_stages.json` was not created.

## Tests

- Follow-up on the practical default and the compact list: `python3 scripts/run_tests.py tests.test_launch_first_screen tests.test_dolios_launcher_p2 tests.test_dolios_launcher_p3_hermes_gemini` — modules=3 failed=0 skips=0 seconds=19.13 jobs=16. Exit 0. The full suite was not re-run for this follow-up.
- Earlier full run, before this follow-up: `python3 scripts/run_tests.py` modules=552 failed=0 skips=62 seconds=496.38 jobs=16. Exit 0.
- `python3 scripts/catalog_check.py`: PASS.
- `python3 scripts/check_catalog_scores.py`: PASS.
- `python3 scripts/check_untrusted_text.py`: lint ok (407 files).
- `python3 scripts/check_public_paths.py`: PASS.
- New behavior file: `tests/test_launch_first_screen.py`. The old picker tests in `tests/test_dolios_launcher_p2.py` and `tests/test_dolios_launcher_p3_hermes_gemini.py` now use this screen. Enter still keeps the local default. A paid model token is still refused. Grok and Cursor stay subscriptions from the screen. Cursor is listed only when `cursor-agent` is installed.

## Open items

- `docs/design/MODEL-CHOICE-AND-COMPARE.md` still describes the old model menu. Left unchanged.
- CHANGELOG and `docs/release-notes/v0.5.0.md` still mention the old terminal picker.
- Codex is still refused past the paid-source check ("not in this Phase 3 slice"). It is not on the first screen.
- Gemini is listed only when its stage card is I3 or I4 and the binary is installed. The catalog card is not at that stage, so this screen does not list it.
- A GGUF file is never auto-started. Starting it stays a separate operator step.
