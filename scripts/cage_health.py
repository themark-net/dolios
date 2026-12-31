#!/usr/bin/env python3
"""Inspect the agent-cage docker stack and say why it is down.

DOLIOS_DOCKER_BIN overrides the docker CLI so tests can pass a fake. This does
not trust RestartPolicy. It reads State.Status and NetworkSettings.Networks.

Reasons (joined with "; "):
  docker-cli error: ...
  agent-cage-agent not running
  agent-cage-mcp-host not running
  agent-cage-proxy not running
  agent-cage-proxy has no agent-cage_external network
  agent-cage-proxy upstream unreachable

Auto-recover is on when a state dir is passed (--state or DOLIOS_LOOP_STATE)
and DOLIOS_CAGE_AUTO_RECOVER is not 0, false, no, or off (case and surrounding
space ignored). It runs `docker start` only for agent-cage-agent and
agent-cage-mcp-host, at most once per 6 hours (stamp file
cage-auto-recover.stamp in that state dir). The stamp is written and
checked before any start. A missing stamp is due. A directory, an
unreadable stamp, a future-dated stamp, or a stamp that cannot be written
is not due: nothing is started, and the reason says
`auto-recover stamp invalid`. The proxy, dns, and every other container
are never started. No state dir means inspect only. A proxy that lost
agent-cage_external is detect-only. The reason includes
`docker network connect agent-cage_external agent-cage-proxy`.
The egress check is a read-only `docker exec` of wget/curl to example.com
as the default user (no `-u root`). A success is cached for one hour in
`$STATE/cage-proxy-egress.stamp`. A directory, a future stamp, or any
text other than `ok` is not a cache, and a failure is never cached.
The usual cause is the host dashboard port already bound, so compose
never reattached the network and egress fails with "Network is unreachable"
or HTTP 502. scripts/cage_up.py selects that port dynamically and leaves a
foreign listener running. Reattaching a proxy that already lost the network
is still reported here and is not started by auto-recover.

  python3 scripts/cage_health.py [--root REPO] [--state DIR]
  python3 scripts/cage_health.py --cage-slug SLUG [--root REPO]
  python3 scripts/cage_health.py --dashboard-port
  python3 scripts/cage_health.py --dashboard-url

--dashboard-port prints the discovered host port and exits 0.
--dashboard-url prints http://127.0.0.1:<port> and exits 0. Discovery does
not change the health report. When both flags are set, the URL is printed.

Exit 0 prints "ok" when the stack is healthy. Exit 1 prints the reason.
--cage-slug does not call docker. It exits 0 when the registry marks that
slug cage or its probe touches docker, and 1 otherwise.
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import re
import stat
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
STAMP_SKEW_S = 120
STAMP_NAME = "cage-auto-recover.stamp"
EGRESS_WINDOW_S = 3600
EGRESS_STAMP = "cage-proxy-egress.stamp"
_OFF_VALUES = {"0", "false", "no", "off"}


def env_off(name: str) -> bool:
    """True when the env value is 0, false, no, or off. Unset and empty stay on."""
    raw = os.environ.get(name)
    if raw is None:
        return False
    return raw.strip().lower() in _OFF_VALUES


def _docker(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    binary = os.environ.get("DOLIOS_DOCKER_BIN") or "docker"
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
    raw = explicit.strip() or os.environ.get("DOLIOS_LOOP_STATE", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _recover_block(state: Path, now: float | None = None) -> str | None:
    """None when a start is due. '' when the stamp is inside the window.

    Any other string is an invalid stamp: not due, and the text belongs in
    the cage reason. A missing stamp is due. A directory, a stat error, or
    a future mtime is not due.
    """
    stamp = state / STAMP_NAME
    current = time.time() if now is None else now
    try:
        info = os.lstat(stamp)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"auto-recover stamp invalid: {exc}"
    if not stat.S_ISREG(info.st_mode):
        return "auto-recover stamp invalid: not a regular file"
    if info.st_mtime > current + STAMP_SKEW_S:
        return "auto-recover stamp invalid: future-dated"
    if current - info.st_mtime < RECOVER_WINDOW_S:
        return ""
    return None


def _touch_stamp(state: Path) -> str:
    """Write a regular-file stamp. Return '' on success, else a reason. Never raises."""
    stamp = state / STAMP_NAME
    try:
        state.mkdir(parents=True, exist_ok=True)
        try:
            info = os.lstat(stamp)
        except FileNotFoundError:
            info = None
        if info is not None and not stat.S_ISREG(info.st_mode):
            return "auto-recover stamp invalid: not a regular file"
        stamp.write_text("recover\n", encoding="utf-8")
        written = os.lstat(stamp)
        if not stat.S_ISREG(written.st_mode):
            return "auto-recover stamp invalid: not a regular file"
    except OSError as exc:
        return f"auto-recover stamp invalid: {exc}"
    return ""


def _egress_fresh(state: Path, now: float | None = None) -> bool:
    """True only for a regular `ok` stamp inside the hour. A bad stamp is not cached.

    A symlink and a directory are rejected on their own. The read does not
    treat IsADirectoryError as a cache miss, so dropping the directory check
    fails the caller instead of looking cached. A symlink is not followed.
    """
    stamp = state / EGRESS_STAMP
    current = time.time() if now is None else now
    try:
        info = os.lstat(stamp)
    except OSError:
        return False
    # Only a plain regular file counts. A FIFO would block a read forever and a
    # socket would raise, so neither is ever opened.
    if not stat.S_ISREG(info.st_mode):
        return False
    if info.st_mtime > current + STAMP_SKEW_S:
        return False
    if current - info.st_mtime >= EGRESS_WINDOW_S:
        return False
    fd = -1
    try:
        fd = os.open(stamp, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_ino, opened.st_dev) != (info.st_ino, info.st_dev):
            return False
        data = os.read(fd, 64)
    except (OSError, ValueError):
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    return data.decode("utf-8", "replace").strip() == "ok"


def _remember_egress(state: Path) -> None:
    """Record a successful egress check. A directory stamp is left in place."""
    stamp = state / EGRESS_STAMP
    try:
        state.mkdir(parents=True, exist_ok=True)
        try:
            info = os.lstat(stamp)
        except FileNotFoundError:
            info = None
        if info is not None and not stat.S_ISREG(info.st_mode):
            return
        stamp.write_text("ok\n", encoding="utf-8")
    except OSError:
        return


def _upstream_unreachable_cached(state: Path | None) -> bool:
    """Run the egress exec unless a fresh success is cached. Failures are not stored."""
    if state is not None and _egress_fresh(state):
        return False
    unreachable = _upstream_unreachable()
    if state is not None and not unreachable:
        _remember_egress(state)
    return unreachable


def inspect_cage(state: Path | None = None) -> tuple[int, str]:
    """Return (0, 'ok') or (1, reason). Starts only the allowlist, and only with a state dir.

    The stamp is written and verified before docker start, and only when a
    recoverable container is not running. An unwritable stamp starts nothing.
    """
    reasons: list[str] = []
    recover_on = state is not None and not env_off("DOLIOS_CAGE_AUTO_RECOVER")
    seen: dict[str, str | None] = {}
    for name in ALLOW_RECOVER:
        status, err = _status(name)
        if err:
            reasons.append(err)
            seen[name] = None
        else:
            seen[name] = status
    need = [name for name in ALLOW_RECOVER if seen.get(name) not in (None, "running")]
    can_start = False
    if recover_on and need and state is not None:
        block = _recover_block(state)
        if block is None:
            touched = _touch_stamp(state)
            if touched:
                reasons.append(touched)
            else:
                can_start = True
        elif block:
            reasons.append(block)
    for name in ALLOW_RECOVER:
        status = seen.get(name)
        if status is None:
            continue
        if can_start and status != "running":
            if not _start(name):
                status, _again = _status(name)
                status = status or "missing"
        if status != "running":
            reasons.append(f"{name} not running")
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
        if _upstream_unreachable_cached(state):
            reasons.append(f"{PROXY} upstream unreachable")
    # A docker-cli error plus a not-running line is fine. Dedup, keep order.
    seen: list[str] = []
    for reason in reasons:
        if reason not in seen:
            seen.append(reason)
    if not seen:
        return 0, "ok"
    return 1, "; ".join(seen)


def _probe_touches_docker(root: Path, slug: str) -> bool:
    """True when this slug's i3_probes function source mentions docker or the cage."""
    path = root / "scripts" / "i3_probes.py"
    if not path.is_file():
        return False
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("i3_probes_cage_derive", path)
        if spec is None or spec.loader is None:
            return False
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fn = getattr(module, "PROBES", {}).get(slug)
        text = path.read_text(encoding="utf-8")
        if fn is None:
            # The registry names a probe file that is not the real module.
            # Read the function body so a docker call still counts.
            return _source_touches_docker(text, slug)
        source = inspect.getsource(fn)
    except (OSError, TypeError, SyntaxError, ImportError, AttributeError, SystemExit):
        return False
    finally:
        sys.dont_write_bytecode = previous
    if _text_touches_docker(source):
        return True
    # A probe can call _docker_state / _cage_exec_version without saying docker.
    return _source_touches_docker(text, slug)


def _text_touches_docker(text: str) -> bool:
    lowered = text.lower()
    return "docker" in lowered or "agent-cage" in lowered


def _function_body(text: str, name: str) -> str:
    """Source of one function, cut at the next top-level statement."""
    marker = f"def {name}("
    start = text.find(marker)
    if start < 0:
        return ""
    rest = text[start:]
    lines = rest.splitlines(keepends=True)
    end = len(rest)
    taken = 0
    for index, line in enumerate(lines):
        if index == 0:
            taken += len(line)
            continue
        if line.startswith((" ", "\t", "\n", "#")) or line.strip() == "":
            taken += len(line)
            continue
        end = taken
        break
    return rest[:end]


def _source_touches_docker(text: str, slug: str) -> bool:
    body = _function_body(text, slug.replace("-", "_"))
    if not body:
        return False
    if _text_touches_docker(body):
        return True
    # One level of same-file helpers. repowise calls _cage_exec_version.
    for name in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
        helper = _function_body(text, name)
        if helper and helper != body and _text_touches_docker(helper):
            return True
    return False


def row_is_cage(root: Path, slug: str, entry: object) -> bool:
    """A row is a cage row when the registry says so, or the probe touches docker."""
    if isinstance(entry, dict) and entry.get("cage") is True:
        return True
    argv = entry.get("argv") if isinstance(entry, dict) else None
    if isinstance(argv, list):
        blob = " ".join(str(part) for part in argv).lower()
        if "docker" in blob or "agent-cage" in blob:
            return True
        if len(argv) >= 3 and str(argv[1]).replace("\\", "/").endswith("scripts/i3_probes.py"):
            if _probe_touches_docker(root, str(argv[2])):
                return True
    if _probe_touches_docker(root, slug):
        return True
    return False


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
    return row_is_cage(root, slug, checks.get(slug))


def _discovered_dashboard_port() -> int:
    """Lazy import so a partial loop fixture can still run the health report."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from dolioslib.dashboard_ports import discover_cage_dashboard_port

    return discover_cage_dashboard_port()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report agent-cage docker health.")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--state", default="", help="Loop state dir. Enables the allowlisted auto-recover stamp.")
    parser.add_argument("--cage-slug", default="", help="Exit 0 when this slug's health check needs the cage.")
    parser.add_argument("--dashboard-port", action="store_true", help="Print the discovered dashboard host port and exit.")
    parser.add_argument("--dashboard-url", action="store_true", help="Print the discovered dashboard URL and exit.")
    args = parser.parse_args(argv)
    if args.dashboard_port or args.dashboard_url:
        port = _discovered_dashboard_port()
        if args.dashboard_url:
            sys.stdout.write(f"http://127.0.0.1:{port}\n")
        else:
            sys.stdout.write(f"{port}\n")
        return 0
    root = Path(args.root).expanduser()
    if args.cage_slug:
        return 0 if slug_is_cage(root, args.cage_slug) else 1
    code, reason = inspect_cage(_state_dir(args.state))
    sys.stdout.write(reason + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
