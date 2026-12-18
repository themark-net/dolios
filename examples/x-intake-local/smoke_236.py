#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 236 (Sabi-Noema-1.5). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_236.py

Metadata only. Unauthenticated public Hugging Face model API (no token, no
Authorization header; the child gets a temp HOME so a token on the real HOME
is not read):

  GET /api/models/sabicap/sabi-noema-1.5-GGUF
      sha must be the pin
      cardData.license must be apache-2.0
      siblings must include llama_cpp_loopres.patch

Never downloads files, never applies the patch, and never runs the model.
Never exits 0 and never records a measured result.

Exit 1 = the metadata fetch ran and the sha, license, or patch list does not match.
Exit 2 (FAIL_CANNOT_RUN_HERE) = pin, license, and patch matched and the model
         was not run (I0 awareness, catalog only), or the fetch cannot run here
         (network, HTTP 403/429, timeout, bad timeout env, missing fetcher).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/sabi-noema-1-5/latest.json,
else pipelines/smoke/sabi-noema-1-5/latest.json.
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

PIN_COMMIT = '87a26989f9ece8fe9fbecc7ebd5d74d12e40f6d0'
PIN_REPO = 'sabicap/sabi-noema-1.5-GGUF'
PIN_LICENSE = 'apache-2.0'
PIN_PATCH = 'llama_cpp_loopres.patch'
SLUG = 'sabi-noema-1-5'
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
        message = str(body.get("message") or body.get("error") or "")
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
url = sys.argv[2]
status, data, err = get(url, timeout, "application/json")
if err or status >= 400 or not isinstance(data, dict):
    fail(status, data if isinstance(data, dict) else {}, err or "model was not a JSON object")
card = data.get("cardData") or {}
if not isinstance(card, dict):
    card = {}
lic = str(card.get("license") or data.get("license") or "").strip().lower()
names = []
sibs = data.get("siblings") or []
if isinstance(sibs, list):
    for item in sibs:
        if isinstance(item, dict):
            names.append(str(item.get("rfilename") or ""))
print(json.dumps({
    "sha": str(data.get("sha") or "").lower(),
    "license": lic,
    "has_patch": "llama_cpp_loopres.patch" in names,
}))
"""
WATCHED = (
    '.cache/huggingface/hub/models--sabicap--sabi-noema-1.5-GGUF',
    '.cache/huggingface/hub/models--sabicap--sabi-noema-1.5',
    '.cache/huggingface/token',
    '.huggingface',
)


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
    override = os.environ.get("SABI_NOEMA_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"sabi-noema-1.5 metadata fetcher is not executable ({override})"
        return [override]
    url = f"https://huggingface.co/api/models/{PIN_REPO}"
    return [sys.executable, "-c", FETCH, str(timeout), url]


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
    commit = pinned(rec, "SABI_NOEMA_COMMIT", PIN_COMMIT, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(timeout)
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    rec["checks"]["repo"] = PIN_REPO
    rec["checks"]["patch"] = PIN_PATCH
    rec["checks"]["local_bin"] = find_bin("SABI_NOEMA_BIN", "sabi-noema-1-5/llama-cli", "llama-cli")
    before = _sig(Path(home))
    after = before
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-sabi-noema-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("sabi-noema-1.5 metadata", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "sabi-noema-1.5 smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"sabi-noema-1.5 metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"sabi-noema-1.5 metadata JSON parse failed: {exc}"
        return 2
    if not isinstance(payload, dict):
        rec["reason"] = "sabi-noema-1.5 metadata JSON was not an object"
        return 2
    if _rate_limited(payload):
        detail = payload.get("message") or payload.get("error") or payload.get("status") or "rate limit"
        rec["reason"] = f"sabi-noema-1.5 metadata fetch cannot run (rate limit): {detail}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"sabi-noema-1.5 metadata error: {payload.get('error')}"
        return 2
    got = (payload.get("sha") or "").lower()
    got_license = str(payload.get("license") or "").strip().lower()
    has_patch = payload.get("has_patch") is True
    rec["checks"]["sha"] = got
    rec["checks"]["license"] = got_license
    rec["checks"]["has_patch"] = has_patch
    if got != commit:
        rec["reason"] = f"sabi-noema-1.5 pin mismatch: want {commit} got {got or '(missing)'}"
        return 1
    if got_license != PIN_LICENSE:
        rec["reason"] = f"sabi-noema-1.5 license mismatch: want {PIN_LICENSE} got {got_license or '(missing)'}"
        return 1
    if not has_patch:
        rec["reason"] = f"sabi-noema-1.5 patch mismatch: {PIN_PATCH} not in siblings"
        return 1
    if rec["checks"]["local_bin"]:
        rec["reason"] = (
            f"sabi-noema-1.5 pin {commit} and {PIN_LICENSE} matched and {PIN_PATCH} is listed; "
            f"binary found at {rec['checks']['local_bin']} but weights not downloaded and model not run "
            "(I0 awareness, catalog only)"
        )
    else:
        rec["reason"] = (
            f"sabi-noema-1.5 pin {commit} and {PIN_LICENSE} matched and {PIN_PATCH} is listed; "
            "weights not downloaded and model not run (I0 awareness, catalog only)"
        )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 236, "checks": {}}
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
