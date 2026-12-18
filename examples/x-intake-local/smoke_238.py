#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 238 (code-proof). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_238.py

Metadata only. Unauthenticated public GitHub REST (no token, no Authorization
header; the child gets a temp HOME so a netrc on the real HOME is not read):

  GET /repos/facebookresearch/code-proof/commits/cfc4616452dbd273e2a14286441f40b89d174c9f
      sha must be the pin and the payload must be a commit object
  GET /repos/facebookresearch/code-proof
      license.spdx_id is recorded
  GET /repos/facebookresearch/code-proof/contents/LICENSE?ref=<pin>
      the file must contain the Apache License Version 2.0 text

GitHub's license API returns spdx_id NOASSERTION: a header line sits above the
Apache text, so the file is not the stock template. The smoke still requires
that Apache text. The header restriction is a note, not a pass/fail input.
Never installs Lean and never runs the upstream tree. Never exits 0 and never
records a measured result.

Exit 1 = the metadata fetch ran and the commit sha, type, or Apache text does not match.
Exit 2 (FAIL_CANNOT_RUN_HERE) = pin and Apache-2.0 text matched and the skill
         was not run (I0 awareness, catalog only), or the fetch cannot run here
         (network, HTTP 403/429, timeout, bad timeout env, missing fetcher).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/code-proof/latest.json, else pipelines/smoke/code-proof/latest.json.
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

PIN_COMMIT = 'cfc4616452dbd273e2a14286441f40b89d174c9f'
PIN_REPO = 'facebookresearch/code-proof'
PIN_LICENSE = 'Apache-2.0'
SLUG = 'code-proof'
FETCH = r"""
import base64, json, sys, urllib.error, urllib.request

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
commit_url, repo_url, license_url = sys.argv[2], sys.argv[3], sys.argv[4]
status, commit, err = get(commit_url, timeout, "application/vnd.github+json")
if err or status >= 400 or not isinstance(commit, dict):
    fail(status, commit if isinstance(commit, dict) else {}, err or "commit was not a JSON object")
status2, repo, err2 = get(repo_url, timeout, "application/vnd.github+json")
if err2 or status2 >= 400 or not isinstance(repo, dict):
    fail(status2, repo if isinstance(repo, dict) else {}, err2 or "repo was not a JSON object")
status3, doc, err3 = get(license_url, timeout, "application/vnd.github+json")
if err3 or status3 >= 400 or not isinstance(doc, dict):
    fail(status3, doc if isinstance(doc, dict) else {}, err3 or "LICENSE was not a JSON object")
text = ""
if doc.get("encoding") == "base64":
    try:
        text = base64.b64decode(doc.get("content") or "").decode("utf-8", "replace")
    except Exception as exc:
        fail(status3, doc, "LICENSE body decode failed: %s" % exc)
elif isinstance(doc.get("content"), str):
    text = doc.get("content") or ""
else:
    fail(status3, doc, "LICENSE body was not inline")
kind = "commit" if isinstance(commit.get("commit"), dict) else ""
lic = repo.get("license") or {}
if not isinstance(lic, dict):
    lic = {}
spdx = str(lic.get("spdx_id") or "")
apache = ("Apache License" in text) and ("Version 2.0" in text)
header = "not intended for use to train" in text.lower()
out = {
    "sha": str(commit.get("sha") or "").lower(),
    "type": kind,
    "license": "Apache-2.0" if apache else spdx,
    "spdx_id": spdx,
}
if header:
    out["license_header_restriction"] = True
print(json.dumps(out))
"""
WATCHED = ('.config/code-proof', '.code-proof', '.local/bin/code-proof')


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
    override = os.environ.get("CODE_PROOF_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"code-proof metadata fetcher is not executable ({override})"
        return [override]
    commit_url = f"https://api.github.com/repos/{PIN_REPO}/commits/{PIN_COMMIT}"
    repo_url = f"https://api.github.com/repos/{PIN_REPO}"
    license_url = f"https://api.github.com/repos/{PIN_REPO}/contents/LICENSE?ref={PIN_COMMIT}"
    return [sys.executable, "-c", FETCH, str(timeout), commit_url, repo_url, license_url]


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
    commit = pinned(rec, "CODE_PROOF_COMMIT", PIN_COMMIT, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(timeout)
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    rec["checks"]["repo"] = PIN_REPO
    rec["checks"]["local_bin"] = find_bin("CODE_PROOF_BIN", "code-proof/code-proof", "code-proof")
    before = _sig(Path(home))
    after = before
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-code-proof-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("code-proof metadata", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "code-proof smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"code-proof metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"code-proof metadata JSON parse failed: {exc}"
        return 2
    if not isinstance(payload, dict):
        rec["reason"] = "code-proof metadata JSON was not an object"
        return 2
    if _rate_limited(payload):
        detail = payload.get("message") or payload.get("error") or payload.get("status") or "rate limit"
        rec["reason"] = f"code-proof metadata fetch cannot run (rate limit): {detail}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"code-proof metadata error: {payload.get('error')}"
        return 2
    spdx = payload.get("spdx_id")
    if isinstance(spdx, str) and spdx.strip():
        rec["checks"]["spdx_id"] = spdx.strip()
    if payload.get("license_header_restriction") is True:
        rec["checks"]["license_header_restriction"] = True
    got = (payload.get("sha") or "").lower()
    kind = payload.get("type") or ""
    got_license = payload.get("license") or ""
    rec["checks"]["sha"] = got
    rec["checks"]["type"] = kind
    rec["checks"]["license"] = got_license
    if got != commit or kind != "commit":
        rec["reason"] = (
            f"code-proof commit mismatch: want {commit} type commit, "
            f"got {got or '(missing)'} type {kind or '(missing)'}"
        )
        return 1
    if got_license != PIN_LICENSE:
        rec["reason"] = f"code-proof license mismatch: want {PIN_LICENSE} got {got_license or '(missing)'}"
        return 1
    if rec["checks"]["local_bin"]:
        rec["reason"] = (
            f"code-proof commit {commit} pin and {PIN_LICENSE} matched; "
            f"binary found at {rec['checks']['local_bin']} but Lean 4 / code-proof skill not installed and not run "
            "(I0 awareness, catalog only)"
        )
    else:
        rec["reason"] = (
            f"code-proof commit {commit} pin and {PIN_LICENSE} matched; "
            "Lean 4 / code-proof skill not installed and not run (I0 awareness, catalog only)"
        )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 238, "checks": {}}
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
