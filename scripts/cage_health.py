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

PFY_CAGE_AUTO_RECOVER=1 (default off) runs `docker start` for a stopped
agent or mcp-host, then inspects again. A proxy that lost agent-cage_external
is detect-only: the usual cause is host port 127.0.0.1:9090 already bound,
so compose never reattached the network and egress fails with
"Network is unreachable" or HTTP 502. That compose change is outside this repo.

  python3 scripts/cage_health.py [--root REPO]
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = "agent-cage-agent"
MCP_HOST = "agent-cage-mcp-host"
PROXY = "agent-cage-proxy"
EXTERNAL = "agent-cage_external"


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


def _recover_stopped(name: str, status: str) -> str:
    if os.environ.get("PFY_CAGE_AUTO_RECOVER") != "1":
        return status
    if status == "running":
        return status
    err = _start(name)
    if err:
        return status
    again, _cli = _status(name)
    return again or status


def inspect_cage() -> tuple[int, str]:
    """Return (0, 'ok') or (1, reason)."""
    reasons: list[str] = []
    for name, label in ((AGENT, AGENT), (MCP_HOST, MCP_HOST)):
        status, err = _status(name)
        if err:
            reasons.append(err)
            continue
        status = _recover_stopped(name, status)
        if status != "running":
            reasons.append(f"{label} not running")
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
            reasons.append(f"{PROXY} has no {EXTERNAL} network")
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
    parser.add_argument("--cage-slug", default="", help="Exit 0 when this slug's health check needs the cage.")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser()
    if args.cage_slug:
        return 0 if slug_is_cage(root, args.cage_slug) else 1
    code, reason = inspect_cage()
    sys.stdout.write(reason + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
