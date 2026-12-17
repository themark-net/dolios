#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 234 (Omega). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_234.py

Metadata only. Unauthenticated public GitHub REST (no token, no Authorization
header; the child gets a temp HOME so a netrc on the real HOME is not read):

  GET /repos/future-agi/omega/git/ref/tags/v1.4.1
      object.type must be commit and object.sha must be the pin
  GET /repos/future-agi/omega
      license.spdx_id must be Apache-2.0

Optionally records npm dist-tags.latest for @future-agi/omega. That value is
not a pass/fail input. Never imports or runs Node, npm, or the upstream tree.
Never exits 0 and never records a measured result.

Exit 1 = the metadata fetch ran and the tag sha, type, or license does not match.
Exit 2 (FAIL_CANNOT_RUN_HERE) = pin and license matched and the tool was not
         run (I0 awareness, catalog only), or the fetch cannot run here
         (network, HTTP 403/429, timeout, bad timeout env, missing fetcher).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/omega/latest.json, else pipelines/smoke/omega/latest.json.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import tempfile
import sys
from pathlib import Path

from smoke import find_bin, pinned, run_isolated, timeout_reason, write

PIN_COMMIT = '1e03d0ec409e112a27f7b6ef3172e38f98952709'
PIN_REPO = 'future-agi/omega'
PIN_TAG = 'v1.4.1'
PIN_LICENSE = 'Apache-2.0'
NPM_URL = 'https://registry.npmjs.org/@future-agi/omega'
SLUG = 'omega'
FETCH = r"""
import json, sys, urllib.error, urllib.request

def get(url, timeout, accept):
    req = urllib.request.Request(
        url, headers={"User-Agent": "dolios-xintake", "Accept": accept},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), json.load(resp), None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"message": raw[:300]}
        if not isinstance(body, dict):
            body = {"message": str(body)[:300]}
        return exc.code, body, str(exc)
    except Exception as exc:
        return 0, {}, str(exc)

def fail(status, body, err):
    message = ""
    if isinstance(body, dict):
        message = str(body.get("message") or "")
    blob = f"{err or ''} {message}".lower()
    rate = status in (403, 429) or "rate limit" in blob or "rate-limit" in blob
    print(json.dumps({
        "error": err or message or ("HTTP %s" % status),
        "status": status,
        "message": message,
        "rate_limit": rate,
    }))
    raise SystemExit(2)

timeout = float(sys.argv[1])
tag_url, repo_url = sys.argv[2], sys.argv[3]
npm_url = sys.argv[4] if len(sys.argv) > 4 else ""
status, ref, err = get(tag_url, timeout, "application/vnd.github+json")
if err or status >= 400 or not isinstance(ref, dict):
    fail(status, ref if isinstance(ref, dict) else {}, err or "tag ref was not a JSON object")
status2, repo, err2 = get(repo_url, timeout, "application/vnd.github+json")
if err2 or status2 >= 400 or not isinstance(repo, dict):
    fail(status2, repo if isinstance(repo, dict) else {}, err2 or "repo was not a JSON object")
obj = ref.get("object") or {}
if not isinstance(obj, dict):
    obj = {}
lic = repo.get("license") or {}
if not isinstance(lic, dict):
    lic = {}
out = {
    "sha": str(obj.get("sha") or "").lower(),
    "type": str(obj.get("type") or ""),
    "license": str(lic.get("spdx_id") or ""),
}
if npm_url:
    st, npm, nerr = get(npm_url, timeout, "application/json")
    if not nerr and st == 200 and isinstance(npm, dict):
        latest = (npm.get("dist-tags") or {}).get("latest")
        if isinstance(latest, str) and latest.strip():
            out["npm_latest"] = latest.strip()
print(json.dumps(out))
"""
WATCHED = ('.config/omega', '.omega', '.local/bin/omega')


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


def _fetch_cmd(timeout: float):
    override = os.environ.get("OMEGA_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"omega metadata fetcher is not executable ({override})"
        return [override]
    tag_url = f"https://api.github.com/repos/{PIN_REPO}/git/ref/tags/{PIN_TAG}"
    repo_url = f"https://api.github.com/repos/{PIN_REPO}"
    return [sys.executable, "-c", FETCH, str(timeout), tag_url, repo_url, NPM_URL]


def _rate_limited(payload: dict) -> bool:
    status = payload.get("status")
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    if code in (403, 429) or payload.get("rate_limit") is True:
        return True
    blob = f"{payload.get('error') or ''} {payload.get('message') or ''}".lower()
    return "rate limit" in blob or "rate-limit" in blob


def body(rec: dict, home: str) -> int:
    commit = pinned(rec, "OMEGA_COMMIT", PIN_COMMIT, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(timeout)
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    rec["checks"]["repo"] = PIN_REPO
    rec["checks"]["tag"] = PIN_TAG
    rec["checks"]["local_bin"] = find_bin("OMEGA_BIN", "omega/omega", "omega")
    before = _sig(Path(home))
    after = before
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-omega-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("omega metadata", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "omega smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"omega metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"omega metadata JSON parse failed: {exc}"
        return 2
    if not isinstance(payload, dict):
        rec["reason"] = "omega metadata JSON was not an object"
        return 2
    if _rate_limited(payload):
        detail = payload.get("message") or payload.get("error") or payload.get("status") or "rate limit"
        rec["reason"] = f"omega metadata fetch cannot run (rate limit): {detail}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"omega metadata error: {payload.get('error')}"
        return 2
    latest = payload.get("npm_latest")
    if isinstance(latest, str) and latest.strip():
        rec["checks"]["npm_dist_tag_latest"] = latest.strip()
    got = (payload.get("sha") or "").lower()
    kind = payload.get("type") or ""
    got_license = payload.get("license") or ""
    rec["checks"]["sha"] = got
    rec["checks"]["type"] = kind
    rec["checks"]["license"] = got_license
    if got != commit or kind != "commit":
        rec["reason"] = (
            f"omega tag {PIN_TAG} mismatch: want {commit} type commit, "
            f"got {got or '(missing)'} type {kind or '(missing)'}"
        )
        return 1
    if got_license != PIN_LICENSE:
        rec["reason"] = f"omega license mismatch: want {PIN_LICENSE} got {got_license or '(missing)'}"
        return 1
    if rec["checks"]["local_bin"]:
        rec["reason"] = (
            f"omega tag {PIN_TAG} pin and {PIN_LICENSE} matched; "
            f"binary found at {rec['checks']['local_bin']} but not run (I0 awareness, catalog only)"
        )
    else:
        rec["reason"] = (
            f"omega tag {PIN_TAG} pin and {PIN_LICENSE} matched; "
            "tool not installed and not run (I0 awareness, catalog only)"
        )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 234, "checks": {}}
    home = os.environ.get("HOME") or str(Path.home())
    try:
        code = body(rec, home)
    except ValueError as exc:
        rec["reason"] = str(exc)
        code = 2
    except Exception as exc:
        rec["reason"] = f"unhandled: {type(exc).__name__}: {exc}"
        code = 1
    write(SLUG, rec, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
