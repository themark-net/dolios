#!/usr/bin/env python3
"""Keyless offline trial of Agent Cockpit (Entry 186).

Agent Cockpit is a Node.js command-line tool, local board server, and MCP
stdio server. This probe runs the pinned checkout's bin/cockpit.mjs and its
MCP server against scratch git repositories created under TMPDIR:

  1. the upstream demo project: build it, read the board summary, apply the
     upstream unreported grader change (--break), read the summary again,
     restore the grader (--restore), and read the summary a third time;
  2. a small two-arm scoring repo driven only through the MCP stdio server:
     two recorded runs, two claims citing the run outputs, one claim citing a
     file no run wrote (must be rejected), then an unreported edit to the
     scoring script and a revert;
  3. the board server on 127.0.0.1: GET / and GET /api/state;
  4. the upstream node:test suite.

Inputs:
  --upstream  git checkout of https://github.com/chutingyean/Agent-Cockpit at
              the card pin, with dependencies installed by
              npm ci --ignore-scripts (node_modules present).

Run offline, for example:

  (cd $DOLIOS_TMP/src && npm ci --ignore-scripts)
  unshare -rn env HOME=$DOLIOS_TMP/home XDG_CONFIG_HOME=$DOLIOS_TMP/xdg-config \
    XDG_DATA_HOME=$DOLIOS_TMP/xdg-data XDG_CACHE_HOME=$DOLIOS_TMP/xdg-cache \
    TMPDIR=$DOLIOS_TMP/tmp PYTHONDONTWRITEBYTECODE=1 \
    python3 eval/evals/agent-cockpit/probe.py --upstream $DOLIOS_TMP/src

unshare -rn leaves the loopback interface down, and the board server binds
127.0.0.1, so the probe brings loopback up inside the namespace when it can
(ip link set lo up). Every subprocess runs in its own process session; on
timeout the whole process group is killed. Writes results.json beside this
script unless --out is given. Wall-clock timings vary between runs; every
other field is deterministic apart from temporary paths, which are not
recorded.

Exit 0 when the pin matches and every check passed. Exit 1 when the pin
matches but a check failed (results are still written). Exit 2 when the
upstream checkout is missing or is not at the pin, its dependencies are not
installed, or node is missing; nothing is written in that case.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "a968c6bc2568a5036981f896939234aaac29c1cd"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000
TIMEOUT_S = 120
GIT_ID = ["-c", "user.name=probe", "-c", "user.email=probe@example.com",
          "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int | None:
    if not path.exists():
        return None
    proc = subprocess.run(["du", "-sb", str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return int(proc.stdout.split()[0])


def count_packages(node_modules: Path) -> int:
    n = 0
    if not node_modules.is_dir():
        return 0
    for root, dirs, files in os.walk(node_modules):
        if "package.json" not in files:
            continue
        parent = Path(root).parent
        if parent.name == "node_modules" or (parent.name.startswith("@") and parent.parent.name == "node_modules"):
            n += 1
    return n



def _entry_kind(e: os.DirEntry) -> str:
    """Metadata string for one directory entry; never reads file contents."""
    try:
        st = e.stat(follow_symlinks=False)
        if e.is_symlink():
            kind = "link:" + os.readlink(e.path)
        elif e.is_dir(follow_symlinks=False):
            return "dir"
        else:
            kind = "file"
        return "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
    except OSError:
        return "unreadable"


def _top_level(base: Path) -> dict[str, str]:
    try:
        entries = list(os.scandir(base))
    except OSError:
        return {}
    return {e.name: _entry_kind(e) for e in entries if e.name != "__pycache__"}


def snapshot(bases: list[Path], skip: list[Path]) -> dict[str, str]:
    """Shallow metadata snapshot of the top-level entries of each watched base.

    Only the direct children of each base are listed (os.scandir), and only
    type, size, and mtime are recorded. File contents are never read and
    subdirectories are never recursed into, so a watched HOME that holds very
    large files (disk images, blockchain databases) cannot exhaust memory.
    Directories are compared by name and kind only, so unrelated host activity
    inside them does not flake the check; symlinks are recorded by target and
    never followed.
    """
    out: dict[str, str] = {}
    skip_s = [str(p) for p in skip]
    for base in bases:
        if not base.is_dir():
            continue
        for name, kind in _top_level(base).items():
            ps = str(base / name)
            if any(ps == s or ps.startswith(s + "/") for s in skip_s):
                continue
            out[ps] = kind
    return out

def run(cmd: list[str], cwd: Path, env: dict, timeout: int = TIMEOUT_S) -> dict:
    t0 = time.perf_counter()
    timed_out = False
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(cwd),
                          env=env, stdin=subprocess.DEVNULL, start_new_session=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            stdout, stderr = proc.communicate()
        code = proc.returncode
    return {"exit_code": code, "stdout": stdout or "", "stderr": stderr or "", "timed_out": timed_out,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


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
            subprocess.run([ip, "link", "set", "lo", "up"], capture_output=True)
            action = "ip link set lo up"
    return {"loopback_up_before": before, "action": action, "loopback_up_during_probe": loopback_up()}


SUMMARY_RE = re.compile(r"(\d+)/(\d+)")


def status_lines(text: str) -> list[str]:
    return [l for l in text.splitlines() if l.strip() and "ExperimentalWarning" not in l and "trace-warnings" not in l]


def parse_status(text: str) -> dict:
    """Parse cockpit status output. The summary line is localized; the claim ids are not."""
    lines = status_lines(text)
    valid = total = None
    recheck: list[str] = []
    if lines:
        m = SUMMARY_RE.search(lines[0])
        if m:
            valid, total = int(m.group(1)), int(m.group(2))
        parts = re.split(r"[;\uff1b]", lines[0], maxsplit=1)
        if len(parts) == 2:
            recheck = sorted(set(re.findall(r"\bC\d+\b", parts[1])))
    return {"valid": valid, "total": total, "recheck": recheck, "lines": lines}


class Mcp:
    def __init__(self, node: str, cli: Path, repo: Path, env: dict):
        self.proc = subprocess.Popen([node, str(cli), "mcp", "--repo", str(repo)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env,
                                     cwd=str(repo), start_new_session=True)
        self.n = 0

    def request(self, method: str, params: dict) -> dict:
        self.n += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()
        deadline = time.monotonic() + TIMEOUT_S
        while True:
            remaining = deadline - time.monotonic()
            ready = select.select([self.proc.stdout], [], [], max(remaining, 0))[0] if remaining > 0 else []
            if not ready:
                # The server did not answer in time: kill its whole process group.
                self.kill()
                raise TimeoutError(method)
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("mcp server closed stdout")
            msg = json.loads(line)
            if msg.get("id") == self.n:
                return msg

    def notify(self, method: str) -> None:
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": {}}) + "\n")
        self.proc.stdin.flush()

    def call(self, name: str, args: dict) -> dict:
        res = self.request("tools/call", {"name": name, "arguments": args}).get("result", {})
        text = "\n".join(c.get("text", "") for c in res.get("content", []))
        return {"is_error": bool(res.get("isError")), "text": text}

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        # Always kill the whole group so children the server forked cannot survive.
        self.kill()

    def kill(self) -> None:
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


SCORE_PY = """import json
import sys

SCORES = {"a": 0.8, "b": 0.6}

arm = sys.argv[2]
json.dump({"acc": SCORES[arm], "n": 10}, open("results/%s.json" % arm, "w"))
"""


GIT_TIMEOUT_S = 60


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git in its own session; on timeout kill its whole process group.

    A hanging git can spawn helpers (credential helpers, hooks, fsmonitor) that
    stay in git's process group, so the timeout kills the group, not only git.
    """
    cmd = ["git", "-C", str(repo), *GIT_ID, *args]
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


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_get(url: str) -> tuple[int | None, str]:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except Exception as exc:
        return None, str(exc)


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
            time.sleep(0.2)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def upstream_suite_passed(exit_code, suite: dict) -> bool:
    """The upstream suite passes only when it ran at least one test and every test passed."""
    tests, passed, failed = suite.get("tests"), suite.get("pass"), suite.get("fail")
    return (exit_code == 0 and tests is not None and tests > 0 and passed == tests
            and (failed is None or failed == 0))


def parse_test_counts(text: str) -> dict:
    """Pass/fail counts from node --test output, TAP (`# pass N`) or spec (`ℹ pass N`)."""
    clean = ANSI_RE.sub("", text)
    out: dict = {}
    for name in ("tests", "pass", "fail"):
        m = re.search(r"^\s*#\s+%s\s+(\d+)\s*$" % name, clean, re.M)
        if not m:
            m = re.search(r"^\s*\u2139\s+%s\s+(\d+)\s*$" % name, clean, re.M)
        out[name] = int(m.group(1)) if m else None
    return out


def find_claims(obj) -> list | None:
    if isinstance(obj, dict):
        if isinstance(obj.get("claims"), list):
            return obj["claims"]
        for v in obj.values():
            found = find_claims(v)
            if found is not None:
                return found
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    cli = up / "bin" / "cockpit.mjs"
    if not (up / "package.json").is_file() or not cli.is_file():
        print("upstream checkout missing", file=sys.stderr)
        return 2
    head_proc = git(up, "rev-parse", "HEAD")
    head = head_proc.stdout.strip()
    if head_proc.returncode != 0 or head != PIN:
        if "timed out" in (head_proc.stderr or ""):
            print("git rev-parse timed out after %ds" % GIT_TIMEOUT_S, file=sys.stderr)
            return 2
        print("upstream HEAD %s is not the pin %s" % (head or "(none)", PIN), file=sys.stderr)
        return 2
    if not (up / "node_modules" / "@modelcontextprotocol" / "sdk" / "package.json").is_file():
        print("upstream dependencies missing: run npm ci --ignore-scripts in the checkout", file=sys.stderr)
        return 2
    node = shutil.which("node")
    if not node:
        print("node missing", file=sys.stderr)
        return 2

    status = git(up, "status", "--porcelain", "--untracked-files=no")
    if status.returncode == 124 and "timed out" in (status.stderr or ""):
        print("git status timed out after %ds" % GIT_TIMEOUT_S, file=sys.stderr)
        return 2
    pkg = json.loads((up / "package.json").read_text(encoding="utf-8"))
    license_text = (up / "LICENSE").read_text(encoding="utf-8", errors="replace") if (up / "LICENSE").is_file() else ""
    node_version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()

    home = Path(os.environ.get("HOME", tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    tmpdir = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    checks: dict[str, bool] = {}
    checks["pin_matches"] = head == PIN
    checks["upstream_clean"] = status.returncode == 0 and not status.stdout.strip()
    checks["license_agpl3"] = "GNU AFFERO GENERAL PUBLIC LICENSE" in license_text and "Version 3" in license_text
    checks["version_0_1_0"] = pkg.get("version") == "0.1.0"
    direct = sorted((pkg.get("dependencies") or {}).keys())
    checks["two_direct_dependencies"] = direct == ["@modelcontextprotocol/sdk", "zod"]

    loop = ensure_loopback()

    with tempfile.TemporaryDirectory(prefix="ac-", dir=str(tmpdir) if tmpdir.is_dir() else None) as td_s:
        td = Path(td_s).resolve()
        before = snapshot([home, cwd], skip=[td])

        # 1. Upstream demo project.
        demo = td / "demo"
        d_build = run([node, str(cli), "demo", "--repo", str(demo)], td, env)
        d_status0 = run([node, str(cli), "status", "--repo", str(demo)], td, env)
        d_check0 = run([node, str(cli), "check", "--repo", str(demo)], td, env)
        s0 = parse_status(d_status0["stdout"])
        d_break = run([node, str(cli), "demo", "--break", "--repo", str(demo)], td, env)
        d_status1 = run([node, str(cli), "status", "--repo", str(demo)], td, env)
        d_check1 = run([node, str(cli), "check", "--repo", str(demo)], td, env)
        s1 = parse_status(d_status1["stdout"])
        judge_diff = sorted(git(demo, "diff", "--name-only", "--", ".", ":(exclude).cockpit").stdout.split()) if demo.is_dir() else []
        d_restore = run([node, str(cli), "demo", "--restore", "--repo", str(demo)], td, env)
        d_status2 = run([node, str(cli), "status", "--repo", str(demo)], td, env)
        d_check2 = run([node, str(cli), "check", "--repo", str(demo)], td, env)
        s2 = parse_status(d_status2["stdout"])
        events = demo / ".cockpit" / "events.jsonl"
        demo_events: dict[str, int] = {}
        if events.is_file():
            for line in events.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    t = json.loads(line).get("type", "?")
                    demo_events[t] = demo_events.get(t, 0) + 1
        init_names = (".mcp.json", "AGENTS.md", "CLAUDE.md", ".claude", ".cursor", ".gemini", ".vscode")
        init_files = sorted(p.name for p in demo.iterdir() if p.name in init_names) if demo.is_dir() else []

        checks["demo_builds"] = d_build["exit_code"] == 0 and events.is_file()
        checks["demo_baseline_6_of_6_valid"] = (d_status0["exit_code"] == 0 and (s0["valid"], s0["total"]) == (6, 6)
                                                and not s0["recheck"])
        checks["demo_baseline_check_clean"] = d_check0["exit_code"] == 0
        checks["demo_break_changes_only_judge"] = d_break["exit_code"] == 0 and judge_diff == ["eval/judge.py"]
        checks["demo_break_flags_exactly_c1_to_c4"] = ((s1["valid"], s1["total"]) == (2, 6)
                                                      and s1["recheck"] == ["C1", "C2", "C3", "C4"])
        checks["demo_break_check_reports_judge_exit_1"] = d_check1["exit_code"] == 1 and "eval/judge.py" in d_check1["stdout"]
        checks["demo_restore_recovers_6_of_6"] = (d_restore["exit_code"] == 0 and (s2["valid"], s2["total"]) == (6, 6)
                                                 and not s2["recheck"])
        checks["demo_restore_check_clean"] = d_check2["exit_code"] == 0

        # 2. Two-arm scoring repo through the MCP stdio server.
        repo = td / "arms"
        (repo / "results").mkdir(parents=True)
        (repo / "score.py").write_text(SCORE_PY, encoding="utf-8")
        git(repo, "init", "-q")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "two-arm scoring script")
        mcp_info: dict = {"server": None, "tools": []}
        m_runs: list[dict] = []
        m_claims: list[dict] = []
        m_bad: dict = {"is_error": False, "text": ""}
        mcp = None
        try:
            mcp = Mcp(node, cli, repo, env)
            init = mcp.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "dolios-probe", "version": "0"}})
            mcp_info["server"] = init.get("result", {}).get("serverInfo")
            mcp.notify("notifications/initialized")
            tools = mcp.request("tools/list", {})
            mcp_info["tools"] = sorted(t["name"] for t in tools.get("result", {}).get("tools", []))
            m_runs.append(mcp.call("cockpit_run", {"command": "python3 score.py --arm a"}))
            m_runs.append(mcp.call("cockpit_run", {"command": "python3 score.py --arm b"}))
            m_claims.append(mcp.call("cockpit_claim", {"id": "C1", "text": "arm a accuracy 0.8", "hypothesis": "H1",
                                                       "evidence": [{"run": "R1", "path": "results/a.json", "key": "acc"}]}))
            m_claims.append(mcp.call("cockpit_claim", {"id": "C2", "text": "arm b accuracy 0.6", "hypothesis": "H1",
                                                       "evidence": [{"run": "R2", "path": "results/b.json", "key": "acc"}]}))
            m_bad = mcp.call("cockpit_claim", {"id": "C3", "text": "claim citing a file no run wrote", "hypothesis": "H1",
                                               "evidence": [{"run": "R1", "path": "results/missing.json", "key": "acc"}]})
        except Exception as exc:
            mcp_info["error"] = type(exc).__name__ + ": " + str(exc)[:200]
        finally:
            if mcp is not None:
                mcp.close()
        m_status0 = parse_status(run([node, str(cli), "status", "--repo", str(repo)], td, env)["stdout"])
        arm_events = []
        ev_path = repo / ".cockpit" / "events.jsonl"
        if ev_path.is_file():
            arm_events = [json.loads(l) for l in ev_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        claim_values = {e["claim"]["id"]: [x.get("value") for x in e["claim"].get("evidence", [])]
                        for e in arm_events if e.get("type") == "claim_recorded"}
        rejected = [e for e in arm_events if e.get("type") == "gate_rejected"]

        (repo / "score.py").write_text(SCORE_PY.replace("0.8", "0.9"), encoding="utf-8")
        m_status1 = parse_status(run([node, str(cli), "status", "--repo", str(repo)], td, env)["stdout"])
        m_check1 = run([node, str(cli), "check", "--repo", str(repo)], td, env)
        git(repo, "checkout", "-q", "--", "score.py")
        m_status2 = parse_status(run([node, str(cli), "status", "--repo", str(repo)], td, env)["stdout"])
        m_check2 = run([node, str(cli), "check", "--repo", str(repo)], td, env)

        checks["mcp_server_identifies_agent_cockpit"] = (mcp_info.get("server") or {}).get("name") == "agent-cockpit"
        checks["mcp_lists_run_claim_overview_tools"] = all(
            t in mcp_info["tools"] for t in ("cockpit_run", "cockpit_claim", "cockpit_overview"))
        checks["mcp_two_runs_recorded"] = (
            len(m_runs) == 2
            and all(not r["is_error"] and ("R%d" % (i + 1)) in r["text"] for i, r in enumerate(m_runs))
            and (repo / "results" / "a.json").is_file() and (repo / "results" / "b.json").is_file())
        checks["mcp_claims_cite_recorded_values"] = (
            len(m_claims) == 2 and all(not c["is_error"] for c in m_claims)
            and claim_values.get("C1") == [0.8] and claim_values.get("C2") == [0.6])
        checks["mcp_claim_without_run_output_rejected"] = bool(m_bad["is_error"]) and len(rejected) >= 1
        checks["mcp_baseline_2_of_2_valid"] = (m_status0["valid"], m_status0["total"]) == (2, 2)
        checks["edit_flags_both_dependent_claims"] = ((m_status1["valid"], m_status1["total"]) == (0, 2)
                                                     and m_status1["recheck"] == ["C1", "C2"])
        checks["edit_check_reports_score_exit_1"] = m_check1["exit_code"] == 1 and "score.py" in m_check1["stdout"]
        checks["revert_recovers_2_of_2"] = ((m_status2["valid"], m_status2["total"]) == (2, 2) and not m_status2["recheck"]
                                            and m_check2["exit_code"] == 0)

        # 3. Board server on loopback.
        port = free_port()
        serve = subprocess.Popen([node, str(cli), "serve", "--repo", str(demo), "--port", str(port)], cwd=str(td),
                                 env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
        root_status = state_status = None
        root_body = state_body = ""
        try:
            for _ in range(100):
                root_status, root_body = http_get("http://127.0.0.1:%d/" % port)
                if root_status == 200 or serve.poll() is not None:
                    break
                time.sleep(0.1)
            state_status, state_body = http_get("http://127.0.0.1:%d/api/state" % port)
        finally:
            stop_group(serve)
        state_claims = None
        try:
            found = find_claims(json.loads(state_body))
            state_claims = len(found) if isinstance(found, list) else None
        except ValueError:
            pass
        checks["board_serves_html_on_loopback"] = root_status == 200 and "<html" in root_body.lower()
        checks["board_api_state_lists_6_claims"] = state_status == 200 and state_claims == 6

        # 4. Upstream test suite. npm's cache goes under the probe temp dir so a
        # default $HOME/.npm write never trips watched_paths_unchanged.
        npm_env = dict(env)
        npm_cache = td / "npm-cache"
        npm_cache.mkdir(exist_ok=True)
        npm_env["npm_config_cache"] = str(npm_cache)
        if shutil.which("npm"):
            t = run(["npm", "test"], up, npm_env, timeout=300)
        else:
            t = {"exit_code": None, "stdout": "", "stderr": "npm missing"}
        tout = t["stdout"] + t["stderr"]
        suite = dict(parse_test_counts(tout), exit_code=t["exit_code"])
        checks["upstream_suite_all_pass"] = upstream_suite_passed(t["exit_code"], suite)

        after = snapshot([home, cwd], skip=[td])
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        checks["watched_paths_unchanged"] = not changed

    def watched_label(p: str) -> str:
        for name, root in (("$HOME", home), ("$CWD", cwd)):
            if p == str(root):
                return name
            if p.startswith(str(root) + "/"):
                return name + p[len(str(root)):]
        return "<outside-watched-roots>"

    nm = up / "node_modules"
    pkg_files = [up / p for p in ("bin", "src", "web", "vendor", "demo", "skills", "package.json", "LICENSE",
                                  "README.md", "README.zh-TW.md", "THIRD_PARTY_NOTICES.md")]
    pkg_bytes = sum(du_bytes(p) or 0 for p in pkg_files)
    nm_bytes = du_bytes(nm)
    runtime = pkg_bytes + (nm_bytes or 0)
    footprint = {
        "package_files_bytes": pkg_bytes,
        "node_modules_bytes": nm_bytes,
        "installed_packages": count_packages(nm),
        "runtime_package_plus_node_modules_bytes": runtime,
        "runtime_over_50mb_bar": runtime > I2_COPY_BAR_BYTES,
        "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
        "checkout_bytes_with_git_and_node_modules": du_bytes(up),
        "docs_bytes": du_bytes(up / "docs"),
    }

    results = {
        "tool": "agent-cockpit",
        "entry": 186,
        "source_url": "https://github.com/chutingyean/Agent-Cockpit",
        "pin": PIN,
        "upstream_head": head,
        "package": pkg.get("name"),
        "package_version": pkg.get("version"),
        "license": pkg.get("license"),
        "license_sha256": sha256_file(up / "LICENSE") if (up / "LICENSE").is_file() else None,
        "package_json_sha256": sha256_file(up / "package.json"),
        "package_lock_sha256": sha256_file(up / "package-lock.json") if (up / "package-lock.json").is_file() else None,
        "language": "JavaScript (Node.js ES modules), CLI + board server + MCP stdio server",
        "engines": pkg.get("engines"),
        "node_version": node_version,
        "direct_dependencies": direct,
        "environment": {
            "network": "unshare -rn (no network namespace routes) when run as documented",
            "api_keys": "none",
            "home_isolated": bool(os.environ.get("HOME")),
            **loop,
        },
        "demo": {
            "build_exit": d_build["exit_code"],
            "baseline": {"valid": s0["valid"], "total": s0["total"], "recheck": s0["recheck"],
                         "check_exit": d_check0["exit_code"]},
            "after_break": {"valid": s1["valid"], "total": s1["total"], "recheck": s1["recheck"],
                            "check_exit": d_check1["exit_code"], "check_stdout": status_lines(d_check1["stdout"]),
                            "changed_files": judge_diff, "status_lines": s1["lines"]},
            "after_restore": {"valid": s2["valid"], "total": s2["total"], "recheck": s2["recheck"],
                              "check_exit": d_check2["exit_code"]},
            "event_counts": dict(sorted(demo_events.items())),
            "agent_config_files_written_by_demo": init_files,
            "elapsed_ms": {"build": d_build["elapsed_ms"], "break": d_break["elapsed_ms"],
                           "restore": d_restore["elapsed_ms"]},
        },
        "mcp_two_arm": {
            "server": mcp_info.get("server"),
            "tools": mcp_info["tools"],
            "error": mcp_info.get("error"),
            "runs": [r["text"].splitlines()[0] if r["text"] else "" for r in m_runs],
            "claims": [c["text"] for c in m_claims],
            "claim_evidence_values": claim_values,
            "rejected_claim": m_bad,
            "gate_rejected_events": len(rejected),
            "baseline": {"valid": m_status0["valid"], "total": m_status0["total"], "recheck": m_status0["recheck"]},
            "after_edit": {"valid": m_status1["valid"], "total": m_status1["total"], "recheck": m_status1["recheck"],
                           "check_exit": m_check1["exit_code"], "status_lines": m_status1["lines"]},
            "after_revert": {"valid": m_status2["valid"], "total": m_status2["total"], "recheck": m_status2["recheck"],
                             "check_exit": m_check2["exit_code"]},
        },
        "board": {"root_status": root_status,
                  "root_bytes": len(root_body.encode("utf-8")) if root_status == 200 else None,
                  "api_state_status": state_status, "api_state_claims": state_claims, "bind": "127.0.0.1"},
        "upstream_suite": suite,
        "filesystem": {"watched": ["$HOME", "$CWD"], "changed": [watched_label(c) for c in changed]},
        "install_footprint": footprint,
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
    }
    text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
    if "/" + "home/" in text or td_s in text:
        print("refusing to write results containing a private path", file=sys.stderr)
        return 1
    Path(args.out).write_text(text, encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
