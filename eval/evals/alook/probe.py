#!/usr/bin/env python3
"""Keyless offline trial of alook (Entry 230).

alook is a self-hostable TypeScript workspace where people and local coding
agents share rooms; each agent gets a persistent identity (handle, inbox, room
memberships), and a local daemon runs the agents. This probe runs the pinned
checkout, built from source, and exercises the local stack end to end:

  1. src/app/dist/index.js onboard --skip-register starts the local web, email,
     WebSocket, and queue services (wrangler dev --local) on localhost;
  2. a local account is created with POST /api/auth/sign-up/email;
  3. a machine pairing token is created and the bundled daemon is started with
     it; the machine must show status online;
  4. a server is created (POST /api/community/servers) and listed; its default
     channels are listed;
  5. a bot identity is created on the paired machine (POST /api/community/bots)
     and listed;
  6. a message is posted to the default room channel and read back;
  7. an unauthenticated read of the server list must be refused;
  8. alook-app stop stops the services; the daemon, which stop leaves running,
     is stopped by killing its process group.

Inputs:
  --upstream  git checkout of https://github.com/alookai/alook at the card pin,
              with dependencies installed (pnpm install --frozen-lockfile
              --ignore-scripts) and built: pnpm --filter @alook/app bundle,
              pnpm --filter @alook/agent-driver build, pnpm --filter
              @alook/daemon build, pnpm --filter @alook/app build, and
              node src/app/scripts/bundle-daemon.mjs.

Run offline, for example:

  unshare -rn sh -c 'ip link set lo up; exec "$@"' sh \
    env TMPDIR=$DOLIOS_TMP/tmp PYTHONDONTWRITEBYTECODE=1 \
    python3 eval/evals/alook/probe.py --upstream $DOLIOS_TMP/src

The services bind localhost, so loopback is brought up inside the namespace
when it is down. Every subprocess runs in its own session with an explicit
timeout; on timeout, and after it exits, its whole process group is killed
(never the probe's own group). The long-running services and the daemon are
tracked and their groups are killed in a finally block. HOME, XDG_*, TMPDIR,
npm_config_cache, COREPACK_HOME, and the alook self-hosted directory used by
child processes point inside the probe's temporary directory.

Writes results.json beside this script unless --out is given. Exit 0 when the
pin matches and every check passed. Exit 1 when the pin matches but a check
failed (results are still written). Exit 2 when the upstream checkout is
missing, is not a git checkout, is not at the pin, its dependencies or build
(dist/ or bundled/) are missing, or node is missing; nothing is written in
that case.
"""
from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "6b0f50f8e54c9d85dec2d887fdc2d70cafaed4af"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000
TIMEOUT_S = 120
START_TIMEOUT_S = 240
GIT_TIMEOUT_S = 60
WEB = "http://localhost:15210"
WS = "ws://localhost:15212"
PORTS = (15210, 15211, 15212, 15213)
CONTRACT = {"X-Alook-Community-Contract": "11"}
PRIVATE_KEYS = {"hostname", "displayName", "osRelease"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int | None:
    if not path.exists():
        return None
    total = 0
    if path.is_file():
        return path.stat().st_size
    for root, dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def stop_group(proc: subprocess.Popen) -> None:
    """Kill the whole process group, even when the leader has already exited.

    A leader that forks a child and exits early leaves that child in the group,
    so the group is signalled unconditionally instead of only while the leader lives.
    """
    # start_new_session makes the leader's pid its pgid. Never signal our own group.
    pgid = proc.pid
    own_group = pgid == os.getpgrp()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if own_group:
                if proc.poll() is None:
                    proc.send_signal(sig)
            else:
                os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            continue
        if sig == signal.SIGTERM:
            # Give the group a moment to leave after SIGTERM, then SIGKILL whatever remains.
            if not own_group and not group_alive(pgid):
                break  # nothing left in the group
            time.sleep(0.2)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def kill_pgid(pgid: int) -> None:
    """Kill a process group identified by pgid, never the probe's own group."""
    if pgid <= 1 or pgid == os.getpgrp():
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(0.5)


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def run(cmd: list[str], cwd: Path, env: dict, timeout: int = TIMEOUT_S) -> dict:
    t0 = time.perf_counter()
    timed_out = False
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(cwd),
                            env=env, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_group(proc)
            stdout, stderr = proc.communicate()
        code = proc.returncode
    finally:
        # Close: kill anything the command left behind in its group.
        stop_group(proc)
    return {"exit_code": code, "stdout": stdout or "", "stderr": stderr or "", "timed_out": timed_out,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git in its own session; on timeout kill its whole process group.

    A hanging git can spawn helpers (credential helpers, hooks, fsmonitor) that
    stay in git's process group, so the timeout kills the group, not only git.
    """
    cmd = ["git", "-C", str(repo), *args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=GIT_TIMEOUT_S)
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        stop_group(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        return subprocess.CompletedProcess(cmd, 124, out or "", (err or "") + "\ngit timed out after %ds" % GIT_TIMEOUT_S)


def loopback_up() -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            port = s.getsockname()[1]
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass
        return True
    except OSError:
        return False


def ensure_loopback() -> dict:
    before = loopback_up()
    action = "none"
    if not before:
        ip = shutil.which("ip") or "/usr/sbin/ip"
        if Path(ip).exists():
            try:
                subprocess.run([ip, "link", "set", "lo", "up"], capture_output=True, timeout=GIT_TIMEOUT_S)
                action = "ip link set lo up"
            except subprocess.TimeoutExpired:
                action = "ip link set lo up timed out"
    return {"loopback_up_before": before, "action": action, "loopback_up_during_probe": loopback_up()}


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except OSError:
        return False


def snapshot(bases: list[Path], skip: list[Path]) -> dict[str, str]:
    """Shallow metadata snapshot of the top-level entries of each watched base.

    Only the direct children of each base are listed (os.scandir), and only
    type, size, and mtime are recorded. File contents are never read and
    subdirectories are never recursed into, so a watched HOME that holds very
    large files (disk images, blockchain databases) cannot exhaust memory.
    """
    out: dict[str, str] = {}
    skip_s = [str(p) for p in skip]
    for base in bases:
        if not base.is_dir():
            continue
        try:
            entries = list(os.scandir(base))
        except OSError:
            continue
        for e in entries:
            ps = e.path
            if any(ps == s or ps.startswith(s + "/") for s in skip_s):
                continue
            if e.name == "__pycache__":
                continue
            try:
                st = e.stat(follow_symlinks=False)
                if e.is_symlink():
                    kind = "link:" + os.readlink(ps)
                elif e.is_dir(follow_symlinks=False):
                    kind = "dir"
                else:
                    kind = "file"
                out[ps] = kind if e.is_dir(follow_symlinks=False) else "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
            except OSError:
                out[ps] = "unreadable"
    return out


def alook_state(home: Path) -> str:
    """Top-level metadata of the real HOME's ~/.alook, which an unisolated alook run would create."""
    p = home / ".alook"
    try:
        st = p.lstat()
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unreadable"
    return "%d:%d" % (st.st_size, st.st_mtime_ns)


def watched_label(path: str, home: Path, cwd: Path) -> str:
    for label, base in (("$HOME", home), ("$CWD", cwd)):
        b = str(base)
        if path == b:
            return label
        if path.startswith(b + "/"):
            return label + path[len(b):]
    return "$OTHER"


class Client:
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body: dict | None = None, contract: bool = True,
             origin: bool = True, timeout: int = 30) -> tuple[int, object]:
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if origin:
            headers["Origin"] = WEB
        if contract:
            headers.update(CONTRACT)
        req = urllib.request.Request(WEB + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                code = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            code = exc.code
        except (urllib.error.URLError, OSError):
            return 0, None
        try:
            return code, json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            return code, None


def scrub(value, hostnames: set[str]):
    """Drop host-identifying fields and replace hostname strings anywhere in a JSON value."""
    if isinstance(value, dict):
        return {k: scrub(v, hostnames) for k, v in value.items() if k not in PRIVATE_KEYS}
    if isinstance(value, list):
        return [scrub(v, hostnames) for v in value]
    if isinstance(value, str):
        for h in hostnames:
            if h and h in value:
                value = value.replace(h, "<host>")
        return value
    return value


def host_names() -> set[str]:
    names = set()
    for n in (socket.gethostname(), os.uname().nodename):
        if n:
            names.add(n)
            names.add(n.split(".")[0])
    return {n for n in names if len(n) >= 3}


def daemon_rows(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].startswith("cm_"):
            pids = [int(t) for t in parts[1:] if t.isdigit()]
            rows.append({"id": parts[0], "pid": pids[-1] if pids else None, "state": parts[-1]})
    return rows


def child_env(base_env, td: Path) -> tuple[dict, Path]:
    """Environment for every child process, with HOME, caches, and alook state inside td."""
    env = dict(base_env)
    iso_home = td / "home"
    for d in (iso_home, td / "tmp", td / "xdg-config", td / "xdg-data", td / "xdg-cache", td / "npm-cache",
              td / "corepack", td / "self-hosted"):
        d.mkdir(parents=True, exist_ok=True)
    for key in list(env):
        if key.startswith("ALOOK_"):
            env.pop(key)
    env.update({
        "HOME": str(iso_home),
        "TMPDIR": str(td / "tmp"),
        "XDG_CONFIG_HOME": str(td / "xdg-config"),
        "XDG_DATA_HOME": str(td / "xdg-data"),
        "XDG_CACHE_HOME": str(td / "xdg-cache"),
        "npm_config_cache": str(td / "npm-cache"),
        "COREPACK_HOME": str(td / "corepack"),
        "ALOOK_SELF_HOSTED_DIR": str(td / "self-hosted"),
        "NEXT_TELEMETRY_DISABLED": "1",
        "WRANGLER_SEND_METRICS": "false",
        "PYTHONDONTWRITEBYTECODE": "1",
        "NO_COLOR": "1",
    })
    return env, iso_home


def online_wait_s() -> float:
    """Seconds to wait for the paired machine to come online (default 60).

    ALOOK_PROBE_ONLINE_WAIT_S shortens the wait for offline stub runs in tests.
    """
    raw = os.environ.get("ALOOK_PROBE_ONLINE_WAIT_S", "")
    try:
        value = float(raw) if raw else 60.0
    except ValueError:
        return 60.0
    return value if value >= 0 else 60.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    app = up / "src" / "app"
    cli = app / "dist" / "index.js"
    daemon_cli = app / "dist" / "daemon" / "cli" / "index.js"
    bundled = app / "bundled"
    if not (up / "package.json").is_file() or not (app / "package.json").is_file():
        print("upstream checkout missing", file=sys.stderr)
        return 2
    if not (up / ".git").exists():
        print("upstream is not a git checkout", file=sys.stderr)
        return 2
    head_proc = git(up, "rev-parse", "HEAD")
    head = head_proc.stdout.strip()
    if head_proc.returncode != 0 or head != PIN:
        if "timed out" in (head_proc.stderr or ""):
            print("git rev-parse timed out after %ds" % GIT_TIMEOUT_S, file=sys.stderr)
            return 2
        print("upstream HEAD %s is not the pin %s" % (head or "(none)", PIN), file=sys.stderr)
        return 2
    if not (up / "node_modules" / ".bin" / "wrangler").exists():
        print("upstream dependencies missing: run pnpm install --frozen-lockfile --ignore-scripts in the checkout",
              file=sys.stderr)
        return 2
    if not cli.is_file() or not daemon_cli.is_file():
        print("upstream build missing: src/app/dist (app CLI and bundled daemon) not built", file=sys.stderr)
        return 2
    if not (bundled / "web").is_dir():
        print("upstream build missing: src/app/bundled (run pnpm --filter @alook/app bundle)", file=sys.stderr)
        return 2
    node = shutil.which("node")
    if not node:
        print("node missing", file=sys.stderr)
        return 2

    status = git(up, "status", "--porcelain", "--untracked-files=no")
    pkg = json.loads((app / "package.json").read_text(encoding="utf-8"))
    license_text = (up / "LICENSE").read_text(encoding="utf-8", errors="replace") if (up / "LICENSE").is_file() else ""

    home = Path(os.environ.get("HOME", tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    tmpdir = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    loop = ensure_loopback()
    hosts = host_names()

    checks: dict[str, bool] = {}
    checks["pin_matches"] = head == PIN
    checks["upstream_tracked_clean_before"] = status.returncode == 0 and not status.stdout.strip()
    checks["license_apache_2_0"] = ("Apache License" in license_text and "Version 2.0, January 2004" in license_text
                                    and pkg.get("license") == "Apache-2.0")
    checks["version_0_1_92"] = pkg.get("version") == "0.1.92"
    direct = sorted((pkg.get("dependencies") or {}).keys())
    checks["ten_direct_dependencies"] = len(direct) == 10 and "wrangler" in direct

    services: subprocess.Popen | None = None
    daemon_pgids: set[int] = set()
    record: dict = {}
    with tempfile.TemporaryDirectory(prefix="alook-", dir=str(tmpdir) if tmpdir.is_dir() else None) as td_s:
        td = Path(td_s).resolve()
        env, iso_home = child_env(os.environ, td)
        node_version = run([node, "--version"], td, env, timeout=GIT_TIMEOUT_S)["stdout"].strip()
        before = snapshot([home, cwd], skip=[td])
        alook_home_before = alook_state(home)
        ports_busy_before = [p for p in PORTS if port_open(p)]
        checks["trial_ports_free_before"] = not ports_busy_before

        client = Client()
        startup: dict = {"ready": False, "ready_after_s": None}
        pair: dict = {}
        machine: dict = {}
        server: dict = {}
        channels: dict = {}
        bot: dict = {}
        message: dict = {}
        shutdown: dict = {}
        try:
            if not ports_busy_before:
                t0 = time.perf_counter()
                log = open(td / "onboard.log", "w", encoding="utf-8")
                services = subprocess.Popen([node, str(cli), "onboard", "--skip-register"], cwd=str(app), env=env,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                            start_new_session=True)
                deadline = t0 + START_TIMEOUT_S
                while time.perf_counter() < deadline:
                    code, _ = client.call("GET", "/api/auth/session", contract=False, timeout=5)
                    if code:
                        startup["ready"] = True
                        break
                    if services.poll() is not None:
                        break
                    time.sleep(1)
                startup["ready_after_s"] = round(time.perf_counter() - t0, 1)
                startup["services_listening"] = [p for p in PORTS if port_open(p)]
            checks["services_ready"] = startup["ready"] and not any(
                "Error" in l for l in (td / "onboard.log").read_text(encoding="utf-8", errors="replace").splitlines()
            ) if (td / "onboard.log").is_file() else False

            # 2. Local account.
            code, body = client.call("POST", "/api/auth/sign-up/email",
                                     {"email": "trial@local.alook", "password": "dev-password-000", "name": "trial"},
                                     contract=False)
            user = (body or {}).get("user", {}) if isinstance(body, dict) else {}
            record["signup"] = {"status": code, "user_is_bot": user.get("isBot"), "session_cookie": bool(client.jar)}
            checks["local_account_created"] = code == 200 and user.get("isBot") is False and bool(client.jar)

            # 3. Pairing token and daemon.
            code, body = client.call("POST", "/api/community/machines/pair", {})
            token = body.get("tokenId", "") if isinstance(body, dict) else ""
            pair = {"status": code, "token_prefix_ok": isinstance(token, str) and token.startswith("cmt_")}
            checks["pairing_token_created"] = code == 200 and pair["token_prefix_ok"]
            dstart = run([node, str(daemon_cli), "daemon", "start", "--machine-key", token or "none",
                          "--server-url", WEB, "--ws-url", WS], app, env, timeout=TIMEOUT_S)
            pair["daemon_start_exit"] = dstart["exit_code"]
            pair["daemon_start_timed_out"] = dstart["timed_out"]
            online_deadline = time.perf_counter() + online_wait_s()
            machines: list = []
            while True:
                code_m, body_m = client.call("GET", "/api/community/machines")
                machines = body_m.get("machines", []) if isinstance(body_m, dict) else []
                if (machines and machines[0].get("status") == "online") or time.perf_counter() > online_deadline:
                    break
                time.sleep(2)
            dlist = run([node, str(daemon_cli), "daemon", "list"], app, env, timeout=GIT_TIMEOUT_S)
            rows = daemon_rows(dlist["stdout"])
            for r in rows:
                if r["pid"]:
                    try:
                        daemon_pgids.add(os.getpgid(r["pid"]))
                    except (ProcessLookupError, PermissionError):
                        pass
            m0 = machines[0] if machines else {}
            runtimes = m0.get("availableRuntimes") or []
            machine = {
                "count": len(machines),
                "status": m0.get("status"),
                "daemon_version": m0.get("daemonVersion"),
                "platform": m0.get("platform"),
                "arch": m0.get("arch"),
                "healthy_runtimes": sorted(r.get("id") for r in runtimes if r.get("status") == "healthy"),
                "runtime_count": len(runtimes),
                "daemon_list_rows": len(rows),
                "daemon_list_running": sum(1 for r in rows if r["state"] == "running"),
                "host_fields_omitted": sorted(k for k in PRIVATE_KEYS if k in m0),
            }
            checks["daemon_started"] = dstart["exit_code"] == 0 and not dstart["timed_out"] and len(rows) == 1
            checks["paired_machine_online"] = (code_m == 200 and len(machines) == 1 and m0.get("status") == "online"
                                               and m0.get("daemonVersion") == "0.1.92")

            # 4. Server and default channels.
            code, body = client.call("POST", "/api/community/servers", {"name": "dolios-trial"})
            srv = body.get("server", {}) if isinstance(body, dict) else {}
            sid = srv.get("id")
            code_l, body_l = client.call("GET", "/api/community/servers")
            listed = body_l.get("servers", []) if isinstance(body_l, dict) else []
            server = {"create_status": code, "name": srv.get("name"), "list_status": code_l,
                      "listed_names": sorted(s.get("name") for s in listed),
                      "listed_roles": sorted(s.get("role") for s in listed)}
            checks["server_created_and_listed"] = (code == 201 and srv.get("name") == "dolios-trial"
                                                   and code_l == 200 and "dolios-trial" in server["listed_names"]
                                                   and "owner" in server["listed_roles"])
            code_c, body_c = client.call("GET", "/api/community/servers/%s/channels" % sid) if sid else (0, None)
            chans = body_c.get("channels", []) if isinstance(body_c, dict) else []
            room = [c for c in chans if c.get("name") == "room"]
            channels = {"status": code_c, "names": sorted(c.get("name") for c in chans),
                        "types": sorted(set(c.get("type") for c in chans))}
            checks["default_channels_present"] = code_c == 200 and {"all", "room"} <= set(channels["names"])

            # 5. Bot identity on the paired machine.
            mid = m0.get("id")
            code_b, body_b = client.call("POST", "/api/community/bots",
                                         {"name": "trialbot", "machineId": mid, "runtime": "claude", "greet": False})
            b = body_b.get("bot", {}) if isinstance(body_b, dict) else {}
            code_bl, body_bl = client.call("GET", "/api/community/bots")
            bots = body_bl.get("bots", []) if isinstance(body_bl, dict) else []
            bot = {"create_status": code_b, "name": b.get("name"), "runtime": b.get("runtime"),
                   "bound_to_paired_machine": bool(mid) and b.get("machineId") == mid,
                   "list_status": code_bl, "listed": [{"name": x.get("name"), "runtime": x.get("runtime"),
                                                        "presence": x.get("presence")} for x in bots]}
            checks["bot_identity_created_and_listed"] = (
                code_b == 201 and b.get("name") == "trialbot" and bot["bound_to_paired_machine"]
                and code_bl == 200 and any(x.get("name") == "trialbot" for x in bots))

            # 6. Message in the room channel.
            cid = room[0]["id"] if room else None
            text = "hello from the offline trial"
            if cid:
                code_p, body_p = client.call("POST", "/api/community/channels/%s/messages" % cid, {"content": text})
                code_g, body_g = client.call("GET", "/api/community/channels/%s/messages" % cid)
            else:
                code_p, body_p, code_g, body_g = 0, None, 0, None
            posted = body_p.get("message", {}) if isinstance(body_p, dict) else {}
            msgs = body_g.get("messages", []) if isinstance(body_g, dict) else []
            message = {"post_status": code_p, "posted_content": posted.get("content"), "posted_seq": posted.get("seq"),
                       "read_status": code_g, "read_contents": [m.get("content") for m in msgs],
                       "read_authors": sorted(set(m.get("authorName") for m in msgs))}
            checks["room_message_posted_and_read_back"] = (code_p == 201 and posted.get("content") == text
                                                           and code_g == 200 and text in message["read_contents"])

            # 7. Unauthenticated access refused.
            anon = Client()
            code_a, _ = anon.call("GET", "/api/community/servers")
            record["unauthenticated_servers_status"] = code_a
            checks["unauthenticated_read_refused"] = code_a in (401, 403)
        finally:
            # 8. Shutdown: alook-app stop, then kill the daemon group(s) and the services group.
            stop = run([node, str(cli), "stop"], app, env, timeout=GIT_TIMEOUT_S)
            time.sleep(1)
            dlist = run([node, str(daemon_cli), "daemon", "list"], app, env, timeout=GIT_TIMEOUT_S)
            rows_after_stop = daemon_rows(dlist["stdout"])
            for r in rows_after_stop:
                if r["pid"]:
                    try:
                        daemon_pgids.add(os.getpgid(r["pid"]))
                    except (ProcessLookupError, PermissionError):
                        pass
            for pg in sorted(daemon_pgids):
                kill_pgid(pg)
            if services is not None:
                stop_group(services)
            deadline = time.perf_counter() + 15
            while time.perf_counter() < deadline and any(group_alive(pg) for pg in daemon_pgids):
                time.sleep(0.5)
            shutdown = {
                "stop_exit": stop["exit_code"],
                "daemon_rows_after_app_stop": len(rows_after_stop),
                "daemon_groups_killed": len(daemon_pgids),
                "daemon_groups_alive_after_kill": sum(1 for pg in daemon_pgids if group_alive(pg)),
                "services_group_alive_after_kill": bool(services is not None and group_alive(services.pid)),
                "ports_listening_after": [p for p in PORTS if port_open(p)],
            }
        checks["services_stopped"] = (shutdown.get("stop_exit") == 0 and not shutdown.get("ports_listening_after")
                                      and not shutdown.get("services_group_alive_after_kill"))
        checks["daemon_stopped_by_group_kill"] = (shutdown.get("daemon_groups_killed", 0) >= 1
                                                  and shutdown.get("daemon_groups_alive_after_kill") == 0)

        after = snapshot([home, cwd], skip=[td])
        changed = sorted(set(before) ^ set(after) | {k for k in set(before) & set(after) if before[k] != after[k]})
        alook_home_after = alook_state(home)
        checks["watched_paths_unchanged"] = not changed and alook_home_before == alook_home_after
        status_after = git(up, "status", "--porcelain", "--untracked-files=no")
        checks["upstream_tracked_clean_after"] = status_after.returncode == 0 and not status_after.stdout.strip()
        iso_writes = sorted(str(p.relative_to(iso_home)) for p in iso_home.rglob("*") if p.is_file())[:40]

        dist_bytes = du_bytes(app / "dist")
        bundled_bytes = du_bytes(bundled)
        runtime = (dist_bytes or 0) + (bundled_bytes or 0)
        footprint = {
            "app_dist_bytes": dist_bytes,
            "app_bundled_bytes": bundled_bytes,
            "runtime_dist_plus_bundled_bytes": runtime,
            "build_node_modules_bytes": du_bytes(up / "node_modules"),
            "runtime_over_50mb_bar": runtime > I2_COPY_BAR_BYTES,
            "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
            "wrangler_version": None,
        }
        try:
            footprint["wrangler_version"] = json.loads(
                (up / "node_modules" / "wrangler" / "package.json").read_text(encoding="utf-8")).get("version")
        except (OSError, ValueError):
            wp = pkg.get("dependencies", {}).get("wrangler")
            footprint["wrangler_version"] = wp

        results = {
            "tool": "alook",
            "entry": "sources/entries/230-alook.md",
            "source_url": "https://github.com/alookai/alook",
            "pin": PIN,
            "upstream_head": head,
            "package": pkg.get("name"),
            "package_version": pkg.get("version"),
            "license": pkg.get("license"),
            "license_sha256": sha256_file(up / "LICENSE") if (up / "LICENSE").is_file() else None,
            "package_json_sha256": sha256_file(app / "package.json"),
            "root_package_json_sha256": sha256_file(up / "package.json"),
            "pnpm_lock_sha256": sha256_file(up / "pnpm-lock.yaml") if (up / "pnpm-lock.yaml").is_file() else None,
            "direct_dependencies": direct,
            "direct_dependency_count": len(direct),
            "engines": pkg.get("engines"),
            "node_version": node_version,
            "environment": {
                "network": "unshare -rn (no network namespace routes) when run as documented",
                "api_keys": "none",
                "home_isolated": True,
                "child_caches_in_probe_temp": ["HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                               "XDG_CACHE_HOME", "npm_config_cache", "COREPACK_HOME",
                                               "ALOOK_SELF_HOSTED_DIR"],
                "isolated_home_files_written": iso_writes,
                **loop,
            },
            "startup": startup,
            "account": record.get("signup"),
            "pairing": pair,
            "machine": machine,
            "server": server,
            "channels": channels,
            "bot": bot,
            "message": message,
            "unauthenticated_servers_status": record.get("unauthenticated_servers_status"),
            "shutdown": shutdown,
            "filesystem": {"watched": ["$HOME", "$CWD"],
                           "changed": [watched_label(c, home, cwd) for c in changed]},
            "install_footprint": footprint,
            "checks": checks,
            "checks_passed": sum(1 for v in checks.values() if v),
            "checks_total": len(checks),
        }
        results = scrub(results, hosts)
        text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
        low = text.lower()
        if "/" + "home/" in text or td_s in text or str(up) in text or any(h.lower() in low for h in hosts):
            print("refusing to write results containing a private path or hostname", file=sys.stderr)
            return 1
    Path(args.out).write_text(text, encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

