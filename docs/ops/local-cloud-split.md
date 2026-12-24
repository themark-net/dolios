# Local / cloud split (pluggable local runtime + Grok monitor)

**Status:** Active (ADR-0011, **ADR-0014**)  
**Profiles:** [deployment-profiles.md](deployment-profiles.md) · ADR-0006  
**Smokes:** `make smoke-litellm-ollama` · `make eval-structural` · `make eval-suite` (needs a local OpenAI-compat server)  
**Detect:** `./scripts/detect-local-runtime.sh` · `./dolios status`

## Intent

Local inference is a **pluggable OpenAI-compatible endpoint**, not “Ollama forever.” Grok stays the **monitor**. Workers talk to `LOCAL_OPENAI_BASE_URL`.

| Work class | Prefer | Why |
|------------|--------|-----|
| Hard planning, ambiguous design, high-stakes review | **Grok Build** (subscription) | Quality |
| Bulk edit, simple codegen, format, local eval tasks | **Local runtime** via OpenCode or LiteLLM | Cost / latency |
| Structural gates (skills, scorers, JSON) | **No LLM** | `make eval-structural` |
| Flexible multi-provider coding CLI | **OpenCode** | Local + cloud in one client |

Grok remains **primary** for bootstrap and cage lab. OpenCode is **first-class secondary** for cost-aware routing.

## Pick a local runtime (ADR-0014)

Detect order (first healthy wins). Override: `DOLIOS_LOCAL_RUNTIME`, `LOCAL_OPENAI_BASE_URL`.

| Order | Engine | Typical URL | Notes |
|-------|--------|-------------|-------|
| 1 | **llama-swap** (or live `llama-server`) | `http://127.0.0.1:8080/v1` | tok/s + hot-swap; 2026 community path off Ollama |
| 2 | **Shimmy** | `http://127.0.0.1:11435/v1` | tiny Rust drop-in (“FREE forever”); candidate, honest stub if missing |
| 3 | **Ollama** | `http://127.0.0.1:11434/v1` | first-class adapter (T-0101), not deleted |

Missing runtimes are **stub/missing**, never fake-healthy. Do not vendor engines (ADR-0003). Product surface stays `./dolios setup|status|start|stage|ship`.

```bash
./scripts/detect-local-runtime.sh   # {"engine","base_url","status"}
./dolios status
./dolios start                         # uses detected LOCAL_OPENAI_BASE_URL
```

## Topology

```text
                    ┌─────────────────────┐
   hard tasks       │  Grok Build CLI     │ ← subscription / xAI  (monitor)
                    │  (+ agent-cage)     │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
   process skills   │  SKILL.md packs     │  bootstrap/grok-cli/skills
   (portable)       │  same procedures    │  → also OpenCode adapter
                    └──────────┬──────────┘
                               │
         ┌─────────────────────┼─────────────────────┐
         ▼                     ▼                     ▼
   OpenCode CLI          LiteLLM router         Host tools
   (local/cloud)         config/litellm/*       make smoke-*
         │                     │
         └──────────► LOCAL_OPENAI_BASE_URL
                      llama-swap / llama-server :8080
                      Shimmy :11435
                      Ollama  :11434  (+ cage gateway :11435)
```

## Host quick start (local-only)

Any OpenAI-compat local server counts. Ollama remains the documented adapter path:

```bash
# 1. Local runtime on host (pick one)
#    llama-swap + llama-server   → often :8080
#    shimmy                      → often :11435
#    ollama serve                → :11434
ollama serve   # if using the Ollama adapter
ollama pull deepseek-coder:latest   # or qwen2.5:14b for eval gate

# 2. Gateway so cage can reach localhost Ollama (adapter-specific)
cd /path/to/dolios
./examples/litellm-ollama/host-ollama-gateway.sh start
curl -sS http://127.0.0.1:11434/api/tags | head

# 3. Profile
export DEPLOY_PROFILE=local-only
make env-check   # or env-init first

# 4. Prove path
make local-ollama-overlay-install
make local-ollama-up
make smoke-litellm-ollama     # in-cage completion

# 5. Structural always
make eval-structural

# 6. Model eval when gate model present
export EVAL_MODEL=qwen2.5:14b   # or smaller for smoke
make eval-suite                 # or SKIP if model missing
```

## OpenCode (secondary surface)

See [bootstrap/opencode/README.md](../../bootstrap/opencode/README.md).

Typical pattern:

- Point OpenCode at `LOCAL_OPENAI_BASE_URL` (detected OpenAI compat) for local models.
- Ollama default remains `http://127.0.0.1:11434/v1` if that adapter is selected.
- Optionally add cloud providers for hard tasks (operator keys in env - never git).
- Load the **same** skill directories via OpenCode’s skill/config paths (adapter docs).

## Grok (primary surface / monitor)

```bash
# subscription OIDC
grok login
make cage-grok          # skills + auth import + workspace
# or host: grok
```

Use Grok when the exit card’s **goal** needs high reasoning quality or cage integration debugging.

## How offload works **today** (read this)

Passing `eval-suite` with `deepseek-coder:6.7b` proves the **lab can drive that model**. It does **not** switch Grok Build’s brain to local inference.

| Mechanism | Offloads agent turns to local? |
|-----------|--------------------------------|
| Eval harness / LiteLLM smoke | Yes (test traffic only) |
| OpenCode (or any client) with `OPENAI_BASE_URL` / `LOCAL_OPENAI_BASE_URL` | **Yes - this is the worker** |
| Grok CLI session | No (subscription/cloud) - use as **monitor** |
| Dual session: OpenCode implements, Grok reviews DoD | **`make worker-stage`** + two terminals - [worker-monitor.md](worker-monitor.md) (T-0085) |

**Offload recipe (T-0085):**

```bash
make worker-stage    # smoke + worker.env + monitor-brief.md

# Terminal A - worker
set -a; . examples/opencode-ollama/.generated/worker.env; set +a
# worker.env may still say Ollama; override if detect-local-runtime picked another engine
export LOCAL_OPENAI_BASE_URL="${LOCAL_OPENAI_BASE_URL:-http://127.0.0.1:11434/v1}"
opencode

# Terminal B - monitor
grok   # open monitor-brief.md · /worker-monitor · /agent-loops plan
```

Persist worker model: `LOCAL_CODER_MODEL=deepseek-coder:6.7b` in `.env` (or from `make eval-select-models`).

## Routing heuristic (agents)

Before a multi-step loop, set exit card **budget** and **model tier**:

| Signal | Route |
|--------|--------|
| `make eval-structural` / json / skill text | No LLM |
| Single-file fix, known pattern, eval implement task | **Local worker** (`LOCAL_CODER_MODEL` / OpenCode→local OpenAI-compat) |
| Multi-module design, ADR, unclear product, review | **Grok monitor** |
| Worker failed 3× / no-progress | Escalate to Grok |
| `DEPLOY_PROFILE=local-only` | Never auto-call cloud |
| `balanced` | Local worker first; Grok monitor |
| `max-performance` | Grok first; local fallback |

## Hermes / plugins

- **`/hermes-feedback`** = first-party **pattern** skill (memory / auto-skill / curator).  
- Ollama or OpenCode **Hermes plugins** = optional host experiments; **not** required runtime; do not vendor Hermes Agent (same posture as ADR-0010 for extra primaries; ADR-0013).

## Related

- ADR-0014 (pluggable local spine) · ADR-0011 · ADR-0002 · ADR-0006 · ADR-0003 (no vendoring)  
- [human-decision-inventory.md](human-decision-inventory.md)  
- [loop-engineering.md](loop-engineering.md)  
- Issue [#76](https://github.com/themark-net/dolios/issues/76)

## Difficulty-aware coding split (build-lane)

`config/model-choice.json` carries `build_routing` and `local_review_guard`.
`dolioslib/split_route.py` applies them. The split applies only when the
operator enabled a cloud backend for `build-lane` (setup, the saved choice, or
`DOLIOS_MODEL_BUILD_LANE=cloud:<model>`). Committed defaults stay local.

| Difficulty | Cloud enabled | No cloud configured |
|---|---|---|
| easy | local first (arm C); frontier (arm A) after 2 failed local tries, or a local review reject the local fixup cannot clear | local |
| medium | frontier (arm A) directly | local |
| hard | frontier (arm A) directly | local |

The hybrid arm B (frontier plan, local coder, frontier final review) is never a
default: it spent more frontier tokens per shipped change than arm A and shipped
fewer. `DEPLOY_PROFILE=local-only` keeps every difficulty local.

```bash
python3 -m dolioslib.split_route route --difficulty easy --local-failures 2 --json
scripts/build_lane.sh --route-only --difficulty medium
scripts/build_lane.sh --wt WT --prompt FILE --difficulty easy --local-failures 1
```

`scripts/build_lane.sh --difficulty ...` checks the route first. A local route
prints the decision and exits 7 without starting the frontier cage; the caller
runs the local build instead. Without `--difficulty` the lane behaves as before.

### Single-turn local review guards

```bash
python3 -m dolioslib.split_route review-cmd --prompt-file review.txt
```

prints the argv and env for one guarded local review call:

- MCP off: the call gets a throwaway `GROK_HOME` that holds only the
  `[model.*]` tables copied from the operator's grok config, so no
  `[mcp_servers]` are loaded. `GROK_CLAUDE_MCPS_ENABLED`,
  `GROK_CURSOR_MCPS_ENABLED` and `GROK_MANAGED_MCPS_ENABLED` are set to 0,
  `GROK_CONFIG` / `GROK_CONFIG_PATH` are dropped, and the MCP meta-tools
  `search_tool,use_tool` are disallowed. The operator's grok config is only
  read, never written.
- Output cap: the local review model (`qwen36`) gets
  `max_completion_tokens = 1500` in that throwaway home, the grok CLI's
  per-response cap (the equivalent of Ollama `num_predict`).


## Follow-ups (themark-net/dolios#3)

- Source config stays read-only: `review-cmd --home DIR` exits 2 and writes
  nothing when DIR resolves (symlinks included) to the source grok home or the
  operator's default grok home.
- TOML filtering parses the source config as TOML instead of scanning lines. A
  line such as `[mcp_servers.x]` inside a multi-line string in a model table
  stays string content, and models defined inline under `[model]` are kept
  along with `[model.<id>]` tables. A source that does not parse copies
  nothing.
- `local_review_guard.disable_mcp` is read at runtime (default true). When it
  is false the source config is copied whole and the MCP-off env and
  `--disallowed-tools` are not applied.
- Temp home lifecycle: a default `review-cmd` home carries a marker, and the
  printed JSON includes a `cleanup` argv
  (`python3 -m dolioslib.split_route review-cleanup DIR`) that removes only
  such homes. `review-cmd --exec` (and `scripts/local_review.sh`) runs the
  guarded review and removes its temp home on exit. Default homes older than
  6 hours are swept on the next default `review-cmd`.
- `scripts/build_lane.sh` value flags with no argument exit 2 with usage.

### End-to-end local arm

`scripts/build_split.sh --wt WT --prompt FILE --difficulty easy` is the
canonical caller. It runs `build_lane.sh`; when that exits 7 (local route) it
runs `scripts/dolios_build_local.py --repo WT --prompt-file FILE` and returns
its status. Other exit statuses pass through unchanged.
`--local-build-arg ARG` forwards extra local build options.

### Guarded local review entry point

`scripts/local_review.sh --prompt-file FILE [--model ID]` runs one
single-turn local review through the guarded `review-cmd --exec`, so it uses
no MCP servers and the <= 1500 token cap by default, and leaves no temp home.

### opencode flag detection

`dolioslib/opencode_flags.py` reads the installed opencode help and passes
`--pure` and `--variant` only when that build lists them (opencode v2.6.6
rejects both). The installed opencode is not modified.
