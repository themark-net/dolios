#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 258 (Xing4.1-Flash). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_258.py

Metadata only. Unauthenticated public Hugging Face model API (no token header;
the child gets a temp HOME so a netrc or token file on the real HOME is not read):

  GET /api/models/XingChen-AGI/Xing4.1-Flash/revision/52e468606a97542f6811c282a0d0f72f2fb18c17
      sha must be the pin
      license must be apache-2.0
      siblings must include LICENSE, config.json, and modeling_xing4_1_flash.py
      no sibling name may end in .gguf

Never downloads model files and never runs inference.
Never exits 0 and never records a measured result.

Exit 1 = the metadata fetch ran and the sha, license, or sibling list does not
         match, or the smoke wrote under the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = sha and license matched, no GGUF sibling was
         listed, and the model was not downloaded and not run (catalog-only:
         too large for nimo at a usable quant; no llama.cpp GGUF yet), or the
         fetch cannot run here (network, HTTP 403/429, timeout, bad timeout
         env, missing fetcher).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/xing4-1-flash/latest.json,
else pipelines/smoke/xing4-1-flash/latest.json.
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

PIN_MODEL_SHA = "52e468606a97542f6811c282a0d0f72f2fb18c17"
PIN_MODEL_REPO = "XingChen-AGI/Xing4.1-Flash"
PIN_MODEL_LICENSE = "apache-2.0"
PIN_LICENSE_FILE = "LICENSE"
PIN_CONFIG = "config.json"
PIN_MODELING = "modeling_xing4_1_flash.py"
SLUG = "xing4-1-flash"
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
model_url = sys.argv[2]
status, model, err = get(model_url, timeout, "application/json")
if err or status >= 400 or not isinstance(model, dict):
    fail(status, model if isinstance(model, dict) else {}, err or "model was not a JSON object")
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
    "model_sha": str(model.get("sha") or "").lower(),
    "model_license": str(model_lic or "").strip().lower(),
    "has_license_file": "LICENSE" in names,
    "has_config": "config.json" in names,
    "has_modeling": "modeling_xing4_1_flash.py" in names,
    "has_gguf": any(name.lower().endswith(".gguf") for name in names),
}))
"""
WATCHED = (".cache/huggingface", ".cache/llama.cpp")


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
    override = os.environ.get("XING41_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"xing4.1-flash metadata fetcher is not executable ({override})"
        return [override]
    model_url = (
        f"https://huggingface.co/api/models/{PIN_MODEL_REPO}/revision/{PIN_MODEL_SHA}"
    )
    return [sys.executable, "-c", FETCH, str(timeout), model_url]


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
    model_pin = pinned(rec, "XING41_SHA", PIN_MODEL_SHA, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(timeout)
    rec["checks"]["model_repo"] = PIN_MODEL_REPO
    rec["checks"]["downloaded"] = False
    rec["checks"]["inferred"] = False
    rec["checks"]["installed"] = False
    rec["checks"]["ran"] = False
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    before = _sig(Path(home))
    after = before
    proc = None
    code = None
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-xing41-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("xing4.1-flash metadata", timeout)
            code = 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "xing4.1-flash smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    if code is not None:
        return code
    assert proc is not None
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"xing4.1-flash metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"xing4.1-flash metadata JSON parse failed: {exc}"
        return 2
    if not isinstance(payload, dict):
        rec["reason"] = "xing4.1-flash metadata JSON was not an object"
        return 2
    if _rate_limited(payload):
        detail = payload.get("message") or payload.get("error") or payload.get("status") or "rate limit"
        rec["reason"] = f"xing4.1-flash metadata fetch cannot run (rate limit): {detail}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"xing4.1-flash metadata error: {payload.get('error')}"
        return 2
    got_model = (payload.get("model_sha") or "").lower()
    got_model_license = str(payload.get("model_license") or "").strip().lower()
    has_license = payload.get("has_license_file") is True
    has_config = payload.get("has_config") is True
    has_modeling = payload.get("has_modeling") is True
    has_gguf = payload.get("has_gguf")
    rec["checks"]["model_sha"] = got_model
    rec["checks"]["model_license"] = got_model_license
    rec["checks"]["has_license_file"] = has_license
    rec["checks"]["has_config"] = has_config
    rec["checks"]["has_modeling"] = has_modeling
    rec["checks"]["has_gguf"] = has_gguf is True
    if got_model != model_pin:
        rec["reason"] = (
            f"xing4.1-flash pin mismatch: want model {model_pin}, "
            f"got model {got_model or '(missing)'}"
        )
        return 1
    if got_model_license != PIN_MODEL_LICENSE:
        rec["reason"] = (
            f"xing4.1-flash license mismatch: want model {PIN_MODEL_LICENSE}, "
            f"got model {got_model_license or '(missing)'}"
        )
        return 1
    for present, name in (
        (has_license, PIN_LICENSE_FILE),
        (has_config, PIN_CONFIG),
        (has_modeling, PIN_MODELING),
    ):
        if not present:
            rec["reason"] = f"xing4.1-flash sibling mismatch: {name} not in siblings"
            return 1
    if has_gguf is not False:
        rec["reason"] = "xing4.1-flash sibling mismatch: a GGUF file is listed at this pin"
        return 1
    rec["reason"] = (
        f"xing4.1-flash pin {model_pin} ({PIN_MODEL_LICENSE}; {PIN_LICENSE_FILE}, "
        f"{PIN_CONFIG}, and {PIN_MODELING} listed; no GGUF sibling) matched; "
        "catalog-only and not run: too large for nimo at a usable quant and there is "
        "no llama.cpp GGUF yet; cannot run here (I0 awareness). "
        "Revisit when a llama.cpp-supported GGUF fits the local carve-out "
        "(at most about 60 GiB)."
    )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 258, "checks": {}}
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
