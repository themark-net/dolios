#!/usr/bin/env python3
"""Keyless offline trial of agent-custody (Entry 204).

agent-custody is a TypeScript gateway (MCP stdio) that checks each tool call
against a Cedar or Rego policy under a signed, time-limited grant and writes a
signed receipt for every allowed and denied call into a Merkle transparency
log. This probe runs, from the pinned checkout:

  1. the upstream refund demo (packages/receipts/scripts/demo.ts): a support
     agent's calls go through a real gateway to a stand-in Stripe server. One
     refund is executed and three calls are refused. The demo verifies the
     receipts, and a receipt edited afterwards must fail;
  2. an independent re-verification of the demo artifacts with the built CLI
     (dist/cli.js verify), including the tampered receipt, a receipt whose
     amount the probe edits itself, and a receipt checked against the wrong
     issuer key;
  3. a decode of each gateway receipt: tool, arguments, policy decision,
     execution status, and whether the decision was observed by the gateway;
  4. the upstream vitest suite of packages/receipts, recorded as measured.

Inputs:
  --upstream  git checkout of https://github.com/svayatta/agent-custody at the
              card pin, with dependencies installed (bun install
              --frozen-lockfile --ignore-scripts) and built (bun run build, so
              packages/receipts/dist/cli.js exists).

Run offline, for example:

  unshare -rn sh -c 'ip link set lo up; exec "$@"' sh \
    env HOME=$DOLIOS_TMP/home XDG_CONFIG_HOME=$DOLIOS_TMP/xdg-config \
    XDG_DATA_HOME=$DOLIOS_TMP/xdg-data XDG_CACHE_HOME=$DOLIOS_TMP/xdg-cache \
    TMPDIR=$DOLIOS_TMP/tmp PYTHONDONTWRITEBYTECODE=1 \
    python3 eval/evals/agent-custody/probe.py --upstream $DOLIOS_TMP/src

The upstream suite binds 127.0.0.1, so loopback is brought up inside the
namespace when it is down. Every subprocess runs in its own session with an
explicit timeout; on timeout, and after it exits, its whole process group is
killed (never the probe's own group). HOME, XDG_*, TMPDIR, and the npm and bun
caches used by child processes point inside the probe's temporary directory.
The demo writes packages/receipts/demo-out in the checkout (gitignored); the
probe removes it afterwards if it was not there before.

Writes results.json beside this script unless --out is given. Exit 0 when the
pin matches and every check passed. Exit 1 when the pin matches but a check
failed (results are still written). Exit 2 when the upstream checkout is
missing, is not a git checkout, is not at the pin, its dependencies or build
are missing, or node is missing; nothing is written in that case.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "065a02fcc455f4217cd4d10792caf744c7a7b8e7"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000
TIMEOUT_S = 180
SUITE_TIMEOUT_S = 900
GIT_TIMEOUT_S = 60
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        proc = subprocess.run(["du", "-sb", str(path)], capture_output=True, text=True, timeout=GIT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    return int(proc.stdout.split()[0])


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

def watched_label(path: str, home: Path, cwd: Path) -> str:
    for label, base in (("$HOME", home), ("$CWD", cwd)):
        b = str(base)
        if path == b:
            return label
        if path.startswith(b + "/"):
            return label + path[len(b):]
    return "$OTHER"


def runtime_closure(up: Path) -> dict:
    """Production dependency closure of @agent-custody/receipts as installed in the checkout."""
    pkg_dir = up / "packages" / "receipts"
    roots = [pkg_dir / "node_modules", up / "node_modules"]

    def resolve(name: str, frm: Path) -> Path | None:
        cands = []
        p = frm
        while True:
            cands.append(p / "node_modules" / name)
            if p == up or p.parent == p:
                break
            p = p.parent
        cands += [r / name for r in roots]
        for c in cands:
            if (c / "package.json").is_file():
                return c.resolve()
        return None

    try:
        pk = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"packages": None, "bytes": None, "missing": None}
    seen: set[str] = set()
    missing: set[str] = set()
    stack = [(d, pkg_dir) for d in (pk.get("dependencies") or {})]
    while stack:
        name, frm = stack.pop()
        d = resolve(name, frm)
        if d is None:
            missing.add(name)
            continue
        if str(d) in seen:
            continue
        seen.add(str(d))
        try:
            m = json.loads((d / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        meta = m.get("peerDependenciesMeta") or {}
        deps = list(m.get("dependencies") or {}) + list(m.get("optionalDependencies") or {})
        deps += [x for x in (m.get("peerDependencies") or {}) if not (meta.get(x) or {}).get("optional")]
        stack += [(x, d) for x in deps]
    total = 0
    for d in seen:
        for root, dirs, files in os.walk(d):
            dirs[:] = [x for x in dirs if x != "node_modules"]
            for f in files:
                try:
                    total += os.lstat(os.path.join(root, f)).st_size
                except OSError:
                    pass
    return {"packages": len(seen), "bytes": total, "missing": sorted(missing)}


def decode_receipt(path: Path) -> dict:
    try:
        bundle = json.loads(path.read_text(encoding="utf-8"))
        env = bundle["envelope"]
        stmt = json.loads(base64.b64decode(env["payload"]))
        pr = stmt.get("predicate", {})
    except (OSError, ValueError, KeyError, TypeError):
        return {"decoded": False}
    req = pr.get("request") or {}
    pol = pr.get("policy") or {}
    ex = pr.get("execution") or {}
    tool = pr.get("tool") or {}
    issuer = pr.get("issuer") or {}
    return {
        "decoded": True,
        "tool": tool.get("name"),
        "args": req.get("args"),
        "policy_decision": pol.get("decision"),
        "policy_errors": pol.get("errors"),
        "execution_status": ex.get("status"),
        "execution_reason": ex.get("reason"),
        "decision_provenance": pol.get("provenance"),
        "execution_provenance": ex.get("provenance"),
        "issuer_kind": issuer.get("kind"),
        "has_delegation": "delegation" in pr,
    }


def parse_demo(text: str) -> dict:
    clean = ANSI_RE.sub("", text)
    executed = re.findall(r"^\s*EXECUTED\s+(.*)$", clean, re.M)
    denied = re.findall(r"^\s*DENIED\s+(.*)$", clean, re.M)
    results = re.findall(r"^RESULT:\s+(NOT VERIFIED|VERIFIED)\s*$", clean, re.M)
    tools = None
    m = re.search(r"^tools visible to the agent:\s*(.*)$", clean, re.M)
    if m:
        tools = [t.strip() for t in m.group(1).split(",") if t.strip()]
    return {"executed": executed, "denied": denied, "verify_results": results, "tools_visible": tools}


def parse_vitest(text: str) -> dict:
    clean = ANSI_RE.sub("", text)
    out: dict = {"test_files": None, "tests": None, "passed": None, "failed": None, "skipped": None}
    m = re.search(r"^\s*Test Files\s+(.*?)\s*\((\d+)\)\s*$", clean, re.M)
    if m:
        out["test_files"] = int(m.group(2))
    m = re.search(r"^\s*Tests\s+(.*?)\s*\((\d+)\)\s*$", clean, re.M)
    if m:
        body = m.group(1)
        out["tests"] = int(m.group(2))
        for key, word in (("passed", "passed"), ("failed", "failed"), ("skipped", "skipped")):
            mm = re.search(r"(\d+)\s+" + word, body)
            out[key] = int(mm.group(1)) if mm else 0
    return out


def upstream_suite_passed(exit_code, suite: dict) -> bool:
    """The upstream suite passes only when it ran at least one test and every test passed."""
    tests, passed, failed = suite.get("tests"), suite.get("passed"), suite.get("failed")
    return (exit_code == 0 and tests is not None and tests > 0 and passed == tests
            and (failed is None or failed == 0))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    ap.add_argument("--skip-suite", action="store_true", help="do not run the upstream vitest suite")
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    pkg_dir = up / "packages" / "receipts"
    demo_script = pkg_dir / "scripts" / "demo.ts"
    cli = pkg_dir / "dist" / "cli.js"
    if not (up / "package.json").is_file() or not demo_script.is_file():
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
    tsx = pkg_dir / "node_modules" / ".bin" / "tsx"
    cedar = pkg_dir / "node_modules" / "@cedar-policy" / "cedar-wasm" / "package.json"
    if not tsx.exists() or not cedar.is_file():
        print("upstream dependencies missing: run bun install --frozen-lockfile --ignore-scripts in the checkout",
              file=sys.stderr)
        return 2
    if not cli.is_file():
        print("upstream build missing: run bun run build in the checkout", file=sys.stderr)
        return 2
    node = shutil.which("node")
    if not node:
        print("node missing", file=sys.stderr)
        return 2

    status = git(up, "status", "--porcelain", "--untracked-files=no")
    root_pkg = json.loads((up / "package.json").read_text(encoding="utf-8"))
    pkg = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
    license_text = (up / "LICENSE").read_text(encoding="utf-8", errors="replace") if (up / "LICENSE").is_file() else ""
    pkg_license_same = ((pkg_dir / "LICENSE").is_file()
                        and sha256_file(pkg_dir / "LICENSE") == sha256_file(up / "LICENSE"))

    home = Path(os.environ.get("HOME", tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    tmpdir = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    loop = ensure_loopback()

    checks: dict[str, bool] = {}
    checks["pin_matches"] = head == PIN
    checks["upstream_tracked_clean_before"] = status.returncode == 0 and not status.stdout.strip()
    checks["license_apache_2_0"] = ("Apache License" in license_text and "Version 2.0, January 2004" in license_text
                                    and pkg.get("license") == "Apache-2.0" and root_pkg.get("license") == "Apache-2.0"
                                    and pkg_license_same)
    checks["version_0_16_8"] = pkg.get("version") == "0.16.8"
    direct = sorted((pkg.get("dependencies") or {}).keys())
    checks["four_direct_dependencies"] = direct == ["@cedar-policy/cedar-wasm", "@modelcontextprotocol/sdk",
                                                    "@open-policy-agent/opa-wasm", "zod"]

    demo_out = pkg_dir / "demo-out"
    demo_out_existed = demo_out.exists()

    with tempfile.TemporaryDirectory(prefix="acu-", dir=str(tmpdir) if tmpdir.is_dir() else None) as td_s:
        td = Path(td_s).resolve()
        env = dict(os.environ)
        iso_home = td / "home"
        for d in (iso_home, td / "tmp", td / "xdg-config", td / "xdg-data", td / "xdg-cache", td / "npm-cache",
                  td / "bun-cache"):
            d.mkdir(parents=True, exist_ok=True)
        env.update({
            "HOME": str(iso_home),
            "TMPDIR": str(td / "tmp"),
            "XDG_CONFIG_HOME": str(td / "xdg-config"),
            "XDG_DATA_HOME": str(td / "xdg-data"),
            "XDG_CACHE_HOME": str(td / "xdg-cache"),
            "npm_config_cache": str(td / "npm-cache"),
            "BUN_INSTALL_CACHE_DIR": str(td / "bun-cache"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "NO_COLOR": "1",
        })
        node_version = run([node, "--version"], td, env, timeout=GIT_TIMEOUT_S)["stdout"].strip()
        before = snapshot([home, cwd], skip=[td])
        if demo_out.exists():
            shutil.rmtree(demo_out, ignore_errors=True)

        # 1. Upstream refund demo, run from packages/receipts (it resolves tsx and src/cli.ts from there).
        demo = run([node, "--import", "tsx", "scripts/demo.ts"], pkg_dir, env)
        parsed = parse_demo(demo["stdout"])
        receipts_dir = demo_out / "receipts"
        receipt_files = sorted(receipts_dir.glob("*.json")) if receipts_dir.is_dir() else []
        sdk_dir = demo_out / "sdk-receipts"
        sdk_files = sorted(sdk_dir.glob("*.json")) if sdk_dir.is_dir() else []
        decoded = [decode_receipt(p) for p in receipt_files]
        sdk_decoded = [decode_receipt(p) for p in sdk_files]

        executed_lines = parsed["executed"]
        denied_lines = parsed["denied"]
        checks["demo_exit_0"] = demo["exit_code"] == 0 and not demo["timed_out"]
        checks["demo_tools_visible_are_granted_scopes"] = parsed["tools_visible"] == ["customer.lookup", "stripe.refund"]
        checks["demo_gateway_refund_executed_and_sdk_refund_executed"] = (
            len(executed_lines) == 2 and all('"amount":50000' in l and '"status":"succeeded"' in l
                                             for l in executed_lines))
        checks["demo_three_gateway_calls_and_one_sdk_call_denied"] = (
            len(denied_lines) == 4
            and sum(1 for l in denied_lines if "no permit policy matched" in l) == 3
            and sum(1 for l in denied_lines if "not in the delegation scopes" in l) == 1)
        vr = parsed["verify_results"]
        checks["demo_receipts_verify_and_tampered_fails"] = (
            len(vr) == 7 and vr.count("VERIFIED") == 6 and vr[4] == "NOT VERIFIED")
        checks["demo_wrote_four_gateway_receipts"] = len(receipt_files) == 4
        log_lines = 0
        if (demo_out / "log.jsonl").is_file():
            log_lines = sum(1 for l in (demo_out / "log.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())
        checks["transparency_log_has_four_leaves"] = log_lines == 4

        # 3. Decoded gateway receipts.
        def find(tool, pred):
            return [d for d in decoded if d.get("tool") == tool and pred(d)]

        allowed = find("stripe.refund", lambda d: d.get("execution_status") == "executed")
        over = find("stripe.refund", lambda d: (d.get("args") or {}).get("amount") == 500000)
        unver = find("stripe.refund", lambda d: (d.get("args") or {}).get("customer_id") == "cust_999")
        payout = find("stripe.payout", lambda d: True)
        checks["receipt_allowed_refund_observed_allow"] = (
            len(allowed) == 1 and (allowed[0].get("args") or {}).get("amount") == 50000
            and allowed[0].get("policy_decision") == "allow" and allowed[0].get("issuer_kind") == "gateway"
            and allowed[0].get("decision_provenance") == "observed" and allowed[0].get("has_delegation") is True)
        checks["receipt_over_limit_refund_denied"] = (
            len(over) == 1 and over[0].get("policy_decision") == "deny"
            and over[0].get("execution_status") == "denied")
        checks["receipt_unverified_customer_refund_denied"] = (
            len(unver) == 1 and unver[0].get("policy_decision") == "deny"
            and unver[0].get("execution_status") == "denied")
        checks["receipt_out_of_scope_payout_denied"] = (
            len(payout) == 1 and payout[0].get("policy_decision") == "deny"
            and "not in the delegation scopes" in (payout[0].get("execution_reason") or ""))
        sdk_exec = [d for d in sdk_decoded if d.get("execution_status") == "executed"]
        sdk_deny = [d for d in sdk_decoded if d.get("execution_status") == "denied"]
        checks["sdk_receipts_are_self_reported"] = (
            len(sdk_decoded) == 2 and len(sdk_exec) == 1 and len(sdk_deny) == 1
            and all(d.get("issuer_kind") == "sdk" and d.get("decision_provenance") == "claimed" for d in sdk_decoded))

        # 2. Independent CLI verification, with artifacts copied into the probe temp dir.
        art = td / "artifacts"
        cli_results: dict = {}
        if demo_out.is_dir():
            shutil.copytree(demo_out, art)
        gw_pub = art / "keys" / "gateway.pub"
        pr_pub = art / "keys" / "principal.pub"
        app_pub = art / "keys" / "app.pub"
        log = art / "log.jsonl"

        def verify(bundle: Path, issuer: Path, principal: Path | None = pr_pub, logfile: Path | None = log) -> dict:
            cmd = [node, str(cli), "verify", str(bundle), "--issuer-key", str(issuer)]
            if principal is not None:
                cmd += ["--principal-key", str(principal)]
            if logfile is not None:
                cmd += ["--log", str(logfile)]
            r = run(cmd, td, env, timeout=GIT_TIMEOUT_S)
            res = re.findall(r"^RESULT:\s+(NOT VERIFIED|VERIFIED)\s*$", ANSI_RE.sub("", r["stdout"]), re.M)
            return {"exit_code": r["exit_code"], "result": res[0] if res else None}

        gw_verify = []
        for p in sorted((art / "receipts").glob("*.json")) if (art / "receipts").is_dir() else []:
            v = verify(p, gw_pub)
            d = decode_receipt(p)
            v["tool"] = d.get("tool")
            v["execution_status"] = d.get("execution_status")
            gw_verify.append(v)
        cli_results["gateway_receipts"] = gw_verify
        checks["cli_verifies_all_gateway_receipts"] = (
            len(gw_verify) == 4 and all(v["exit_code"] == 0 and v["result"] == "VERIFIED" for v in gw_verify))

        tampered = verify(art / "tampered.json", gw_pub) if (art / "tampered.json").is_file() else {"exit_code": None, "result": None}
        cli_results["upstream_tampered_receipt"] = tampered
        checks["cli_rejects_upstream_tampered_receipt"] = tampered["exit_code"] not in (0, None) and tampered["result"] == "NOT VERIFIED"

        # The probe edits the allowed receipt itself: change the refund amount inside the signed payload.
        edited_result: dict = {"exit_code": None, "result": None, "edited": False}
        present = sorted((art / "receipts").glob("*.json")) if (art / "receipts").is_dir() else []
        allowed_files = [p for p in present if decode_receipt(p).get("execution_status") == "executed"]
        if allowed_files:
            bundle = json.loads(allowed_files[0].read_text(encoding="utf-8"))
            stmt = json.loads(base64.b64decode(bundle["envelope"]["payload"]))
            stmt["predicate"]["request"]["args"]["amount"] = 1
            bundle["envelope"]["payload"] = base64.b64encode(
                json.dumps(stmt, separators=(",", ":")).encode("utf-8")).decode("ascii")
            edited = td / "probe-edited.json"
            edited.write_text(json.dumps(bundle), encoding="utf-8")
            edited_result = verify(edited, gw_pub)
            edited_result["edited"] = True
        cli_results["probe_edited_allowed_receipt"] = edited_result
        checks["cli_rejects_probe_edited_receipt"] = (
            edited_result.get("edited") is True and edited_result["exit_code"] not in (0, None)
            and edited_result["result"] == "NOT VERIFIED")

        wrong_key = verify(allowed_files[0], app_pub) if allowed_files and app_pub.is_file() else {"exit_code": None, "result": None}
        cli_results["allowed_receipt_with_wrong_issuer_key"] = wrong_key
        checks["cli_rejects_receipt_under_wrong_issuer_key"] = (
            wrong_key["exit_code"] not in (0, None) and wrong_key["result"] == "NOT VERIFIED")

        sdk_verify = []
        for p in sorted((art / "sdk-receipts").glob("*.json")) if (art / "sdk-receipts").is_dir() else []:
            sdk_verify.append(verify(p, app_pub, principal=None, logfile=art / "sdk-log.jsonl"))
        cli_results["sdk_receipts"] = sdk_verify
        checks["cli_verifies_sdk_receipts"] = (
            len(sdk_verify) == 2 and all(v["exit_code"] == 0 and v["result"] == "VERIFIED" for v in sdk_verify))

        # 4. Upstream suite, recorded as measured.
        suite: dict = {"ran": False}
        if not args.skip_suite:
            vitest = pkg_dir / "node_modules" / ".bin" / "vitest"
            if vitest.exists():
                sr = run([str(vitest), "run"], pkg_dir, env, timeout=SUITE_TIMEOUT_S)
                suite = parse_vitest(sr["stdout"] + "\n" + sr["stderr"])
                suite.update({"ran": True, "exit_code": sr["exit_code"], "timed_out": sr["timed_out"],
                              "elapsed_ms": sr["elapsed_ms"],
                              "all_passed": upstream_suite_passed(sr["exit_code"], suite),
                              "opa_binary_on_path": shutil.which("opa") is not None})
                fails = sorted(set(re.findall(r"^\s*FAIL\s+(\S+)", ANSI_RE.sub("", sr["stdout"] + sr["stderr"]), re.M)))
                suite["failed_files"] = fails
        checks["upstream_suite_ran_tests"] = bool(suite.get("ran")) and (suite.get("tests") or 0) > 0

        if not demo_out_existed and demo_out.exists():
            shutil.rmtree(demo_out, ignore_errors=True)
        status_after = git(up, "status", "--porcelain", "--untracked-files=no")
        checks["upstream_tracked_clean_after"] = status_after.returncode == 0 and not status_after.stdout.strip()

        after = snapshot([home, cwd], skip=[td])
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        checks["watched_paths_unchanged"] = not changed

        closure = runtime_closure(up)
        dist_bytes = du_bytes(pkg_dir / "dist")
        runtime = (dist_bytes or 0) + (closure["bytes"] or 0)
        footprint = {
            "receipts_dist_bytes": dist_bytes,
            "production_dependency_closure_bytes": closure["bytes"],
            "production_dependency_closure_packages": closure["packages"],
            "production_dependency_closure_missing": closure["missing"],
            "runtime_dist_plus_production_dependencies_bytes": runtime,
            "runtime_over_50mb_bar": runtime > I2_COPY_BAR_BYTES,
            "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
            "bun_install_node_modules_bytes": du_bytes(up / "node_modules"),
            "checkout_bytes_with_git_and_node_modules": du_bytes(up),
        }
        checks["runtime_under_50mb_copy_bar"] = (dist_bytes is not None and closure["bytes"] is not None
                                                 and not closure["missing"] and runtime <= I2_COPY_BAR_BYTES)

        results = {
            "tool": "agent-custody",
            "entry": 204,
            "source_url": "https://github.com/svayatta/agent-custody",
            "pin": PIN,
            "upstream_head": head,
            "package": pkg.get("name"),
            "package_version": pkg.get("version"),
            "license": pkg.get("license"),
            "license_sha256": sha256_file(up / "LICENSE") if (up / "LICENSE").is_file() else None,
            "package_license_sha256": sha256_file(pkg_dir / "LICENSE") if (pkg_dir / "LICENSE").is_file() else None,
            "package_json_sha256": sha256_file(pkg_dir / "package.json"),
            "bun_lock_sha256": sha256_file(up / "bun.lock") if (up / "bun.lock").is_file() else None,
            "language": "TypeScript (Node.js >=22 or Bun), MCP stdio/HTTP gateway + CLI + SDK",
            "engines": pkg.get("engines"),
            "node_version": node_version,
            "direct_dependencies": direct,
            "environment": {
                "network": "unshare -rn (no network namespace routes) when run as documented",
                "api_keys": "none",
                "home_isolated": True,
                "child_caches_in_probe_temp": ["HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                               "XDG_CACHE_HOME", "npm_config_cache", "BUN_INSTALL_CACHE_DIR"],
                **loop,
            },
            "demo": {
                "exit_code": demo["exit_code"],
                "timed_out": demo["timed_out"],
                "elapsed_ms": demo["elapsed_ms"],
                "tools_visible": parsed["tools_visible"],
                "executed": executed_lines,
                "denied": denied_lines,
                "verify_results": vr,
                "gateway_receipts": len(receipt_files),
                "sdk_receipts": len(sdk_files),
                "log_leaves": log_lines,
            },
            "gateway_receipts_decoded": decoded,
            "sdk_receipts_decoded": sdk_decoded,
            "cli_verify": cli_results,
            "upstream_suite": suite,
            "filesystem": {"watched": ["$HOME", "$CWD"],
                           "changed": [watched_label(c, home, cwd) for c in changed]},
            "install_footprint": footprint,
            "checks": checks,
            "checks_passed": sum(1 for v in checks.values() if v),
            "checks_total": len(checks),
        }
        text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
        if "/" + "home/" in text or td_s in text or str(up) in text:
            print("refusing to write results containing a private path", file=sys.stderr)
            return 1
    Path(args.out).write_text(text, encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
