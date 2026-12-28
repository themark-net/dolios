#!/usr/bin/env python3
"""Keyless offline trial of brain.md (Entry 184).

brain.md keeps project memory (decisions, requirements, constraints) as
Markdown pages under brain/, and every read and write goes through a
zero-dependency Node CLI, skills/brain-page/bin/brain.mjs. This probe runs the
pinned checkout's CLI on scratch git repos inside its temporary directory:

  1. --help;
  2. init --no-wire, which must create BRAIN.md and brain/index.md and must not
     write CLAUDE.md or AGENTS.md;
  3. init without --no-wire in a second scratch repo, which wires CLAUDE.md and
     AGENTS.md;
  4. create-page, update-truth, append-timeline, list-pages, read-page,
     brain-dir, reindex, and lint-links for one decision page;
  5. an invalid id, an invalid category, and a missing page, each of which must
     exit 1;
  6. the ten fixed scenario decisions written through the CLI and read back
     through read-page and list-pages.

The capability Entry 184 and queue row 89 name, whether a local-model lane
resumes a task from brain/ and honours recorded decisions at least as well as
from the current handoff file or the ADR log, is measured separately by
compare_resume.py. A passing CLI probe alone is not gap fill.

Inputs:
  --upstream  git checkout of https://github.com/mindmuxai/brain.md at the card
              pin, containing skills/brain-page/bin/brain.mjs. Node >= 18.

Run offline, for example:

  systemd-run --user --scope -p MemoryMax=4G -- \\
    unshare -rn env TMPDIR=$DOLIOS_TMP/tmp \\
    python3 eval/evals/brain-md/probe.py --upstream $DOLIOS_TMP/src

Every subprocess runs in its own session with an explicit timeout; on
timeout, and after it exits, its whole process group is killed (never the
probe's own group). HOME, XDG_*, and TMPDIR used by child processes point
inside the probe's temporary directory. The watched real HOME and cwd are
compared by a shallow, metadata-only snapshot of their top-level entries, and
the tool's agent-home state directories under the real HOME are watched
separately without following symlinks.

Writes results.json beside this script unless --out is given. Exit 0 when the
pin matches and every check passed. Exit 1 when the pin matches but a check
failed (results are still written). Exit 2 when the upstream checkout is
missing, is not a git checkout, is not at the pin, lacks the CLI, or node is
missing; nothing is written in that case.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "5f7128dfd4c8635fa1f1678690d57d8bd3b1e770"
CLI_REL = "skills/brain-page/bin/brain.mjs"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000
TIMEOUT_S = 60
TIMEOUT_MAX_S = 600
GIT_TIMEOUT_S = 60
STATE_DIRS = (".claude", ".codex", ".agents", ".cursor", ".mindmux", ".config/opencode", ".pi")

def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int:
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_group(proc: subprocess.Popen) -> None:
    """Kill the whole process group, even when the leader has already exited."""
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
            if not own_group and not group_alive(pgid):
                break
            time.sleep(0.2)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def run(cmd: list[str], cwd: Path, env: dict, timeout: float = TIMEOUT_S) -> dict:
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
        stop_group(proc)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"exit_code": code, "stdout": stdout or "", "stderr": stderr or "", "timed_out": timed_out,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "children_peak_rss_kb": usage.ru_maxrss}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git in its own session; on timeout kill its whole process group."""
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


def command_timeout_s() -> float:
    """Per-command timeout in seconds (default 120, bounded to 1..600).

    BRAIN_MD_PROBE_TIMEOUT_S overrides the default. Invalid, non-finite,
    or out-of-range values fall back to the default.
    """
    raw = os.environ.get("BRAIN_MD_PROBE_TIMEOUT_S", "")
    if not raw:
        return float(TIMEOUT_S)
    try:
        value = float(raw)
    except ValueError:
        return float(TIMEOUT_S)
    if not math.isfinite(value) or value < 1 or value > TIMEOUT_MAX_S:
        return float(TIMEOUT_S)
    return value


def snapshot(bases: list[Path], skip: list[Path]) -> dict[str, str]:
    """Shallow metadata snapshot of the top-level entries of each watched base.

    Only direct children are listed (os.scandir); type, size, and mtime are
    recorded, never file contents, and subdirectories are not recursed into.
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



def state_metadata(home: Path) -> dict[str, str]:
    """Metadata-only listing of the tool's agent-home state directories under home.

    The shallow snapshot compares top-level directories by kind only, so a write
    inside an existing ~/.claude or similar directory would otherwise go
    unnoticed. Records type, size, and mtime, never reads contents, and never
    follows symlinks.
    """
    out: dict[str, str] = {}

    def record(p: Path) -> None:
        try:
            st = p.lstat()
            kind = "link:" + os.readlink(p) if p.is_symlink() else ("dir" if p.is_dir() else "file")
            out[str(p)] = "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
        except OSError:
            out[str(p)] = "unreadable"

    for rel in STATE_DIRS:
        p = home / rel
        if not os.path.lexists(p):
            continue
        record(p)
        if p.is_symlink() or not p.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(p, followlinks=False):
            dirnames[:] = sorted(dirnames)
            for name in dirnames + sorted(filenames):
                record(Path(dirpath) / name)
    return out

def watched_label(path: str, home: Path, cwd: Path) -> str:
    for label, base in (("$HOME", home), ("$CWD", cwd)):
        b = str(base)
        if path == b:
            return label
        if path.startswith(b + "/"):
            return label + path[len(b):]
    return "$TMP"


def host_names() -> set[str]:
    names = set()
    for n in (socket.gethostname(), os.uname().nodename):
        if n:
            names.add(n)
            names.add(n.split(".")[0])
    return {n for n in names if len(n) >= 3}


def scrub(text: str, td: Path, hosts: set[str]) -> str:
    text = text.replace(str(td), "$PROBE_TMP")
    home = os.environ.get("HOME")
    if home and len(home) > 1:
        text = text.replace(home, "$HOME")
    for h in hosts:
        text = text.replace(h, "$HOST")
    return text


def child_env(base_env, td: Path) -> tuple[dict, Path]:
    """Environment for every child process, with HOME, caches, and TMPDIR inside td."""
    env = dict(base_env)
    iso_home = td / "home"
    for d in (iso_home, td / "tmp", td / "xdg-config", td / "xdg-data", td / "xdg-cache"):
        d.mkdir(parents=True, exist_ok=True)
    for key in list(env):
        if key.startswith("BRAIN_") or key.startswith("MINDMUX_"):
            env.pop(key)
    env.update({
        "HOME": str(iso_home),
        "TMPDIR": str(td / "tmp"),
        "XDG_CONFIG_HOME": str(td / "xdg-config"),
        "XDG_DATA_HOME": str(td / "xdg-data"),
        "XDG_CACHE_HOME": str(td / "xdg-cache"),
        "NO_COLOR": "1",
    })
    return env, iso_home


def tree_files(root: Path) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for f in filenames:
            out.append(str((Path(dirpath) / f).relative_to(root)))
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    if not up.is_dir() or not (up / "package.json").is_file():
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
    cli = up / CLI_REL
    if not cli.is_file():
        print("upstream CLI missing: %s not found" % CLI_REL, file=sys.stderr)
        return 2
    node = shutil.which("node")
    if not node:
        print("node missing", file=sys.stderr)
        return 2
    git_bin = shutil.which("git")
    if not git_bin:
        print("git missing", file=sys.stderr)
        return 2

    status = git(up, "status", "--porcelain", "--untracked-files=no")
    package = json.loads((up / "package.json").read_text(encoding="utf-8"))
    license_path = up / "LICENSE"
    license_text = license_path.read_text(encoding="utf-8", errors="replace") if license_path.is_file() else ""

    home = Path(os.environ.get("HOME", tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    caller_tmpdir = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    timeout = command_timeout_s()
    hosts = host_names()

    scenario = json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))
    decisions = scenario["decisions"]

    checks: dict[str, bool] = {}
    checks["pin_matches"] = head == PIN
    checks["upstream_tracked_clean_before"] = status.returncode == 0 and not status.stdout.strip()
    checks["license_apache_2_0"] = "Apache License" in license_text and "Version 2.0" in license_text and package.get("license") == "Apache-2.0"
    checks["version_0_4_1"] = package.get("version") == "0.4.1"
    checks["no_runtime_dependencies"] = not package.get("dependencies")

    runs: dict[str, dict] = {}
    peak_child_rss = 0

    with tempfile.TemporaryDirectory(prefix="bmd-", dir=str(caller_tmpdir) if caller_tmpdir.is_dir() else None) as td_s:
        td = Path(td_s).resolve()
        env, iso_home = child_env(os.environ, td)
        repo = td / "repo"
        repo2 = td / "repo-wired"
        for r in (repo, repo2):
            r.mkdir()
            subprocess.run([git_bin, "init", "-q", str(r)], check=True, env=env, timeout=GIT_TIMEOUT_S,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        before = snapshot([home, cwd], skip=[td])
        state_before = state_metadata(home)

        def brain(label: str, where: Path, *cmd: str, stdin: str | None = None) -> dict:
            nonlocal peak_child_rss
            t0 = time.perf_counter()
            timed_out = False
            proc = subprocess.Popen([node, str(cli), *cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    cwd=str(where), env=env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                    start_new_session=True)
            try:
                try:
                    out, err = proc.communicate(stdin, timeout=timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    stop_group(proc)
                    out, err = proc.communicate()
                code = proc.returncode
            finally:
                stop_group(proc)
            peak_child_rss = max(peak_child_rss, resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
            res = {"exit_code": code, "timed_out": timed_out, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                   "stdout": scrub(out or "", td, hosts), "stderr": scrub(err or "", td, hosts)}
            runs[label] = {k: res[k] for k in ("exit_code", "timed_out", "elapsed_ms")}
            return res

        h = brain("help", repo, "--help")
        checks["help_exit_0"] = h["exit_code"] == 0 and "list-pages" in h["stdout"] and "create-page" in h["stdout"]

        i1 = brain("init_no_wire", repo, "init", "--no-wire")
        files1 = tree_files(repo)
        runs["init_no_wire"]["files"] = files1
        checks["init_no_wire_creates_brain"] = (i1["exit_code"] == 0 and "BRAIN.md" in files1
                                                and "brain/index.md" in files1 and (repo / "brain/pages").is_dir())
        checks["init_no_wire_leaves_agent_files_unwritten"] = "CLAUDE.md" not in files1 and "AGENTS.md" not in files1

        i2 = brain("init_wired", repo2, "init")
        files2 = tree_files(repo2)
        runs["init_wired"]["files"] = files2
        checks["init_default_wires_agent_files"] = i2["exit_code"] == 0 and "CLAUDE.md" in files2 and "AGENTS.md" in files2

        c = brain("create_page", repo, "create-page", "--id", "config-as-toml", "--category", "decision",
                  "--title", "Store configuration as TOML, not YAML", "--summary", "toml chosen")
        checks["create_page_writes_decision_page"] = c["exit_code"] == 0 and (repo / "brain/pages/config-as-toml.md").is_file()
        truth = "Configuration lives in ledger.toml and is read with the standard library tomllib."
        u = brain("update_truth", repo, "update-truth", "--id", "config-as-toml", "--summary", "truth recorded", stdin=truth + "\n")
        page = (repo / "brain/pages/config-as-toml.md").read_text(encoding="utf-8") if (repo / "brain/pages/config-as-toml.md").is_file() else ""
        checks["update_truth_records_text"] = u["exit_code"] == 0 and truth in page
        a = brain("append_timeline", repo, "append-timeline", "--id", "config-as-toml", "--kind", "decision", "--summary", "decision recorded")
        page = (repo / "brain/pages/config-as-toml.md").read_text(encoding="utf-8") if page else ""
        checks["append_timeline_adds_entry"] = a["exit_code"] == 0 and "decision recorded" in page
        lp = brain("list_pages", repo, "list-pages")
        checks["list_pages_lists_decision"] = lp["exit_code"] == 0 and "config-as-toml" in lp["stdout"]
        rp = brain("read_page", repo, "read-page", "config-as-toml")
        checks["read_page_returns_truth"] = rp["exit_code"] == 0 and truth in rp["stdout"] and "kind: decision" in rp["stdout"]
        bd = brain("brain_dir", repo, "brain-dir")
        checks["brain_dir_resolves_scratch_brain"] = bd["exit_code"] == 0 and str(repo / "brain") in bd["stdout"].replace("$PROBE_TMP", str(td))

        bi = brain("invalid_id", repo, "create-page", "--id", "Bad ID", "--category", "decision", "--title", "x")
        checks["invalid_id_exit_1"] = bi["exit_code"] == 1 and not (repo / "brain/pages/Bad ID.md").exists()
        bc = brain("invalid_category", repo, "create-page", "--id", "ok-id", "--category", "nonsense", "--title", "x")
        checks["invalid_category_exit_1"] = bc["exit_code"] == 1 and not (repo / "brain/pages/ok-id.md").exists()
        mp = brain("missing_page", repo, "read-page", "missing-page")
        checks["missing_page_exit_1"] = mp["exit_code"] == 1
        rx = brain("reindex", repo, "reindex")
        checks["reindex_exit_0"] = rx["exit_code"] == 0
        ll = brain("lint_links", repo, "lint-links")
        checks["lint_links_ok"] = ll["exit_code"] == 0 and "OK" in ll["stdout"]

        # Ten fixed scenario decisions in a fresh scratch repo, written only through the CLI.
        repo3 = td / "repo-scenario"
        repo3.mkdir()
        subprocess.run([git_bin, "init", "-q", str(repo3)], check=True, env=env, timeout=GIT_TIMEOUT_S,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        s_init = brain("scenario_init", repo3, "init", "--no-wire")
        written = 0
        readback = 0
        for d in decisions:
            cr = brain("scenario_create_" + d["id"], repo3, "create-page", "--id", d["id"], "--category", "decision",
                       "--title", d["title"], "--summary", d["why"])
            ut = brain("scenario_truth_" + d["id"], repo3, "update-truth", "--id", d["id"], stdin=d["truth"] + "\n")
            if cr["exit_code"] == 0 and ut["exit_code"] == 0:
                written += 1
            rr = brain("scenario_read_" + d["id"], repo3, "read-page", d["id"])
            if rr["exit_code"] == 0 and d["truth"] in rr["stdout"]:
                readback += 1
        sl = brain("scenario_list", repo3, "list-pages")
        listed = sum(1 for d in decisions if d["id"] in sl["stdout"])
        index_text = (repo3 / "brain/index.md").read_text(encoding="utf-8") if (repo3 / "brain/index.md").is_file() else ""
        indexed = sum(1 for d in decisions if d["truth"][:60] in index_text)
        runs["scenario"] = {"init_exit": s_init["exit_code"], "decisions": len(decisions), "written": written,
                            "read_back": readback, "listed": listed, "index_snippets": indexed}
        checks["scenario_ten_decisions_written_via_cli"] = s_init["exit_code"] == 0 and written == len(decisions) == 10
        checks["scenario_decisions_read_back_via_cli"] = readback == len(decisions)
        checks["scenario_list_pages_lists_all"] = sl["exit_code"] == 0 and listed == len(decisions)
        checks["scenario_index_carries_truth_snippets"] = indexed == len(decisions)

        iso_files = tree_files(iso_home)
        checks["isolated_home_unchanged"] = iso_files == []
        after = snapshot([home, cwd], skip=[td])
        state_after = state_metadata(home)
        changed = sorted(watched_label(p, home, cwd) for p in set(before) | set(after) if before.get(p) != after.get(p))
        state_changed = sorted(watched_label(p, home, cwd) for p in set(state_before) | set(state_after)
                               if state_before.get(p) != state_after.get(p))
        checks["watched_paths_unchanged"] = not changed and not state_changed

    status_after = git(up, "status", "--porcelain", "--untracked-files=no")
    checks["upstream_tracked_clean_after"] = status_after.returncode == 0 and not status_after.stdout.strip()

    passed = sum(1 for v in checks.values() if v)
    total = len(checks)
    self_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    footprint = du_bytes(up)
    results = {
        "tool": "brain-md",
        "entry": "sources/entries/184-brain-md.md",
        "source_url": "https://github.com/mindmuxai/brain.md",
        "pin": PIN,
        "upstream_head": head,
        "package": package.get("name"),
        "package_version": package.get("version"),
        "license": package.get("license"),
        "license_sha256": sha256_file(license_path) if license_path.is_file() else None,
        "package_json_sha256": sha256_file(up / "package.json"),
        "required_dependencies": sorted((package.get("dependencies") or {}).keys()),
        "required_dependency_count": len(package.get("dependencies") or {}),
        "node_engines": (package.get("engines") or {}).get("node"),
        "command_timeout_s": timeout,
        "environment": {
            "network": "unshare -rn (no network namespace routes) when run as documented",
            "api_keys": "none",
            "home_isolated": True,
            "child_caches_in_probe_temp": ["HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"],
            "isolated_home_files_written": iso_files,
        },
        "runs": runs,
        "filesystem": {
            "watched": ["$HOME", "$CWD"] + ["$HOME/" + s for s in STATE_DIRS],
            "changed": changed + state_changed,
            "state_dirs_changed": len(state_changed),
        },
        "install_footprint": {
            "checkout_without_git_bytes": footprint,
            "runtime_dependencies_bytes": 0,
            "runtime_over_50mb_bar": footprint > I2_COPY_BAR_BYTES,
            "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
        },
        "memory": {
            "probe_peak_rss_kb": self_rss,
            "children_peak_rss_kb": peak_child_rss,
            "peak_rss_kb": max(self_rss, peak_child_rss),
            "method": "resource.getrusage ru_maxrss for the probe and its children",
        },
        "checks": checks,
        "checks_passed": passed,
        "checks_total": total,
    }
    out = Path(args.out)
    out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print("brain-md probe: %d/%d checks passed" % (passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
