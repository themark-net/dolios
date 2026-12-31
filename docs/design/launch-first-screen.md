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

Model: qwen3.6:35b  (score 79)  - best-scoring local model installed here

Local models on this machine
   1  qwen3.6:35b            score 79   <- selected
   2  qwen3-coder:30b        score 79
   3  qwen3-coder-next       score 83   (51 GB)
   4  Muse Glimmer 1.5 30B   24/24 harder tasks vs 19/24   (downloaded, not running)
   ...

Open it with
   o  OpenCode      recommended
   h  Hermes Agent
   g  Grok Build

Enter = open OpenCode with qwen3.6:35b.  Type a number to change the model, a letter to change the tool, q to quit.
```

Plain language only. No stage codes, lane names, "harness", "source", or cost rows on this screen.

## Rules

- Zero-argument `dolios launch` works. Off a terminal it prints this screen plus the exact command that would run, and starts nothing.
- Default model: the best-scoring local model actually present (Ollama tags, or a GGUF in the local llama.cpp cache that is being served). Scores come from Dolios's own records: local-bench decision accuracy (`pipelines/dogfood/local-bench*/receipt*.json`) and model stage cards (`data/stages/*.json`). Ties go to the established local default `qwen3.6:35b`. A downloaded model whose server is not running is listed but never auto-started (starting it is a GPU load).
- Override: `--model <tag>`, or a number on the screen.
- Default tool: OpenCode when installed, else the next installed compatible tool. Claude Code is never suggested on this screen; `dolios launch claude-code ...` still works when typed explicitly.
- Sub-launch wires the chosen model into the tool for that process only and never writes the tool's config: OpenCode through `OPENCODE_CONFIG_CONTENT` + model `ollama/<tag>`; Hermes through `ollama launch hermes --model <tag>` or the custom local endpoint; Grok Build keeps its own subscription model.
- Other tools: catalog agent tools at I3 or higher that are installed and can take a local model.
