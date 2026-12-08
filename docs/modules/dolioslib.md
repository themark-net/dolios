# Module: `dolioslib/` - toolset × harness handoff + hedge

**Architecture layer:** Handoff harness (product leg 3 of the triad). ADR-0017 is cited for this package and the file is not in `docs/adr/` yet ([dolios-launcher.md](../design/dolios-launcher.md)).  
**Code:** `dolioslib/` (`registry.py`, `toolsets.py`, `hedge.py`, `loop_paint.py`, `attach.py`, `cli.py`, `_legacy.py`) · data `data/toolsets.json` · `data/harnesses.json[].attach` · tests `tests/`  
**Related:** [DESIGN G9](../DESIGN.md) · [ARCHITECTURE](../ARCHITECTURE.md) · [integration-stages.md](../ops/integration-stages.md) · [local-cloud-split.md](../ops/local-cloud-split.md) · [jev-230.md](jev-230.md) · T-0120..T-0125

## Operator

### What it does

Declares each **toolset** once (`data/toolsets.json`) and applies it to any **harness** row of `data/harnesses.json` (`role == "harness"`). The matrix cell is an *implementation* status - `implemented` / `partial` / `stub` - never a live health status. `plan` turns a cell into a concrete apply plan (env exports, files, config fragments, a brief) or an honest `STUB` with a next step. `hedge` picks the lane for a task: local compute first, cloud credits only within `DOLIOS_CLOUD_BUDGET`, `FAIL` with a next step when neither can run. Loop paints that split plus the gathered modules (`dolioslib/loop_paint.py`); **Launch session** is the proof they run in a grok/opencode session.

### How to run

```bash
./dolios toolset matrix                               # grid; exit 0
./dolios toolset list                                 # one line per toolset + catalog link
./dolios toolset plan jev --harness opencode          # exit 0 READY · 3 STUB · 1 FAIL
./dolios toolset plan jev --harness codex --env       # only `export K=V` lines: eval "$(...)"
./dolios toolset apply jev --harness grok             # dry-run (prints plan)
./dolios toolset apply jev --harness grok --yes       # writes GROK_HOME/skills/dolios-jev-decision/SKILL.md + brief
./dolios toolset validate                             # shape check (also run by scripts/catalog_check.py)
./dolios catalog validate                            # catalog item v2 + no secret-looking args/env values
./dolios hedge decide --task bulk|hard|interactive    # lane=local|cloud or FAIL; --json; --record debits ledger
./dolios hedge ledger [--reset]  ·  ./dolios hedge record 3 --task hard --note "typesafe call"
python3 -m dolioslib toolset matrix --json            # same entry without the bash dispatcher
python3 -m unittest discover -s tests              # offline; no runtime, no network
```

### Exit codes

| Code | Meaning |
|------|---------|
| 0 | READY (plan / apply / decide succeeded, listing, dry-run of a READY plan) |
| 1 | FAIL (unknown id, lane not offered, key missing on cloud lane, hedge cannot place the task, apply refused a path) |
| 2 | usage |
| 3 | STUB - cell not wired; the output says what exists today and the next step |

### Where files go

`apply --yes` writes **only** under `$DOLIOS_STATE_DIR` (default `~/.dolios`) or the harness's own home (`GROK_HOME`→`~/.grok`, `CODEX_HOME`→`~/.codex`, `CLAUDE_CONFIG_DIR`→`~/.claude`). Anything else is refused and reported under `failed`. Writes are idempotent: `append-marker` blocks are delimited by `<!-- dolios-toolset:<id> begin/end -->` and replaced in place; `json-merge` unions list values and updates object keys.

### Hedge units

`DOLIOS_CLOUD_BUDGET` is an integer number of **credits** for the ledger period (operator-defined unit - dollars, calls, tokens/1k; pick one and be consistent). One cloud decision costs `DOLIOS_CLOUD_TASK_COST` credits (default 1). Ledger: `$DOLIOS_STATE_DIR/hedge-ledger.json` (`entries[]`, `spent`). Live spend from real providers is **not** tracked yet - T-0122. `DEPLOY_PROFILE=local-only` forbids the cloud lane regardless of budget.

| Task | local ready | budget left | lane |
|------|-------------|-------------|------|
| bulk / interactive | yes | any | local |
| bulk / interactive | no | yes | cloud |
| hard | any | yes | cloud (local named as hedge) |
| hard | yes | no | local |
| any | no | no | FAIL → `./dolios up` or set `DOLIOS_CLOUD_BUDGET` |

### Failure modes

| Symptom | Likely cause | Recovery |
|---------|--------------|----------|
| `STUB toolset X → Y` | cell is `stub` (no config surface wired) | read `how`; implement the adapter; flip the cell honestly |
| `FAIL TypeSafe key missing (cloud lane)` | `jev --lane cloud` without `TYPESAFE_API_KEY` | set key or `--lane local` |
| `FAIL GAB_API_KEY missing (cloud lane)` | `gab` plan without key | set `GAB_API_KEY` (Plus required) |
| `FAIL oc missing` / `code-graph unwired` / `no pending catalog ask` | live dep or artifact absent | next step printed (`npm install -g @aicontextlab/cli`, `pip install axoniq`, `./dolios catalog ask <name>`) |
| `refused: outside …` | plan path not under state dir / harness home | set `GROK_HOME` / `CODEX_HOME` / `CLAUDE_CONFIG_DIR` or `DOLIOS_STATE_DIR` |
| `FAIL hedge -- … cloud unavailable` | no local runtime and budget exhausted / `local-only` | `./dolios up` or `DOLIOS_CLOUD_BUDGET=<n>` |

## Configuration / variables

| Var | Read by | Meaning |
|-----|---------|---------|
| `DOLIOS_ROOT` | `registry.root()` | repo root override (default: two levels above `dolioslib/`) |
| `DOLIOS_STATE_DIR` | `registry.state_dir()` | state + ledger + briefs (default `~/.dolios`) |
| `DOLIOS_CLOUD_BUDGET` / `DOLIOS_CLOUD_TASK_COST` | `hedge` | credits for the period / credits per cloud decision |
| `DEPLOY_PROFILE` | `hedge` | `local-only` forbids cloud |
| `GROK_HOME`, `CODEX_HOME`, `CLAUDE_CONFIG_DIR` | `toolsets.harness_home()` | writable harness homes for `apply --yes` |
| `DOLIOS_JEV_CONF_GATE`, `TYPESAFE_API_KEY`, … | via `scripts/dolios_jev_230.py` | Jev toolset knobs (see [jev-230.md](jev-230.md)) |

## Agent section

### Structural map

```
data/toolsets.json ─┐                         data/harnesses.json (role=harness + optional .attach)
                    ▼                                     ▼
            dolioslib/registry.py  load / ids / validate() ──┘
                    │
            dolioslib/toolsets.py  matrix() · plan(tid,hid,lane) · apply(plan, yes)
                    │                 └─ _plan_* → dolioslib/_legacy.py → scripts/dolios_*_NNN.py (import, no copy)
            dolioslib/attach.py    one Attach body; shims scripts/dolios_attach_usable_{196,202,220,221}.py
            dolioslib/hedge.py     decide(task, local, budget) · record() · ledger · detect_local() → scripts/detect-local-runtime.sh
            dolioslib/loop_paint.py Loop UI fragment: modules + local/cloud hedge (not a harness picker)
                    │
            dolioslib/cli.py       argparse: toolset list|matrix|plan|apply|validate · hedge decide|ledger|record
                    ▲
            scripts/dolios         `toolset` / `hedge` verbs: exec python3 "$ROOT/dolioslib/cli.py" …
            scripts/catalog_check.py  → registry.validate() + tools.json `implementation` cross-check
            tests/              unittest, offline, tmp state dir
```

### Invariants

- The matrix status is derived from `data/toolsets.json` only; `plan()` never upgrades a `stub` and never fabricates a READY plan for a stub cell. Implemented/partial cells return READY (env/files/brief) or honest FAIL (missing live dep), never STUB.
- `plan()` is pure (no writes). `apply()` writes only with `yes=True` and only under allowed roots; every write mode is idempotent (`write`, `append-marker`, `json-merge`, `symlink`, `legacy`).
- Toolset semantics live in `scripts/dolios_*_NNN.py`; `dolioslib` imports them by path via `_legacy` - do not copy constants or decision logic into `dolioslib`. Who still goes through the bridge: see `_legacy.py` docstring.
- Attach differences per harness live in `data/harnesses.json[].attach` (session id, label, install hint, bin fallbacks, config dir). Binary names come from `detect`. The four `dolios_attach_usable_*.py` files are ≤45-line shims so the board keeps loading `open_enterable_<x>_session`. OpenCode enterable is `attach.open_opencode_session` (T-0124); `scripts/dolios_enterable_162_b.py` is the shim. That path still writes OpenCode config, skills, and tools env. The four harnesses stay on `open_session`.
- `hedge.decide()` is deterministic given `(task, local, budget, ledger, profile)`; tests pass `local=` and `budget=` explicitly so no detector or network runs.
- `catalog_tool` is a `TOOLS.md`/`tools.json` **name** or `null`; the reverse link is `tools.json[].implementation = {"toolset", "stage"}` with stages from [integration-stages.md](../ops/integration-stages.md). Do not invent catalog rows or scores to make the link exist.
- Package is `dolioslib/` because the repo root already has the executable file `dolios`. ADR-0017 is cited for that split and is not written yet.

### Attach profiles (captured process, T-0121)

| harness | session_id | label | script | detect / fallback | next_install | config_dir |
|---------|------------|-------|--------|-------------------|--------------|------------|
| grok | grok | Grok | `dolios_attach_usable_202` | `grok` | - | `GROK_HOME` → `~/.grok` |
| hermes | hermes | Hermes | `dolios_attach_usable_196` | `hermes`, `hermes-agent` | - | none |
| claude-code | **claude** | Claude | `dolios_attach_usable_221` | `claude` | `curl -fsSL https://claude.ai/install.sh | bash` | `CLAUDE_CONFIG_DIR` → `~/.claude` |
| codex | codex | Codex | `dolios_attach_usable_220` | `codex` then `~/.local/bin/codex` | `curl -fsSL https://chatgpt.com/codex/install.sh \| sh` | `CODEX_HOME` → `~/.codex` |
| opencode | opencode | OpenCode | `dolios_enterable_162` | `opencode`, `opencode-cli` | none | none (`config_dir` null; the open path sets `OPENCODE_CONFIG`) |

Shared body (FreeToken-first probe, child env via #205/#208, models+smoke prove, FAIL+next) is `dolioslib/attach.py` once. Regression contract: `tests/test_attach.py` (`EXPECTED` captured at de0da83).

### Extension points (T-0124)

Add a `_plan_<toolset>()` in `toolsets.py`, register it in `_PLANNERS`, import the legacy module through `_legacy.load("<script stem>")`, and flip the relevant cells in `data/toolsets.json` only to the status the code earns. Add a test in `tests/test_toolsets.py` asserting non-empty `env`/`files`/`brief` (or honest FAIL) for every non-stub cell. OpenCode attach is `attach.open_opencode_session`, which writes OpenCode config, skills, and tools env. `scripts/dolios_enterable_162_b.py` remains the shim (T-0124). The four harnesses stay on `open_session`.
