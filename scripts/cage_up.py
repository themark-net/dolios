#!/usr/bin/env python3
"""Start the agent-cage compose stack on free host ports.

``AGENTCAGE_DIR`` (default ``~/.agentcage``) is the runtime project.
Compose files are read from ``$AGENTCAGE_DIR/docker`` in this order when
they exist:

  docker-compose.yaml
  docker-compose.mcp.yaml   (omitted with --no-mcp)
  docker-compose.override.yaml
  docker-compose.local-ollama.yaml

``DASHBOARD_PORT`` (default 9090), ``WEB_UI_PORT`` (default 8081), and
``PROXY_PORT`` (default 8080) are preferred ports. A foreign listener is
left running and the next free port is used. A stale owned agent-cage
container is removed. The chosen ports are written to
``runtime-ports.json`` and merged into ``.env`` without dropping unrelated
keys. ``dns`` is started first, then ``proxy``, then the remaining
services, so dns keeps 172.30.0.2.

``DOLIOS_DOCKER_BIN`` overrides the docker CLI. ``--dry-run`` prints the
plan and does not write state or start containers.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.dashboard_ports import reclaim_or_pick_port, upsert_env_file, write_port_state  # noqa: E402

HOST = "127.0.0.1"
PREFERRED = (
    ("dashboard", "DASHBOARD_PORT", 9090),
    ("web_ui", "WEB_UI_PORT", 8081),
    ("proxy", "PROXY_PORT", 8080),
)
COMPOSE_NAMES = (
    "docker-compose.yaml",
    "docker-compose.mcp.yaml",
    "docker-compose.override.yaml",
    "docker-compose.local-ollama.yaml",
)
PROJECT = "agent-cage"


class _Hold:
    def __init__(self, host: str) -> None:
        self.host = host
        self.socks: list[socket.socket] = []

    def take(self, port: int) -> int | None:
        family = socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.bind((self.host, port))
        except OSError:
            sock.close()
            return None
        self.socks.append(sock)
        return int(sock.getsockname()[1])

    def close(self) -> None:
        for sock in self.socks:
            try:
                sock.close()
            except OSError:
                pass
        self.socks.clear()


def _preferred(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if raw.isdigit():
        number = int(raw)
        if 1 <= number <= 65535:
            return number
    return default


def _compose_files(compose_dir: Path, no_mcp: bool) -> list[Path]:
    chosen: list[Path] = []
    for name in COMPOSE_NAMES:
        if no_mcp and name == "docker-compose.mcp.yaml":
            continue
        path = compose_dir / name
        if path.is_file():
            chosen.append(path)
    return chosen


def _base_command(docker: str, files: list[Path], env_file: Path) -> list[str]:
    command = [docker, "compose", "-p", PROJECT]
    for path in files:
        command.extend(["-f", str(path)])
    command.extend(["--env-file", str(env_file)])
    return command


def _service_list(command: list[str], env: dict[str, str]) -> list[str] | None:
    try:
        result = subprocess.run(
            [*command, "config", "--services"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]


def _start_plan(services: list[str] | None, recreate: bool) -> list[list[str]]:
    """Argument tails after the compose base: dns, then proxy, then the rest."""
    flag = ["--force-recreate"] if recreate else []
    if services is None:
        return [["up", "-d", *flag, "dns"], ["up", "-d", *flag, "proxy"], ["up", "-d", *flag]]
    tails: list[list[str]] = []
    if "dns" in services:
        tails.append(["up", "-d", *flag, "dns"])
    if "proxy" in services:
        tails.append(["up", "-d", *flag, "proxy"])
    rest = [name for name in services if name not in ("dns", "proxy")]
    if rest:
        tails.append(["up", "-d", *flag, *rest])
    elif not tails:
        tails.append(["up", "-d", *flag])
    return tails


def _choose_ports(docker: str) -> tuple[dict[str, int], dict[str, list[int]]]:
    hold = _Hold(HOST)
    ports: dict[str, int] = {}
    skipped: dict[str, list[int]] = {}
    try:
        for key, env_name, default in PREFERRED:
            preferred = _preferred(env_name, default)
            pick = reclaim_or_pick_port(
                HOST,
                preferred,
                docker_bin=docker,
                clean_orphans=True,
            )
            actual = hold.take(pick.port)
            if actual is None:
                nxt = pick.port + 1 if pick.port else preferred + 1
                if nxt > 65535:
                    nxt = 0
                pick = reclaim_or_pick_port(HOST, nxt, docker_bin=docker, clean_orphans=True)
                actual = hold.take(pick.port)
            if actual is None:
                actual = hold.take(0)
            if actual is None:
                raise RuntimeError(f"no free port for {key}")
            ports[key] = actual
            skipped[key] = list(pick.skipped_foreign)
    finally:
        hold.close()
    return ports, skipped


def _child_env(ports: dict[str, int], policy: str, deploy_profile: str) -> dict[str, str]:
    env = os.environ.copy()
    env["DASHBOARD_PORT"] = str(ports["dashboard"])
    env["WEB_UI_PORT"] = str(ports["web_ui"])
    env["PROXY_PORT"] = str(ports["proxy"])
    if policy:
        env["POLICY"] = policy
    if deploy_profile:
        env["DEPLOY_PROFILE"] = deploy_profile
    return env


def _run(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, env=env, timeout=600, check=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start agent-cage on free host ports.")
    parser.add_argument("--agentcage-dir", default="", help="Runtime project. Default: $AGENTCAGE_DIR or ~/.agentcage.")
    parser.add_argument("--policy", default="", help="Write POLICY and pass it to compose.")
    parser.add_argument("--deploy-profile", default="", help="Write DEPLOY_PROFILE and pass it to compose.")
    parser.add_argument("--no-mcp", action="store_true", help="Do not load docker-compose.mcp.yaml.")
    parser.add_argument("--recreate", action="store_true", help="Pass --force-recreate to compose up.")
    parser.add_argument("--dry-run", action="store_true", help="Choose ports and print the plan. Do not write or start.")
    parser.add_argument("--json", action="store_true", help="Print the plan as JSON.")
    args = parser.parse_args(argv)

    raw_dir = args.agentcage_dir.strip() or os.environ.get("AGENTCAGE_DIR", "").strip()
    agentcage = Path(raw_dir).expanduser() if raw_dir else Path.home() / ".agentcage"
    compose_dir = agentcage / "docker"
    docker = os.environ.get("DOLIOS_DOCKER_BIN") or "docker"
    files = _compose_files(compose_dir, args.no_mcp)
    if not files or not (compose_dir / "docker-compose.yaml").is_file():
        print(f"error: no docker-compose.yaml in {compose_dir}", file=sys.stderr)
        return 2

    try:
        ports, skipped = _choose_ports(docker)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    env_file = agentcage / ".env"
    state_path = agentcage / "runtime-ports.json"
    payload = {
        "dashboard_port": ports["dashboard"],
        "web_ui_port": ports["web_ui"],
        "proxy_port": ports["proxy"],
        "skipped_foreign": skipped,
    }
    updates = {
        "DASHBOARD_PORT": str(ports["dashboard"]),
        "WEB_UI_PORT": str(ports["web_ui"]),
        "PROXY_PORT": str(ports["proxy"]),
    }
    if args.policy:
        updates["POLICY"] = args.policy
    if args.deploy_profile:
        updates["DEPLOY_PROFILE"] = args.deploy_profile

    base = _base_command(docker, files, env_file)
    child = _child_env(ports, args.policy, args.deploy_profile)
    if not args.dry_run:
        write_port_state(state_path, payload)
        upsert_env_file(env_file, updates)
    services = _service_list(base, child)
    tails = _start_plan(services, args.recreate)
    commands = [base + tail for tail in tails]

    if not args.dry_run:
        for command in commands:
            result = _run(command, child)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()
                print(detail or "compose up failed", file=sys.stderr)
                return result.returncode or 1

    report = {
        "dry_run": bool(args.dry_run),
        "dashboard_port": ports["dashboard"],
        "web_ui_port": ports["web_ui"],
        "proxy_port": ports["proxy"],
        "skipped_foreign": skipped,
        "compose_files": [path.name for path in files],
        "commands": commands,
    }
    if args.json:
        sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    else:
        for key in ("dashboard_port", "web_ui_port", "proxy_port"):
            print(f"{key}={report[key]}")
        if args.dry_run:
            print("dry_run=1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
