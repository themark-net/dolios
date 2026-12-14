#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 233 (Clef-2). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_233.py

This smoke reads the Hugging Face model API for Cloudflare/clef-2 at the pinned
revision (or from $CLEF2_FETCH_BIN), records the total file bytes, compares them
with the nimo GPU memory budget and then exits 2. It never downloads weights,
never imports torch or transformers, never runs the repo's custom code, and
watches content hashes of the Hugging Face cache and token paths under the real
HOME (the fetch child gets a temp HOME).

Exit 1 = the metadata fetch ran and the revision does not match the pin.
Exit 2 = metadata matches and the model was not run (too big for the nimo
         budget, or catalog-only), or the fetch cannot run here.

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/clef-2/latest.json, else pipelines/smoke/clef-2/latest.json.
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

PIN_REVISION = '0fe0dd34811ce7402715d7f37ea48ae3147394df'
PIN_REPO = 'Cloudflare/clef-2'
# nimo GPU carve-out (64 GiB) and nimo RAM+VRAM (as stated in the TOOLS.md row for Entry 153).
NIMO_VRAM_BYTES = 64 * 1024 ** 3
NIMO_RAM_VRAM_BYTES = 132524449792
FETCH = r"""
import json, sys, urllib.request
url, want = sys.argv[1], sys.argv[2].lower()
req = urllib.request.Request(url, headers={"User-Agent": "dolios-xintake", "Accept": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=float(sys.argv[3])) as resp:
        data = json.load(resp)
except Exception as exc:
    print(json.dumps({"error": str(exc)}))
    raise SystemExit(2)
sibs = data.get("siblings") or []
names = [s.get("rfilename") or "" for s in sibs]
print(json.dumps({
    "sha": (data.get("sha") or "").lower(),
    "total_bytes": sum(int(s.get("size") or 0) for s in sibs),
    "files": len(sibs),
    "shards": sum(1 for n in names if n.startswith("model-") and n.endswith(".safetensors")),
    "license": (data.get("cardData") or {}).get("license"),
    "gated": data.get("gated"),
    "custom_code": "joint_schema_model.py" in names,
}))
"""
WATCHED = (
    '.cache/huggingface/hub/models--Cloudflare--clef-2',
    '.cache/huggingface/hub/models--Cloudflare--clef',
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


def _fetch_cmd(revision: str, timeout: float):
    override = os.environ.get("CLEF2_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"clef-2 metadata fetcher is not executable ({override})"
        return [override]
    url = f"https://huggingface.co/api/models/{PIN_REPO}/revision/{revision}?blobs=true"
    return [sys.executable, "-c", FETCH, url, revision, str(timeout)]


def _gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB"


def body(rec: dict, home: str) -> int:
    revision = pinned(rec, "CLEF2_REVISION", PIN_REVISION, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(revision, timeout)
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    rec["checks"]["budget"] = {"nimo_vram_bytes": NIMO_VRAM_BYTES, "nimo_ram_vram_bytes": NIMO_RAM_VRAM_BYTES}
    before = _sig(Path(home))
    after = before
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-clef-2-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("clef-2 metadata", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "clef-2 smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"clef-2 metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"clef-2 metadata JSON parse failed: {exc}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"clef-2 metadata error: {payload.get('error')}"
        return 2
    got = (payload.get("sha") or "").lower()
    rec["checks"]["sha"] = got
    for key in ("files", "shards", "license", "gated", "custom_code"):
        rec["checks"][key] = payload.get(key)
    if got != revision:
        rec["reason"] = f"clef-2 revision mismatch: want {revision} got {got}"
        return 1
    try:
        total = int(payload.get("total_bytes") or 0)
    except (TypeError, ValueError):
        total = 0
    rec["checks"]["total_bytes"] = total
    if total <= 0:
        rec["reason"] = "clef-2 revision pin matched; total file size missing from metadata"
        return 2
    over_vram = total > NIMO_VRAM_BYTES
    rec["checks"]["fits_nimo_vram"] = not over_vram
    rec["checks"]["ram_vram_headroom_bytes"] = NIMO_RAM_VRAM_BYTES - total
    if over_vram:
        rec["reason"] = (
            f"clef-2 revision pin matched; files total {total} bytes ({_gb(total)}), over the nimo 64 GiB VRAM budget "
            f"({NIMO_VRAM_BYTES} bytes) before activations; no quantized release; not downloaded (catalog-only)"
        )
    else:
        rec["reason"] = f"clef-2 revision pin matched; files total {total} bytes ({_gb(total)}); not downloaded or run (catalog-only)"
    return 2


def main() -> int:
    rec = {"tool": "clef-2", "entry": 233, "checks": {}}
    home = os.environ.get("HOME") or str(Path.home())
    try:
        code = body(rec, home)
    except ValueError as exc:
        rec["reason"] = str(exc)
        code = 2
    except Exception as exc:
        rec["reason"] = f"unhandled: {type(exc).__name__}: {exc}"
        code = 1
    write("clef-2", rec, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
