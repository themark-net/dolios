#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 232 (git-bolt). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_232.py

This smoke checks the pinned GitHub commit SHA via the commits API (or from
$GIT_BOLT_FETCH_BIN) and then exits 2. It does not clone the repo, does not install
or run the tool, and watches content hashes of ~/.git-bolt, ~/.config/git-bolt, ~/.cargo/bin/git-bolt, ~/.gitconfig and ~/.config/git
under the real HOME (fetch child gets a temp HOME).

Exit 1 = the metadata fetch ran and the commit does not match the pin.
Exit 2 = metadata matches and the tool was not installed, or the fetch cannot run here.

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/git-bolt/latest.json, else pipelines/smoke/git-bolt/latest.json.
"""
from __future__ import annotations

import json
import math
import os
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

from smoke import find_bin, pinned, run_isolated, timeout_reason, write

PIN_COMMIT = '6dc22d5b34e500a6d3821e24db41b8221881b15c'
PIN_REPO = 'servil-software-factory/git-bolt'
FETCH = r"""
import json, sys, urllib.request
url, want = sys.argv[1], sys.argv[2].lower()
req = urllib.request.Request(url, headers={"User-Agent": "dolios-xintake", "Accept": "application/vnd.github+json"})
try:
    with urllib.request.urlopen(req, timeout=float(sys.argv[3])) as resp:
        data = json.load(resp)
except Exception as exc:
    print(json.dumps({"error": str(exc)}))
    raise SystemExit(2)
sha = (data.get("sha") or "").lower()
msg = ((data.get("commit") or {}).get("message") or "").split("\n")[0][:120]
print(json.dumps({"sha": sha, "match": sha == want, "message": msg}))
"""
WATCHED = ('.git-bolt', '.config/git-bolt', '.cargo/bin/git-bolt', '.gitconfig', '.config/git')


def _limit() -> float:
    raw = os.environ.get("DOLIOS_XINTAKE_TIMEOUT", "").strip()
    if not raw:
        return 30.0
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("DOLIOS_XINTAKE_TIMEOUT is not a positive number") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError("DOLIOS_XINTAKE_TIMEOUT is not a positive number")
    return value


def _tree_sig(path: Path) -> str | None:
    """Content hash of a file or directory tree (None when absent). Big files hash size+mtime."""
    if not path.exists() and not path.is_symlink():
        return None
    h = hashlib.sha256()
    if path.is_file() or path.is_symlink():
        items = [path]
    else:
        items = sorted(p for p in path.rglob("*") if p.is_file() or p.is_symlink())
    for count, p in enumerate(items):
        if count >= 20000:
            h.update(b"truncated")
            break
        h.update(str(p.relative_to(path) if p != path else p.name).encode())
        try:
            st = p.lstat()
            if p.is_symlink():
                h.update(os.readlink(p).encode())
            elif st.st_size <= 1 << 20:
                h.update(p.read_bytes())
            else:
                h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
        except OSError as exc:
            h.update(f"err:{exc.errno}".encode())
    return h.hexdigest()


def _sig(home: Path) -> dict:
    return {rel: _tree_sig(home / rel) for rel in WATCHED}


def _fetch_cmd(commit: str, timeout: float):
    override = os.environ.get("GIT_BOLT_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"git-bolt metadata fetcher is not executable ({override})"
        return [override]
    url = f"https://api.github.com/repos/servil-software-factory/git-bolt/commits/{commit}"
    return [sys.executable, "-c", FETCH, url, commit, str(timeout)]


def body(rec: dict, home: str) -> int:
    commit = pinned(rec, "GIT_BOLT_COMMIT", PIN_COMMIT, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(commit, timeout)
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    rec["checks"]["local_bin"] = find_bin("GIT_BOLT_BIN", "git-bolt/bin/git-bolt", "git-bolt")
    before = _sig(Path(home))
    after = before
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-git-bolt-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("git-bolt metadata", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "git-bolt smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"git-bolt metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"git-bolt metadata JSON parse failed: {exc}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"git-bolt metadata error: {payload.get('error')}"
        return 2
    got = (payload.get("sha") or "").lower()
    rec["checks"]["sha"] = got
    rec["checks"]["message"] = payload.get("message")
    if got != commit:
        rec["reason"] = f"git-bolt commit mismatch: want {commit} got {got}"
        return 1
    if rec["checks"]["local_bin"]:
        rec["reason"] = f"git-bolt commit pin matched; binary found at {rec['checks']['local_bin']} but not run (catalog-only, not installed by Dolios)"
    else:
        rec["reason"] = "git-bolt commit pin matched; tool not installed (catalog-only)"
    return 2


def main() -> int:
    rec = {"tool": "git-bolt", "entry": 232, "checks": {}}
    home = os.environ.get("HOME") or str(Path.home())
    try:
        code = body(rec, home)
    except ValueError as exc:
        rec["reason"] = str(exc)
        code = 2
    except Exception as exc:
        rec["reason"] = f"unhandled: {type(exc).__name__}: {exc}"
        code = 1
    write("git-bolt", rec, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
