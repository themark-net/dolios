# Module: `./dolios` (`scripts/dolios`)

**Purpose:** Product door (G8 / ADR-0012). One CLI: setup, status, bare start = native operator window (inference → env-stage → window; no harness exec), named start still execs a harness, models inspect, harness select.

## Entry

```bash
./dolios                    # inference → env-stage → native window
./dolios help
./dolios setup [local-only|balanced|max-performance]
./dolios status
./dolios start [harness]    # no name: native window; named: exec that harness (Attach mode #208)
./dolios up                 # same as bare ./dolios
./dolios board [--open]     # alias of the native window (Tauri / webkit / tk); --open browser hatch only
./dolios harness list|use <id>|show [id]
./dolios models
./dolios models pull <name>    # live engine (FreeToken records; Ollama pulls; llama skip)
./dolios models recommend      # ranked host-fit models not yet pulled (#207)
./dolios models try [name]     # pull top/named recommendation - operate-or-FAIL (#207)
./dolios catalog               # usable catalog browse subset (#209)
./dolios catalog ask [name]    # ask attached TUI to implement for next launch
./dolios catalog queue [name]  # REAL GitHub issue Design→DevBot (#214)
./dolios catalog status        # queued items + open/closed/PR
./dolios launch               # Loop wizard Launch session (#225/#224)
./dolios launch --headless    # detached session; ./dolios launch status|stop
./dolios launch compose       # honest lane + enabled-tool paint (#224)
./dolios decision smoke       # #230 CUA-S1-FORMS typed Choice (operator-free)
./dolios launch brief         # write in-session AGENTS/prompt card (#224)
./dolios context              # OpenContext oc prove (#205); FAIL if node/oc missing
./dolios code-graph           # Axon prove or codebase-memory equivalent (#215)
./dolios axon                 # alias of code-graph
./dolios lanes spend          # local Grok session USD; exit 1 at or above the weekly cap (default 75%)
./dolios toolset matrix       # toolset × harness implemented|partial|stub grid (ADR-0017)
./dolios toolset plan jev --harness opencode   # env/files/brief plan, or STUB + next (exit 3)
./dolios hedge decide --task bulk|hard|interactive   # local first; cloud within DOLIOS_CLOUD_BUDGET
./dolios stage | eval | ship
```

`./dolios eval` is the product structural gate (`make eval-integration-change`). It writes `pipelines/eval`. It does not call Grok and does not push `main`. Catalog verdicts are `scripts/eval_lane.sh`.

Root `./dolios` is a 100755 wrapper that execs `scripts/dolios`. Detector is invoked with `bash`.

**Model choice:** `./dolios model-choice` and a TTY `./dolios setup` pick local or cloud per task. Off a TTY, setup prints `./dolios model-choice set <task> <local:model|cloud:model>` and keeps the committed local default (`print_off_tty_setup_hint()`, before `make env-init`). The choice is stored outside the repo. `./dolios compare catalog-fit|decision-route --against grok-4.7|gpt-6.1-sol` prints a token estimate and waits for yes. Loop and Engine offer the same task and against lists; the first click is the price line. See [MODEL-CHOICE-AND-COMPARE.md](../design/MODEL-CHOICE-AND-COMPARE.md).

**Attach mode (#208 / #213 / #215):** HTML+tk select `bare` | `orchestration` | `code-graph`; paint `using: <mode>`. Orchestration starts a multi-step local loop (prove or FAIL+next) and Loop shows last evidence. Code-graph hands Axon or paints `path=codebase-memory (not axon)`. Named start and in-window Attach (OpenCode | Hermes | Grok | Codex | Claude) hand off skills/AGENTS/prompts/env or FAIL+next. [attach-mode.md](attach-mode.md) · [code-graph.md](code-graph.md).

**Attach Codex usable (#220):** HTML+tk **Attach codex** and `./dolios start codex` prove models list + one smoke on the FreeToken-first live base before attached paint / exec. Missing Codex is FAIL + installer, never a silent stub. [codex-adapter.md](codex-adapter.md).

**Attach Claude usable (#221):** HTML+tk **Attach claude** and `./dolios start claude` / `claude-code` prove models list + one smoke on the FreeToken-first live base before attached paint / exec. Missing Claude is FAIL + `curl -fsSL https://claude.ai/install.sh | bash`, never a silent stub. [claude-code-adapter.md](claude-code-adapter.md).

**Recommend / try (#207):** Engine + `./dolios models recommend` ranks host-fit models not yet pulled. `try` pulls one FreeToken-first (operate-or-FAIL). Handoff: engine pin · Attach re-probe · TUI reload. [recommend-models.md](recommend-models.md).

**Catalog ask / queue (#209 / #214):** Tools browse (usable subset, not scores-only). Ask attached TUI to implement for next launch (prompt/artifact). **Queue for org** creates a real GitHub issue and paints open/closed/PR. HOLD 70-75 not auto-lifted. [catalog-ask-queue.md](catalog-ask-queue.md) · [live-org-queue.md](live-org-queue.md).

**Toolset handoff + hedge (ADR-0017):** `toolset` / `hedge` verbs are a thin `exec python3 "$ROOT/dolioslib/cli.py"` dispatch; all logic and tests live in `dolioslib/`. +2 top-level verbs against T-0090's ≤3-lever target - the tension is OQ-0012's to resolve. [dolioslib.md](dolioslib.md).

**Lane spend:** `./dolios lanes spend` sums local Grok session dollars (`usage.json` `costUsdTicks` / 1e10, and `updates.jsonl` while a session is still open) and projects the weekly Build percent from a baseline reading. One point defaults to 4.40 USD. Exit 1 at or above 75%. It does not read `auth.json` and it does not use the network. [lane-spend.md](lane-spend.md).

**Decision layer (#230):** Loop toggle `off | CUA-S1-FORMS | TypeSafe | mini-jev`. Typed Choice/Score; CUA-S1-FORMS is primary local (operator-free smoke). TypeSafe key optional. Honesty `decision ≠ gab auto ≠ local`. [jev-230.md](jev-230.md).

**Launch wizard (#225) / session compose (#224) / Loop modules (T-0125):** Loop paints **LOCAL COMPUTE | CLOUD ORCHESTRATION** plus gathered catalog **MODULES**. Hedge chooses the lane; Launch session applies enabled modules into an enterable TUI (proof). Attach X is on the Attach tab. Window stay-open. HTML+tk. No Env nav tab. [launch-wizard.md](launch-wizard.md) · [session-compose.md](session-compose.md) · [dolioslib.md](dolioslib.md).

## Not yet

- Health-wait + default-model complete for Ollama (`./dolios start` still fire-and-forget serve)
- Remaining harness adapters (gemini, exo, continue, agent-cage)
- Treating `./dolios models` as success
