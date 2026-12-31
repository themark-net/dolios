# Simple launch surface (`./dolios`)

**Goal G8 · ADR-0012**  
**Feel:** install once → start inference → product stage → **native operator window**. Attach grok/opencode/hermes/codex/claude in-window as a sidecar.

Consultant map (real vs stub vs catalog): [consultant-eval.md](consultant-eval.md).

## New machine (happy path)

```bash
git clone https://github.com/themark-net/dolios.git
cd dolios
./dolios setup                 # or: ./dolios setup local-only
./dolios status                # ready | partial | stub
./dolios                       # env-stage → native window (no engine daemon unless opted in)
./dolios board                 # same native window; chips == live status column
./dolios start grok            # named harness after inference/stage
./dolios up                    # same as bare ./dolios
# optional:
./dolios harness use opencode
./dolios                      # native window; attach grok/opencode in-window
./dolios start grok            # named harness after inference/stage
./dolios models                # inspect-only (tag list is not success)
./dolios context               # OpenContext oc capture/search/reuse prove (#205)
./dolios code-graph            # Axon prove or codebase-memory equivalent (#215)
./dolios models recommend      # ranked host-fit models not yet pulled (#207)
./dolios models try            # pull top recommendation - operate-or-FAIL (#207)
./dolios catalog               # usable catalog browse (#209)
./dolios catalog ask <name>    # ask attached TUI to implement for next launch
./dolios catalog queue <name>  # REAL GitHub issue Design→DevBot (#214; FAIL if no auth)
./dolios launch               # model-first screen; Enter opens OpenCode with the best fast, reliable local model
./dolios launch compose       # honest lane + enabled tools (#224)
./dolios launch brief         # write in-session AGENTS/prompt card (#224)
./dolios models pull deepseek-coder:6.7b
./dolios stage                 # re-run product stage
./dolios stage --lab           # optional personal cage lab (doctor → setup → up-mcp)
./dolios eval                  # product structural gate (make eval-integration-change), not scripts/eval_lane.sh
./dolios ship                  # product verify
```

Install Grok CLI once if missing: `curl -fsSL https://x.ai/cli/install.sh | bash` then `grok login` (missing/unauth grok does not abort the env; another ready adapter such as opencode is attached if present).  
Install Ollama for the **adapter** path (not the spine): https://ollama.com

Bare `./dolios`, `./dolios up`, `./dolios start` with no name, and `./dolios board` do not start FreeToken, llama-swap, llama-server, shimmy, or `ollama serve`. When the engine is down they print one line naming that engine and the start command, then open the window with the engine down. Opt in with `DOLIOS_START_ENGINE=1`, `--start-engine`, or yes at the prompt `Start it now? [y/N]`. `./dolios start <harness>` and `./dolios env` still start the engine. `./dolios launch` with no tool name shows the top practical local models on this machine and the tools that can open one. Enter opens OpenCode (when it is installed) with the best score among models that are fast and reliable here. `a` shows the rest. Off a terminal it prints that same compact screen and the command that would run, and starts nothing. `./dolios launch compose` and `./dolios launch brief` still write the session card.

Headless, for a bot with no GUI: `./dolios launch --headless`, then `./dolios launch status` and `./dolios launch stop`. See a private ops note.

When the operator opts in, or runs named `./dolios start <harness>` or `./dolios env`, and the detector selects Ollama (or `DOLIOS_LOCAL_RUNTIME=ollama`), dolios waits for real health (`GET /api/tags` or `/v1/models`), then pull/select `DOLIOS_OLLAMA_MODEL` (else `LOCAL_CODER_MODEL`). Honest skip if no name and none installed. Status is **ready** only when the API responds (binary + API down = partial; no binary = missing). `./dolios models pull <name>` still `ollama pull` when Ollama is the live engine.

`./dolios models pull <name>` routes to the live engine. FreeToken (or `ft`/`freetoken` on PATH with no live engine): record the name under `$DOLIOS_STATE_DIR`; the next opted-in `./dolios` / `./dolios up`, or `./dolios env`, uses it for `ft serve --model` (load at serve; no `ft pull`). llama-swap / llama-server: honest skip, no GGUF download. Missing both: honest skip + one-liner, no crash.

When the detector selects FreeToken (or `DOLIOS_LOCAL_RUNTIME=freetoken`), an opted-in window command, named `./dolios start <harness>`, or `./dolios env` starts `ft serve --model $model` in the background if `:1919` is not already healthy, then waits for `GET /v1/models` or `/health`. Model env: `DOLIOS_FT_MODEL`, then `LOCAL_CODER_MODEL`, then `FREETOKEN_MODEL`. Missing binary or no model env is an honest skip (one-liner `ft serve --model $DOLIOS_FT_MODEL`), not fake ready. Still down after wait = partial. Do not vendor FreeToken or invent `ft` flags.

When the detector selects llama-swap (or `DOLIOS_LOCAL_RUNTIME=llama-swap`), those same opt-in and named paths start `llama-swap` in the background if `:9292` is not already healthy, then wait for `GET /v1/models` or `/health`. Missing binary is an honest skip (one-liner), not fake ready. Still down after wait = partial.

When the detector selects llama-server (or `DOLIOS_LOCAL_RUNTIME=llama-server`), those same opt-in and named paths start it for `:8080` if a GGUF path is set (`DOLIOS_LLAMA_MODEL`, then `LOCAL_CODER_MODEL` as an existing file). No path, missing binary, or API still down: honest skip / partial. Do not download weights. Shimmy stays an echo stub. Shimmy's opt-in start command is `shimmy serve --bind 127.0.0.1:11435`.

## Map to old Make levers

| Simple | Make / script |
|--------|----------------|
| `dolios setup` | `make env-init` + `bootstrap/grok-cli/install.sh` |
| `dolios` / `dolios board` | native operator window (Tauri if built, else already-on-box webkit, else stdlib tk; `--open` browser hatch only) |
| `dolios start` / `dolios up` | unnamed: same native window, no engine daemon unless opted in. named `dolios start <id>`: inference + env-stage + exec that harness |
| `dolios stage` | `make env-stage` |
| `dolios stage --lab` | `make cage-doctor` then `cage-setup` then `cage-up-mcp` (missing Docker: honest skip) |
| `dolios ship` | `make product-ship` |
| `dolios eval` | `make eval-integration-change` (writes `pipelines/eval`; not `scripts/eval_lane.sh`) |
| Platform deep dives | `make help-platform` (cage, smokes, matrix) |

`./dolios eval` does not call Grok and does not push `main`. Catalog verdicts are `scripts/eval_lane.sh --slug <slug>` (Grok, then a fast-forward of `main`). `--dry-run --state DIR` on that lane exits before Grok and the push.

## Harness status legend

| Live status | Meaning |
|-------------|---------|
| **ready** | Binary found; start should work |
| **partial** | Installed or documented path incomplete |
| **stub** | Slot reserved; `dolios start` prints setup + issue text |
| **missing** | Not installed |
| **detected-stub** | Binary found but adapter still stub |
| **skip** | Honest skip (tape / unused engine) - never `unknown` |

Registry: [`data/harnesses.json`](../../data/harnesses.json).

## Stubs (honest)

`agent-cage` stays stubbed for start (`./dolios start agent-cage` is STUB + issue #62, exit 2). Docker on PATH is not ready. Optional personal lab: `./dolios stage --lab` maps to `make cage-doctor`, `cage-setup`, `cage-up-mcp`. Missing Docker is honest skip, not product-ready. Do not sell cage.

`exo` is an **optional lab** adapter when `exo.sh` is at `$ROOT/exo.sh`, `$HOME/exo/exo.sh`, or on PATH (`./dolios start exo` execs it; missing: STUB + issue #60 + official setup.sh one-liner, exit 2). Not the default harness. Not a Grok replacement. `./dolios harness use exo` does not change `default_harness` (stays grok). Do not vendor Exo. Personal lab-IT only.

Continue is a **config recipe** at `bootstrap/continue/` (`LOCAL_OPENAI_BASE_URL`, not Ollama-only). `./dolios start continue` stays STUB exit 2. Continue is never detected-stub. If continue or agent-cage is the active harness, bare `./dolios` / unnamed start is FAIL with no grok/opencode fallback; copy `dolios harness use grok`.

`./dolios context` proves OpenContext `oc` capture / keyword search / manifest reuse and prints Attach handoff env (`OPENCONTEXT_*`). Missing node or `oc`: honest `FAIL` + `npm install -g @aicontextlab/cli`. Attach OpenCode|Hermes|Grok|Codex|Claude inherit that env when `oc` is on PATH. OpenContext GUI stays out of dolios chrome (#205).

`./dolios models recommend` ranks local models that fit this host (VRAM/RAM/runtime) and are not already pulled. `./dolios models try` (Engine **Try recommended**) pulls one on the live FreeToken-first runtime - operate-or-FAIL. Honest FAIL if recommend/pull cannot run (no fake best list). Handoff when picking another model: engine pin, Attach re-probe, TUI reload (#207).

The native operator window **is** the main interface (`./dolios` with no args, `./dolios board`). Tauri 2 binary when `gui/operator/src-tauri/target/{release,debug}/dolios-operator` exists; else already-on-box webkit (`scripts/dolios-gui.py`) wrapping the same frontend; else stdlib tk with live chips from `./dolios status`. pywebview is DOLIOS_GUI_DEV=1 only. The window always opens. Optional `./dolios board --open` is a browser hatch, not the main path. **Loop launch wizard (#225):** primary CTA is **Launch session** after compose (runtime · lane · toolsets · harness). Attach grok/opencode/hermes/codex/claude is secondary re-attach. In-window attach still spawns a sidecar. Attach Grok (HTML+tk) and `./dolios start grok` require a FreeToken-first live endpoint, inherit `LOCAL_OPENAI_BASE_URL` / `OPENAI_BASE_URL`, and prove models list + one smoke before painting attached or exec (#202). Attach Codex (HTML+tk) and `./dolios start codex` use the same bar (#220): prove before attached paint; missing Codex is FAIL + installer (never a silent stub). Attach Claude (HTML+tk) and `./dolios start claude` / `claude-code` use the same bar (#221): prove before attached paint; missing Claude is FAIL + `curl -fsSL https://claude.ai/install.sh | bash` (never a silent stub). No engine or prove fail: FAIL + next (`./dolios up`); inspect equivalent `./dolios models`. continue/agent-cage active: FAIL + copy `dolios harness use grok` (no fallback). Consultants should eval board chips against the `./dolios status` live column (same host; `missing` not `unknown`). Grok chip is PATH-only. nimo banner only if hostname contains `nimo`. Board is not a supervisor.

**Attach mode (#208 / #213):** operator selects `bare` | `orchestration` | `code-graph` on Attach (HTML+tk). Loop and Attach paint `using: <mode>`. Orchestration Attach starts a multi-step agent loop on the FreeToken-first local endpoint (exit card + prove + monitor evidence) - not a thin skill inject. Loop paints last loop/monitor evidence. Unwired mode or missing runtime is FAIL + next - never a silent bare session claiming orchestration or code-graph. One attach / one mode. No Env nav tab. Runbook: [attach-mode.md](attach-mode.md).

`gemini` is a live adapter when `gemini` or `gemini-cli` is on PATH (`./dolios start gemini` execs it; missing: STUB + issue #59 + official install one-liner, exit 2). Login/credentials/2FA are owner-only.

`codex` is a live adapter when `codex` is on PATH. Attach Codex (HTML+tk) and `./dolios start codex` require a FreeToken-first live endpoint, inherit `LOCAL_OPENAI_BASE_URL` / `OPENAI_BASE_URL`, and prove models list + one smoke before painting attached or exec (#220). No engine or prove fail: FAIL + next (`./dolios up`); inspect equivalent `./dolios models`. Missing binary: FAIL + installer one-liner (`curl -fsSL https://chatgpt.com/codex/install.sh | sh`). Login/credentials/2FA are owner-only and never painted.

`claude-code` (`claude` alias) is a live adapter when `claude` is on PATH. Attach Claude (HTML+tk) and `./dolios start claude` / `claude-code` require a FreeToken-first live endpoint, inherit `LOCAL_OPENAI_BASE_URL` / `OPENAI_BASE_URL`, and prove models list + one smoke before painting attached or exec (#221). No engine or prove fail: FAIL + next (`./dolios up`); inspect equivalent `./dolios models`. Missing binary: FAIL + installer one-liner (`curl -fsSL https://claude.ai/install.sh | bash`). Login/credentials/2FA are owner-only and never painted. Optional skills-external path is documentation only.

`hermes` is a live adapter when `hermes` or `hermes-agent` is on PATH. Attach Hermes (HTML+tk) and `./dolios start hermes` require a FreeToken-first live endpoint, inherit `LOCAL_OPENAI_BASE_URL` / `OPENAI_BASE_URL`, and prove models list + one smoke before painting attached or exec (#196). No engine or prove fail: FAIL + next (`./dolios up`); inspect equivalent `./dolios models`. Missing binary: STUB + issue #56 + install one-liner, exit 2. `/hermes-feedback` stays process-only. `./dolios start <id>` prints `STUB harness: <id>`, the GitHub issue URL from `data/harnesses.json` when set, and **exits 2**. `./dolios status` / `harness list` show `stub` (or `detected-stub` if a binary is on PATH). A binary or Docker on PATH is **not** ready.

Patterns may already exist as skills/docs; the unified installer path does not. Progress tracked on GitHub under label `harness-adapter`.

## Tracking

| Work | Issue |
|------|------:|
| Epic G8 | [#53](https://github.com/themark-net/dolios/issues/53) |
| Ollama | [#54](https://github.com/themark-net/dolios/issues/54) |
| OpenCode | [#55](https://github.com/themark-net/dolios/issues/55) |
| Hermes | [#56](https://github.com/themark-net/dolios/issues/56) |
| Claude Code | [#57](https://github.com/themark-net/dolios/issues/57) |
| Codex | [#58](https://github.com/themark-net/dolios/issues/58) |
| Gemini | [#59](https://github.com/themark-net/dolios/issues/59) |
| Exo | [#60](https://github.com/themark-net/dolios/issues/60) |
| Continue | [#61](https://github.com/themark-net/dolios/issues/61) |
| agent-cage lab | [#62](https://github.com/themark-net/dolios/issues/62) |
| llama-swap / llama-server start | [#104](https://github.com/themark-net/dolios/issues/104) |
| board URL on start/up | [#106](https://github.com/themark-net/dolios/issues/106) |
| native operator GUI | [#108](https://github.com/themark-net/dolios/issues/108) |
| window always opens | [#114](https://github.com/themark-net/dolios/issues/114) |
| FreeToken `ft serve` health wait | [#110](https://github.com/themark-net/dolios/issues/110) |
| models pull live engine | [#112](https://github.com/themark-net/dolios/issues/112) |
