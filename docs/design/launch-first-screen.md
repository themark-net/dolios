# Design: `dolios launch` first screen (local model first, then pick a tool)

Status: **Implemented** · 2026-12-31 · requested by the operator on 2026-12-31:
"Launching needs work in the UI. Add opencode … Launch should default to a valuable local model, not force a confusing choice, and should show our scores for the local models present … basically gibberish to someone coming in clean. Copy grok build if you must, but opencode and ollama does pretty well … ollama seamlessly integrates with hermes and opencode and allows sublaunch of the compatible pluggable tools."

Related: [dolios-launcher.md](dolios-launcher.md), [../adr/0012-simple-harness-agnostic-launch.md](../adr/0012-simple-harness-agnostic-launch.md).

UI: Design-in-loop. Never ask what we know. Levers stay contextual to the current view. UI is the app.

## Before (clean user, `./dolios launch` on a terminal)

```
Harness:
1) claude-code  (local models only)
2) grok  (subscription)  subscription
3) cursor  (subscription)  subscription
4) hermes  (local models only)
5) gemini  (local models only)
choose harness:
```

After picking hermes:

```
Model / source:
1) ollama:qwen3.6:35b  [local default]  estimate $0.0000
2) llamacpp:default  [local]  estimate $0.0000
  [not selectable] 3) grok  [subscription]  subscription
  [not selectable] 4) cursor  [subscription]  subscription
  [not selectable] 5) grok-4.7  [cloud]  estimate $0.0070
  ... six cloud rows ...
choose model (Enter keeps the local default; estimates and subscription labels are shown above):
```

Off a terminal: `non-TTY falls back to flags` / `next: pass --harness and --model ...`, exit 2.

Problems: asks for the tool before the model; lists only one local model, hardcoded; no scores; shows rows that cannot be picked; cost estimates of $0.0000; OpenCode missing; Claude Code listed first; internal words.

## Reference: `ollama launch` (Ollama 0.40.24)

```
Ollama 0.40.24
▸ Chat with a model (qwen2.5-coder:32b-instruct)
    Start an interactive chat with a model
  Launch Claude Code
  Launch OpenCode
    Anomaly's open-source coding agent
  Launch Hermes Agent
  Launch OpenClaw
  More...
↑/↓ navigate • enter launch • → configure • esc quit
```

Cues to copy: a model is already chosen and named in the first row; each tool is one row with a plain one-line description; Enter launches; `ollama launch <tool> --model <tag>` wires the model into the tool.

## After (target)

```
Dolios

Model: qwen3.6:35b  (score 79)  - best score among fast, reliable models here

Local models on this machine
   1  qwen3.6:35b            score 79   (23 GB)   <- selected
   2  qwen3.6:35b-32k        score 79   (23 GB)
   3  qwen3-coder:30b        score 79   (19 GB)
   4  qwen3-coder:30b-32k    score 79   (19 GB)
   5  qwen2.5-coder:1.5b     score 54   (986 MB)
   a = show all 24 models

Open it with
   o  OpenCode      recommended
   h  Hermes Agent
   g  Grok Build    uses its own subscription model

Enter = open OpenCode with qwen3.6:35b.  Type a number to change the model, a letter to change the tool, q to quit.
```

`a` or `all` prints every installed model. The compact list shows distinct models: context-size variants such as qwen3.6:35b-32k share a slot with their base model and remain available in the full list. The count is how many are installed, not a fixed number. With five or fewer models that line is left off. A model the user picks stays on the compact list even when it was not in the top five. `a` is not a tool letter. Cursor gets the same "uses its own subscription model" line when `cursor-agent` is installed. A missing tool is left off the screen.

Plain language only. No stage codes, lane names, "harness", "source", or cost rows on this screen.

## Rules

- Zero-argument `dolios launch` works. Off a terminal it prints this screen plus the exact command that would run, and starts nothing.
- Default model: the best score among local models that are fast and reliable here. Scores come from Dolios's own records: local-bench decision accuracy (`pipelines/dogfood/local-bench*/receipt*.json`) and model stage cards (`data/stages/*.json`). A model is left out of that automatic pick when it failed its latest real bench on the runtime that would serve it (cold-load timeout or the same kind of failure), when the installed weights are larger than about 40 GB, or when the median decode speed for that runtime is below about 40 tok/s. The median is one figure per bench run, so one slow run under load does not drop a model that is usually fast. A `-32k` tag uses the base model's record. Missing speed data does not exclude a model. Ties go to the established local default `qwen3.6:35b`. A downloaded model whose server is not running is listed but never auto-started and never the default (starting it is a GPU load). Models that fail the practical check stay on the list and can still be chosen. If every runnable model fails it, Dolios still picks the best score it can run and says so. The same pick is used for `dolios launch <tool>` with no `--model`.
- Override: `--model <tag>`, or a number on the screen.
- Default tool: OpenCode when installed, else the next installed compatible tool. Claude Code is never suggested on this screen; `dolios launch claude-code ...` still works when typed explicitly.
- Sub-launch wires the chosen model into the tool for that process only and never writes the tool's config: OpenCode through `OPENCODE_CONFIG_CONTENT` + model `ollama/<tag>`; Hermes through `ollama launch hermes --model <tag>` or the custom local endpoint. Grok Build and Cursor keep their own subscription model. The screen says so on those rows, so Enter is not read as passing the local model to them.
- Other tools: catalog agent tools at I3 or higher that are installed and can take a local model.
