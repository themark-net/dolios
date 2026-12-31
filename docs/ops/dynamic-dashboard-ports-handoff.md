# Dynamic dashboard ports

Reference for the host-port picker. Catalog 70-75 stays on HOLD. This does not start or edit a live cage directory.

## What it does

`dolioslib/dashboard_ports.py` checks a port with a real TCP bind. That fails when an IPv4 listener, an IPv4 wildcard, or a dual-stack IPv6 wildcard (`::` with IPV6_V6ONLY off) already has the port. An IPv6-only wildcard does not block an IPv4 bind.

`reclaim_or_pick_port` keeps the preferred port when the bind succeeds. When the port is busy and every holder is owned, it stops those holders and uses the preferred port again. Otherwise it scans the next 64 ports, records foreign-held ports, and returns the first free one. If the span is exhausted it returns port 0 so the caller can bind an ephemeral port.

Owned is narrow on purpose:

- the pid file matches and the cmdline matches the caller's service markers, or
- the process uid is the current user, the cmdline matches `dolios-board.py`, `dolios-tests-`, `aim-probe-`, `tests_test_`, or a script path under a deleted `dolios/tmp/` directory, and the pid is not this process or an ancestor, or
- the container name starts with `agent-cage-` or its compose project label is `agent-cage`.

Everything else is foreign. Foreign processes are not signaled. Foreign containers are not removed. A `docker-proxy` process is attributed to the container that publishes the port and is not signaled on its own. Owned containers are removed with `docker rm -f`. Owned processes get SIGTERM, then SIGKILL if they are still alive after 2 seconds.

`discover_cage_dashboard_port` reads, in order: the live `agent-cage-proxy` publish of `9090/tcp`, `$AGENTCAGE_DIR/runtime-ports.json` (`dashboard_port`), `$AGENTCAGE_DIR/.env` (`DASHBOARD_PORT`), the process environment `DASHBOARD_PORT`, then 9090. A missing or corrupt state file falls through.

## Files

- `dolioslib/dashboard_ports.py`  -  bind check, holder classification, reclaim, atomic JSON state, `.env` upsert, discovery.
- `scripts/cage_up.py`  -  chooses `DASHBOARD_PORT` (9090), `WEB_UI_PORT` (8081), and `PROXY_PORT` (8080), writes runtime state, starts compose.
- `scripts/cage_health.py`  -  `--dashboard-port` and `--dashboard-url`. The health report is unchanged.
- `scripts/dolios-board.py`  -  binds through the picker using `$DOLIOS_STATE_DIR/board.pid` and `board-port.json`, and removes both on the way out.
- `scripts/dolios`  -  `board_url` reads `board-port.json` when `DOLIOS_BOARD_PORT` is unset.
- `harness/agent-cage/Makefile`  -  `up` and `up-mcp` call `scripts/cage_up.py`. `dashboard` prints the discovered URL.
- `harness/agent-cage/overlays/grok/docker-compose.override.yaml`  -  agent address `172.30.0.20` on network `internal`.

dns stays `172.30.0.2`, proxy `172.30.0.3`, mcp-host `172.30.0.10`. `cage_up.py` starts dns, then proxy, then the other services so the agent cannot take the dns address.

## Run

From the repo root, with the runtime project already initialized:

```bash
python3 scripts/cage_up.py --dry-run --json
python3 scripts/cage_up.py --policy default
python3 scripts/cage_up.py --no-mcp --policy default
python3 scripts/cage_health.py --dashboard-url
```

`AGENTCAGE_DIR` selects the project (default `~/.agentcage`). Compose files come from `$AGENTCAGE_DIR/docker`. `DOLIOS_DOCKER_BIN` replaces the docker CLI. `--deploy-profile` writes `DEPLOY_PROFILE`. Existing `.env` comments and unrelated keys are kept. `POLICY` and `DEPLOY_PROFILE` change only when the matching flag is passed.

The harness wrappers are `make -C harness/agent-cage up`, `up-mcp`, and `dashboard`.

Preferred ports can be set in the process environment (`DASHBOARD_PORT`, `WEB_UI_PORT`, `PROXY_PORT`). A value already stored in `.env` is not used as the preferred port, so a previous fallback does not stick.

## Failure and recovery

| Failure | What happens |
| --- | --- |
| Foreign listener on the preferred port | Listener stays up. The next free port is used and the preferred port is listed in `skipped_foreign`. |
| Stale owned board, test orphan, or `agent-cage-*` container | SIGTERM, then SIGKILL, or `docker rm -f`. The preferred port is reused when the bind succeeds. |
| Preferred port still busy after reclaim, or the fallback span is full | A later free port is used, or port 0. |
| `runtime-ports.json` missing or corrupt | Discovery falls through to `.env`, then the environment, then 9090. |
| Board stopped with SIGTERM | `board.pid` and `board-port.json` are removed. The next start writes them again. |
| Board killed without running cleanup | The next start treats a dead pid as absent. A live orphan whose cmdline matches is reclaimed. |
| `docker compose` fails after ports were written | dns was not followed by the rest of the stack. Fix the compose error and run `cage_up.py` again. |

## Verify

```bash
python3 -m unittest tests.test_dashboard_ports tests.test_catalog_i1_path tests.test_catalog_loop_tick tests.test_i3_recheck_guards
python3 scripts/check_public_paths.py
python3 scripts/check_untrusted_text.py
python3 scripts/catalog_check.py
```
