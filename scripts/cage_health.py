#!/usr/bin/env python3
"""Inspect the agent-cage docker stack and say why it is down.

PFY_DOCKER_BIN overrides the docker CLI so tests can pass a fake. This does
not trust RestartPolicy. It reads State.Status and NetworkSettings.Networks.

Reasons (joined with "; "):
  docker-cli error: ...
  agent-cage-agent not running
  agent-cage-mcp-host not running
  agent-cage-proxy not running
  agent-cage-proxy has no agent-cage_external network
  agent-cage-proxy upstream unreachable

Auto-recover is on when a state dir is passed (--state or PFY_LOOP_STATE)
and PFY_CAGE_AUTO_RECOVER is not 0. It runs `docker start` only for
agent-cage-agent and agent-cage-mcp-host, at most once per 6 hours
(stamp file cage-auto-recover.stamp in that state dir). The proxy, dns,
and every other container are never started. No state dir means inspect
only. A proxy that lost agent-cage_external is detect-only. The reason
includes `docker network connect agent-cage_external agent-cage-proxy`.
The usual cause is host port 127.0.0.1:9090 already bound, so compose
never reattached the network and egress fails with "Network is unreachable"
or HTTP 502. That compose change is outside this repo.

  python3 scripts/cage_health.py [--root REPO] [--state DIR]
  python3 scripts/cage_health.py --cage-slug SLUG [--root REPO]

Exit 0 prints "ok" when the stack is healthy. Exit 1 prints the reason.
--cage-slug does not call docker. It exits 0 when data/i3-health-checks.json
marks that slug cage, and 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = "agent-cage-agent"
MCP_HOST = "agent-cage-mcp-host"
PROXY = "agent-cage-proxy"
EXTERNAL = "agent-cage_external"
ALLOW_RECOVER = (AGENT, MCP_HOST)
RECOVER_WINDOW_S = 6 * 3600
STAMP_NAME = "cage-auto-recover.stamp"


def _docker(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    binary = os.environ.get("PFY_DOCKER_BIN") or "docker"
    return subprocess.run([binary, *args], capture_output=True, text=True, timeout=timeout)


def _status(name: str) -> tuple[str, str]:
    """Return (status, error). status is 'running' or another State.Status, or ''."""
    try:
        result = _docker(["inspect", "--format", "{{.State.Status}}", name])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "", f"docker-cli error: {exc}"
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        if "No such object" in err or "no such" in err.lower():
            return "missing", ""
        if not err:
            err = f"docker inspect {name} failed"
        return "", f"docker-cli error: {err}"
    return (result.stdout or "").strip() or "missing", ""


def _networks(name: str) -> tuple[dict, str]:
    try:
        result = _docker(["inspect", "--format", "{{json .NetworkSettings.Networks}}", name])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {}, f"docker-cli error: {exc}"
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        return {}, f"docker-cli error: {err or 'docker inspect networks failed'}"
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return {}, "docker-cli error: proxy networks are not json"
    if not isinstance(data, dict):
        return {}, "docker-cli error: proxy networks are not an object"
    return data, ""


def _start(name: str) -> str:
    try:
        result = _docker(["start", name])
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"docker-cli error: {exc}"
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        return f"docker-cli error: {err or 'docker start failed'}"
    return ""


def _upstream_unreachable() -> bool:
    """True when proxy egress fails. A missing client inside the image is not a failure."""
    command = (
        "wget -q -T 3 -O /dev/null http://example.com || "
        "curl -fsS --max-time 3 -o /dev/null http://example.com"
    )
    try:
        result = _docker(["exec", PROXY, "sh", "-c", command], timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return True
    text = f"{result.stdout}\n{result.stderr}"
    if "Network is unreachable" in text or "502" in text:
        return True
    if result.returncode == 0:
        return False
    lowered = text.lower()
    if "not found" in lowered or "no such file" in lowered:
        return False
    return True


def _state_dir(explicit: str) -> Path | None:
    raw = explicit.strip() or os.environ.get("PFY_LOOP_STATE", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _recover_due(state: Path) -> bool:
    stamp = state / STAMP_NAME
    if not stamp.is_file():
        return True
    try:
        age = time.time() - stamp.stat().st_mtime
    except OSError:
        return True
    return age >= RECOVER_WINDOW_S


def _touch_stamp(state: Path) -> None:
    state.mkdir(parents=True, exist_ok=True)
    (state / STAMP_NAME).write_text("recover\n", encoding="utf-8")


def inspect_cage(state: Path | None = None) -> tuple[int, str]:
    """Return (0, 'ok') or (1, reason). Starts only the allowlist, and only with a state dir."""
    reasons: list[str] = []
    recover = (
        state is not None
        and os.environ.get("PFY_CAGE_AUTO_RECOVER") != "0"
        and _recover_due(state)
    )
    attempted = False
    for name in ALLOW_RECOVER:
        status, err = _status(name)
        if err:
            reasons.append(err)
            continue
        if recover and status != "running":
            attempted = True
            if not _start(name):
                status, _again = _status(name)
                status = status or "missing"
        if status != "running":
            reasons.append(f"{name} not running")
    if attempted and state is not None:
        _touch_stamp(state)
    proxy, err = _status(PROXY)
    if err:
        reasons.append(err)
    elif proxy != "running":
        reasons.append(f"{PROXY} not running")
    else:
        nets, net_err = _networks(PROXY)
        if net_err:
            reasons.append(net_err)
        elif EXTERNAL not in nets:
            reasons.append(
                f"{PROXY} has no {EXTERNAL} network; "
                f"docker network connect {EXTERNAL} {PROXY}"
            )
        if _upstream_unreachable():
            reasons.append(f"{PROXY} upstream unreachable")
    # A docker-cli error plus a not-running line is fine. Dedup, keep order.
    seen: list[str] = []
    for reason in reasons:
        if reason not in seen:
            seen.append(reason)
    if not seen:
        return 0, "ok"
    return 1, "; ".join(seen)


def slug_is_cage(root: Path, slug: str) -> bool:
    path = root / "data" / "i3-health-checks.json"
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    checks = data.get("checks") if isinstance(data, dict) else None
    if not isinstance(checks, dict):
        return False
    entry = checks.get(slug)
    return isinstance(entry, dict) and entry.get("cage") is True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report agent-cage docker health.")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--state", default="", help="Loop state dir. Enables the allowlisted auto-recover stamp.")
    parser.add_argument("--cage-slug", default="", help="Exit 0 when this slug's health check needs the cage.")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser()
    if args.cage_slug:
        return 0 if slug_is_cage(root, args.cage_slug) else 1
    code, reason = inspect_cage(_state_dir(args.state))
    sys.stdout.write(reason + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
