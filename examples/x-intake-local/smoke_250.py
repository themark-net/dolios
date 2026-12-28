#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 250 (TinyASR). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_250.py

Metadata only. Unauthenticated public APIs (no token header; the child
gets a temp HOME so a netrc or token file on the real HOME is not read):

  GET /repos/dkaraush/tinyasr/commits/39021c5372df3d311c9968583c60331e03ab097b
      sha must be the pin and the payload must be a commit object
  GET /repos/dkaraush/tinyasr
      license.spdx_id must be GPL-3.0 and default_branch must be main
  GET /api/models/TelegramMessenger/TinyASR
      sha must be 7a22af6ecb5b28aab96afb92be6b528b079a4d7d
      license must be gpl-3.0
      siblings must include LICENSE

Never downloads model files, never builds the library, and never transcribes audio.
Never exits 0 and never records a measured result.

Exit 1 = the metadata fetch ran and the pin, branch, license, or LICENSE list
         does not match, or the smoke wrote under the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = pin and license matched and the library was
         not built (I0 awareness, no audio transcribed), or the fetch cannot
         run here (network, HTTP 403/429, timeout, bad timeout env, missing fetcher).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/tinyasr/latest.json,
else pipelines/smoke/tinyasr/latest.json.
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

from smoke import pinned, run_isolated, timeout_reason, write

PIN_COMMIT = "39021c5372df3d311c9968583c60331e03ab097b"
PIN_CODE_REPO = "dkaraush/tinyasr"
PIN_CODE_LICENSE = "GPL-3.0"
PIN_BRANCH = "main"
PIN_MODEL_SHA = "7a22af6ecb5b28aab96afb92be6b528b079a4d7d"
PIN_MODEL_REPO = "TelegramMessenger/TinyASR"
PIN_MODEL_LICENSE = "gpl-3.0"
PIN_LICENSE_FILE = "LICENSE"
SLUG = "tinyasr"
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
commit_url, repo_url, model_url = sys.argv[2], sys.argv[3], sys.argv[4]
status, commit, err = get(commit_url, timeout, "application/vnd.github+json")
if err or status >= 400 or not isinstance(commit, dict):
    fail(status, commit if isinstance(commit, dict) else {}, err or "commit was not a JSON object")
status2, repo, err2 = get(repo_url, timeout, "application/vnd.github+json")
if err2 or status2 >= 400 or not isinstance(repo, dict):
    fail(status2, repo if isinstance(repo, dict) else {}, err2 or "repo was not a JSON object")
status3, model, err3 = get(model_url, timeout, "application/json")
if err3 or status3 >= 400 or not isinstance(model, dict):
    fail(status3, model if isinstance(model, dict) else {}, err3 or "model was not a JSON object")
kind = "commit" if isinstance(commit.get("commit"), dict) else ""
lic = repo.get("license") or {}
if not isinstance(lic, dict):
    lic = {}
card = model.get("cardData") or {}
if not isinstance(card, dict):
    card = {}
model_lic = card.get("license")
if not isinstance(model_lic, str) or not model_lic.strip():
    model_lic = model.get("license") if isinstance(model.get("license"), str) else ""
names = []
sibs = model.get("siblings") or []
if isinstance(sibs, list):
    for item in sibs:
        if isinstance(item, dict):
            names.append(str(item.get("rfilename") or ""))
print(json.dumps({
    "code_sha": str(commit.get("sha") or "").lower(),
    "code_type": kind,
    "code_license": str(lic.get("spdx_id") or ""),
    "default_branch": str(repo.get("default_branch") or ""),
    "model_sha": str(model.get("sha") or "").lower(),
    "model_license": str(model_lic or "").strip().lower(),
    "has_license_file": "LICENSE" in names,
}))
"""
WATCHED = (".cache/huggingface", ".cargo")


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
    override = os.environ.get("TINYASR_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"tinyasr metadata fetcher is not executable ({override})"
        return [override]
    commit_url = f"https://api.github.com/repos/{PIN_CODE_REPO}/commits/{PIN_COMMIT}"
    repo_url = f"https://api.github.com/repos/{PIN_CODE_REPO}"
    model_url = f"https://huggingface.co/api/models/{PIN_MODEL_REPO}"
    return [sys.executable, "-c", FETCH, str(timeout), commit_url, repo_url, model_url]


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
    code_pin = pinned(rec, "TINYASR_COMMIT", PIN_COMMIT, lower=True)
    model_pin = pinned(rec, "TINYASR_MODEL_SHA", PIN_MODEL_SHA, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(timeout)
    rec["checks"]["code_repo"] = PIN_CODE_REPO
    rec["checks"]["model_repo"] = PIN_MODEL_REPO
    rec["checks"]["built"] = False
    rec["checks"]["transcribed"] = False
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    before = _sig(Path(home))
    after = before
    proc = None
    code = None
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-tinyasr-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("tinyasr metadata", timeout)
            code = 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "tinyasr smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    if code is not None:
        return code
    assert proc is not None
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"tinyasr metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"tinyasr metadata JSON parse failed: {exc}"
        return 2
    if not isinstance(payload, dict):
        rec["reason"] = "tinyasr metadata JSON was not an object"
        return 2
    if _rate_limited(payload):
        detail = payload.get("message") or payload.get("error") or payload.get("status") or "rate limit"
        rec["reason"] = f"tinyasr metadata fetch cannot run (rate limit): {detail}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"tinyasr metadata error: {payload.get('error')}"
        return 2
    got_code = (payload.get("code_sha") or "").lower()
    kind = payload.get("code_type") or ""
    got_code_license = payload.get("code_license") or ""
    branch = payload.get("default_branch") or ""
    got_model = (payload.get("model_sha") or "").lower()
    got_model_license = str(payload.get("model_license") or "").strip().lower()
    has_license = payload.get("has_license_file") is True
    rec["checks"]["code_sha"] = got_code
    rec["checks"]["code_type"] = kind
    rec["checks"]["code_license"] = got_code_license
    rec["checks"]["default_branch"] = branch
    rec["checks"]["model_sha"] = got_model
    rec["checks"]["model_license"] = got_model_license
    rec["checks"]["has_license_file"] = has_license
    if got_code != code_pin or kind != "commit" or got_model != model_pin or branch != PIN_BRANCH:
        rec["reason"] = (
            f"tinyasr pin mismatch: want code {code_pin} type commit branch {PIN_BRANCH} "
            f"and model {model_pin}, got code {got_code or '(missing)'} type {kind or '(missing)'} "
            f"branch {branch or '(missing)'} model {got_model or '(missing)'}"
        )
        return 1
    if got_code_license != PIN_CODE_LICENSE or got_model_license != PIN_MODEL_LICENSE:
        rec["reason"] = (
            f"tinyasr license mismatch: want code {PIN_CODE_LICENSE} and model {PIN_MODEL_LICENSE}, "
            f"got code {got_code_license or '(missing)'} model {got_model_license or '(missing)'}"
        )
        return 1
    if not has_license:
        rec["reason"] = f"tinyasr license file mismatch: {PIN_LICENSE_FILE} not in siblings"
        return 1
    rec["reason"] = (
        f"tinyasr code pin {code_pin} ({PIN_CODE_LICENSE}) and model pin {model_pin} "
        f"({PIN_MODEL_LICENSE}, {PIN_LICENSE_FILE} listed) matched; "
        "library not built and no audio transcribed (I0 awareness)"
    )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 250, "checks": {}}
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
