"""Dynamic host ports and orphan-safe reclamation.

A preferred port is used when a real TCP bind succeeds. A bind failure caused
by an IPv4 listener or a dual-stack IPv6 wildcard is treated as occupied.
Occupied ports are reclaimed only when every holder is owned. Anything else
is foreign: it is left running and the next free port is used.

Owned means one of:
  (a) the process pid is the pid file and its cmdline matches service_markers
  (b) the process uid is the current user, the cmdline matches a Dolios board,
      cage test-orphan marker, or a script under a deleted dolios/tmp path,
      and the pid is not this process or an ancestor
  (c) the container name starts with ``agent-cage-`` or its compose project
      label is ``agent-cage``

``docker-proxy`` listeners are folded into the container that publishes the
port. They are not signaled on their own. Stale owned containers are removed
with ``docker rm -f``.
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

_ORPHAN_MARKERS = (
    "dolios-board.py",
    "dolios-tests-",
    "aim-probe-",
    "tests_test_",
)
_PROXY_CONTAINER = "agent-cage-proxy"
_COMPOSE_PROJECT = "agent-cage"
_OWNED_NAME_PREFIX = "agent-cage-"
_TERMINATE_WAIT_S = 2.0
_DEFAULT_DASHBOARD = 9090


@dataclass(frozen=True)
class PortHolder:
    """One process or container that publishes a host port."""

    kind: str
    owned: bool
    pid: int | None = None
    cmdline: str = ""
    name: str = ""
    container_id: str = ""


@dataclass(frozen=True)
class PortPick:
    """Port chosen for a bind, plus the foreign ports that were left alone."""

    port: int
    preferred: int
    reclaimed: bool
    skipped_foreign: tuple[int, ...]
    holders: tuple[PortHolder, ...] = ()


def is_port_free(host: str, port: int) -> bool:
    """Return True when a TCP bind to ``host:port`` succeeds.

    Port 0 is the kernel ephemeral allocation and counts as free. A listener
    on the same address, on the IPv4 wildcard, or on ``::`` with
    IPV6_V6ONLY off makes the bind fail. An IPv6-only wildcard does not
    block an IPv4 bind.
    """
    number = _port_number(port)
    if number is None:
        return False
    if number == 0:
        return True
    try:
        infos = socket.getaddrinfo(host, number, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False
    checked = False
    for family, socktype, proto, _canon, sockaddr in infos:
        checked = True
        sock = socket.socket(family, socktype, proto)
        try:
            sock.bind(sockaddr)
        except OSError:
            return False
        finally:
            sock.close()
    return checked


def find_port_holders(
    port: int,
    *,
    pid_file: str | os.PathLike[str] | None = None,
    ss_bin: str = "ss",
    docker_bin: str = "docker",
    service_markers: tuple[str, ...] | list[str] = (),
) -> list[PortHolder]:
    """Return listeners and containers for ``port``, each marked owned or foreign."""
    number = _port_number(port)
    if number is None or number == 0:
        return []
    markers = tuple(str(item) for item in service_markers)
    recorded = _read_pid(pid_file)
    ancestors = _self_and_ancestors()
    processes = _process_holders(number, ss_bin, recorded, markers, ancestors)
    containers = _container_holders(number, docker_bin)
    if containers:
        processes = [item for item in processes if not _is_docker_proxy(item.cmdline)]
    return processes + containers


def reclaim_or_pick_port(
    host: str,
    preferred: int,
    *,
    fallback_span: int = 64,
    pid_file: str | os.PathLike[str] | None = None,
    service_markers: tuple[str, ...] | list[str] = (),
    clean_orphans: bool = True,
    ss_bin: str = "ss",
    docker_bin: str = "docker",
) -> PortPick:
    """Use ``preferred`` when it is free or every holder is owned.

    Foreign holders are never signaled or removed. Their ports are recorded
    in ``skipped_foreign`` and the scan continues through
    ``preferred + fallback_span``. When that span has no free port, the
    result is port 0 so the caller can bind an ephemeral port.
    """
    preferred_n = int(preferred)
    if preferred_n < 0 or preferred_n > 65535:
        raise ValueError("preferred port out of range")
    span = max(0, int(fallback_span))
    markers = tuple(str(item) for item in service_markers)

    def holders_for(number: int) -> tuple[PortHolder, ...]:
        return tuple(find_port_holders(
            number,
            pid_file=pid_file,
            ss_bin=ss_bin,
            docker_bin=docker_bin,
            service_markers=markers,
        ))

    if is_port_free(host, preferred_n):
        return PortPick(preferred_n, preferred_n, False, (), ())

    holders = holders_for(preferred_n)
    reclaimed = False
    skipped: list[int] = []
    if holders and all(item.owned for item in holders) and clean_orphans:
        _terminate(holders, docker_bin)
        reclaimed = True
        if is_port_free(host, preferred_n):
            return PortPick(preferred_n, preferred_n, True, (), holders)
    else:
        skipped.append(preferred_n)

    limit = min(65535, preferred_n + span)
    for number in range(preferred_n + 1, limit + 1):
        if is_port_free(host, number):
            return PortPick(number, preferred_n, reclaimed, tuple(skipped), ())
        found = holders_for(number)
        if not found or not all(item.owned for item in found):
            skipped.append(number)
    return PortPick(0, preferred_n, reclaimed, tuple(skipped), ())


def write_port_state(path: str | os.PathLike[str], payload: dict) -> None:
    """Atomically replace ``path`` with a JSON object."""
    if not isinstance(payload, dict):
        raise TypeError("port state must be a JSON object")
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    _atomic_text(Path(path), text)


def read_port_state(path: str | os.PathLike[str]) -> dict | None:
    """Return the JSON object at ``path``, or None when it is missing or corrupt."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def upsert_env_file(path: str | os.PathLike[str], updates: dict[str, str]) -> None:
    """Update ``KEY=value`` lines and keep every other line, including comments.

    Missing keys are appended. ``export KEY=`` keeps the export prefix.
    Commented lines are not treated as assignments.
    """
    target = Path(path)
    try:
        original = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        original = ""
    except OSError:
        raise
    newline = "\r\n" if "\r\n" in original else "\n"
    kept: list[str] = []
    seen: set[str] = set()
    assignment = re.compile(r"^(export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
    for line in original.splitlines():
        if line.lstrip().startswith("#"):
            kept.append(line)
            continue
        match = assignment.match(line)
        if match and match.group(2) in updates:
            key = match.group(2)
            prefix = match.group(1) or ""
            kept.append(f"{prefix}{key}={_format_env_value(updates[key])}")
            seen.add(key)
            continue
        kept.append(line)
    for key, value in updates.items():
        if key not in seen:
            kept.append(f"{key}={_format_env_value(value)}")
    body = newline.join(kept)
    if body and not body.endswith(("\n", "\r\n")):
        body += newline
    if not body and updates:
        body = newline.join(f"{key}={_format_env_value(value)}" for key, value in updates.items()) + newline
    _atomic_text(target, body)


def discover_cage_dashboard_port(
    agentcage_dir: str | os.PathLike[str] | None = None,
    docker_bin: str | None = None,
) -> int:
    """Return the agent-cage dashboard host port.

    Precedence:
      1. live ``docker inspect agent-cage-proxy`` HostPort for ``9090/tcp``
      2. ``$AGENTCAGE_DIR/runtime-ports.json`` key ``dashboard_port``
      3. ``$AGENTCAGE_DIR/.env`` key ``DASHBOARD_PORT``
      4. process environment ``DASHBOARD_PORT``
      5. 9090
    """
    directory = _agentcage_dir(agentcage_dir)
    binary = docker_bin or os.environ.get("DOLIOS_DOCKER_BIN") or "docker"
    live = _live_proxy_host_port(binary)
    if live is not None:
        return live
    state = read_port_state(directory / "runtime-ports.json")
    recorded = _as_port(None if state is None else state.get("dashboard_port"))
    if recorded is not None:
        return recorded
    from_file = _as_port(_env_file_value(directory / ".env", "DASHBOARD_PORT"))
    if from_file is not None:
        return from_file
    from_env = _as_port(os.environ.get("DASHBOARD_PORT"))
    if from_env is not None:
        return from_env
    return _DEFAULT_DASHBOARD


def _port_number(port: object) -> int | None:
    if isinstance(port, bool) or not isinstance(port, int):
        return None
    if 0 <= port <= 65535:
        return port
    return None


def _as_port(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    if 1 <= number <= 65535:
        return number
    return None


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".port-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _format_env_value(value: str) -> str:
    text = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./:@+-]*", text):
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")
    return f'"{escaped}"'


def _read_pid(pid_file: str | os.PathLike[str] | None) -> int | None:
    if pid_file is None:
        return None
    try:
        text = Path(pid_file).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    if not text.isdigit():
        return None
    pid = int(text)
    if pid <= 0:
        return None
    return pid


def _self_and_ancestors() -> set[int]:
    found: set[int] = set()
    pid = os.getpid()
    while pid > 0 and pid not in found:
        found.add(pid)
        try:
            text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            break
        parent = 0
        for line in text.splitlines():
            if line.startswith("PPid:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    parent = int(parts[1])
                break
        if parent <= 0 or parent == pid:
            break
        pid = parent
    return found


def _cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()


def _uid(pid: int) -> int | None:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    for line in text.splitlines():
        if line.startswith("Uid:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1])
    return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    try:
        state = stat.rsplit(")", 1)[1].split()[0]
    except IndexError:
        return False
    return state != "Z"


def _script_token(cmdline: str) -> str | None:
    """Executable script path, not an arbitrary argument.

    ``python -c`` has no script file. A deleted path passed only as an
    argument must not mark the process owned.
    """
    tokens = cmdline.split()
    if not tokens:
        return None
    if "python" not in Path(tokens[0]).name:
        return tokens[0]
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token == "-c":
            return None
        if token.startswith("-"):
            index += 1
            continue
        return token
    return None


def _deleted_tmp_script(cmdline: str) -> bool:
    token = _script_token(cmdline)
    if not token or "dolios/tmp/" not in token.replace("\\", "/"):
        return False
    return not os.path.exists(token)


def _orphan_cmdline(cmdline: str) -> bool:
    if any(marker in cmdline for marker in _ORPHAN_MARKERS):
        return True
    return _deleted_tmp_script(cmdline)


def _marker_match(cmdline: str, markers: tuple[str, ...]) -> bool:
    return any(marker and marker in cmdline for marker in markers)


def _owned_process(
    pid: int,
    cmdline: str,
    recorded: int | None,
    markers: tuple[str, ...],
    ancestors: set[int],
) -> bool:
    if pid in ancestors:
        return False
    if recorded is not None and pid == recorded and _marker_match(cmdline, markers):
        return True
    uid = _uid(pid)
    if uid is None or uid != os.getuid():
        return False
    return _orphan_cmdline(cmdline)


def _process_holders(
    port: int,
    ss_bin: str,
    recorded: int | None,
    markers: tuple[str, ...],
    ancestors: set[int],
) -> list[PortHolder]:
    try:
        result = subprocess.run(
            [ss_bin, "-ltnp", f"sport = :{port}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    holders: list[PortHolder] = []
    seen: set[int] = set()
    for line in (result.stdout or "").splitlines():
        fields = line.split()
        if not fields or fields[0] != "LISTEN":
            continue
        if _local_port(line) != port:
            continue
        for pid in _pids(line):
            if pid in seen:
                continue
            seen.add(pid)
            cmdline = _cmdline(pid)
            holders.append(PortHolder(
                kind="process",
                owned=_owned_process(pid, cmdline, recorded, markers, ancestors),
                pid=pid,
                cmdline=cmdline,
                name=Path(cmdline.split()[0]).name if cmdline else "",
            ))
    return holders


def _local_port(line: str) -> int | None:
    match = re.search(r"(?:\[(?:[^\]]+)\]|\*|[\d.]+):(\d+)\s", line)
    if not match:
        return None
    return int(match.group(1))


def _pids(line: str) -> list[int]:
    return [int(item) for item in re.findall(r"pid=(\d+)", line)]


def _is_docker_proxy(cmdline: str) -> bool:
    if not cmdline:
        return False
    base = Path(cmdline.split()[0]).name
    return base == "docker-proxy" or "docker-proxy" in cmdline.split()


def _container_holders(port: int, docker_bin: str) -> list[PortHolder]:
    try:
        result = subprocess.run(
            [docker_bin, "ps", "-a", "--no-trunc", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    holders: list[PortHolder] = []
    for row in _parse_ps(result.stdout or ""):
        ports = str(row.get("Ports") or row.get("ports") or "")
        if not _publishes(ports, port):
            continue
        name = str(row.get("Names") or row.get("Name") or "")
        name = name.split(",")[0].strip().lstrip("/")
        labels = row.get("Labels", row.get("Label", ""))
        owned = _owned_container(name, labels)
        container_id = str(row.get("ID") or row.get("Id") or "")
        holders.append(PortHolder(
            kind="container",
            owned=owned,
            name=name,
            container_id=container_id,
            cmdline=ports,
        ))
    return holders


def _parse_ps(stdout: str) -> list[dict]:
    text = stdout.strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    rows: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _publishes(ports: str, port: int) -> bool:
    pattern = re.compile(rf"(?:^|[\s,])(?:\[[^\]]*\]|[^:\s,]+):{port}->")
    if pattern.search(ports):
        return True
    bare = re.compile(rf"(?:^|[\s,]){port}->")
    return bare.search(ports) is not None


def _label_map(labels: object) -> dict[str, str]:
    if isinstance(labels, dict):
        return {str(key): str(value) for key, value in labels.items()}
    text = str(labels or "")
    found: dict[str, str] = {}
    for part in text.split(","):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        found[key.strip()] = value.strip()
    return found


def _owned_container(name: str, labels: object) -> bool:
    if name.startswith(_OWNED_NAME_PREFIX):
        return True
    mapped = _label_map(labels)
    project = mapped.get("com.docker.compose.project", "")
    return project == _COMPOSE_PROJECT


def _terminate(holders: tuple[PortHolder, ...] | list[PortHolder], docker_bin: str) -> None:
    for holder in holders:
        if not holder.owned or holder.kind != "container":
            continue
        target = holder.container_id or holder.name
        if not target:
            continue
        try:
            subprocess.run(
                [docker_bin, "rm", "-f", target],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
    for holder in holders:
        if not holder.owned or holder.kind != "process" or not holder.pid:
            continue
        if _is_docker_proxy(holder.cmdline):
            continue
        _signal_down(holder.pid)


def _signal_down(pid: int) -> bool:
    if pid in _self_and_ancestors():
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    if _wait_dead(pid, _TERMINATE_WAIT_S):
        return True
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return _wait_dead(pid, 1.0)


def _wait_dead(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if not _alive(pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _agentcage_dir(explicit: str | os.PathLike[str] | None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser()
    raw = os.environ.get("AGENTCAGE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".agentcage"


def _live_proxy_host_port(docker_bin: str) -> int | None:
    try:
        result = subprocess.run(
            [docker_bin, "inspect", "--format", "{{json .NetworkSettings.Ports}}", _PROXY_CONTAINER],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout or "")
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    binding = data.get("9090/tcp")
    if not isinstance(binding, list):
        return None
    for item in binding:
        if not isinstance(item, dict):
            continue
        port = _as_port(item.get("HostPort"))
        if port is not None:
            return port
    return None


def _env_file_value(path: Path, key: str) -> str | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    found: str | None = None
    for line in lines:
        body = line.strip()
        if not body or body.startswith("#"):
            continue
        if body.startswith("export "):
            body = body[len("export "):].strip()
        if "=" not in body:
            continue
        name, value = body.split("=", 1)
        if name.strip() != key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        found = value
    return found
