#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 247 (Tencent Hy4.1-Flash). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_247.py

Local availability only. No network and no weight download.

  $HY41_GGUF   a .gguf file, or a directory that contains one shard.
               When set, a missing path does not search elsewhere.
               When unset, search $DOLIOS_TMP/tencent-hy4-1-flash (bounded).

A present .gguf is recorded and still not loaded. SAGE-REXL3 is an ExLlamaV3
quant, not a ROCm GGUF, and the intake sizes are over the nimo 64 GiB carve-out.

Never exits 0 and never records a measured result.

Exit 1 = the smoke wrote under the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = no local ROCm GGUF, or a .gguf is present and
         the model was still not loaded (catalog-only, too big for nimo).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/tencent-hy4-1-flash/latest.json,
else pipelines/smoke/tencent-hy4-1-flash/latest.json.
"""
from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path

from smoke import TMP, write

SLUG = "tencent-hy4-1-flash"
WATCHED = (".cache/huggingface", ".cache/exllamav3")
# Intake text, not a measurement of files on this machine.
INT4_GIB = 82.58
SAGE_GIB = 101.45
VRAM_GIB = 64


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


def _gguf_file(path: Path) -> Path | None:
    """A non-empty regular .gguf. Symlinks are ignored. A directory yields its first shard."""
    try:
        if path.is_symlink():
            return None
        if path.is_file():
            if path.suffix.lower() == ".gguf" and path.stat().st_size > 0:
                return path
            return None
        if not path.is_dir():
            return None
        for seen, child in enumerate(sorted(path.iterdir())):
            if seen >= 2000:
                break
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.lower() == ".gguf" and child.stat().st_size > 0:
                return child
    except OSError:
        return None
    return None


def _search_tmp() -> Path | None:
    root = TMP / "tencent-hy4-1-flash"
    if not root.is_dir():
        return None
    for seen, child in enumerate(sorted(root.rglob("*"))):
        if seen >= 2000:
            break
        if child.is_symlink() or not child.is_file():
            continue
        if child.suffix.lower() == ".gguf" and child.stat().st_size > 0:
            return child
    return None


def _locate_gguf() -> Path | None:
    explicit = os.environ.get("HY41_GGUF")
    if explicit is not None:
        return _gguf_file(Path(explicit))
    return _search_tmp()


def body(rec: dict, home: str) -> int:
    rec["checks"]["timeout_s"] = _limit()
    rec["checks"]["loaded"] = False
    rec["checks"]["intake_int4_gib"] = INT4_GIB
    rec["checks"]["intake_sage_gib"] = SAGE_GIB
    rec["checks"]["vram_gib"] = VRAM_GIB
    rec["checks"]["over_vram"] = INT4_GIB > VRAM_GIB and SAGE_GIB > VRAM_GIB
    weights = _locate_gguf()
    rec["checks"]["gguf"] = str(weights) if weights else ""
    if weights is not None:
        rec["checks"]["gguf_bytes"] = weights.stat().st_size
    before = _sig(Path(home))
    after = before
    try:
        # No child. A local file is not a reason to start a server or load weights.
        pass
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "hy4.1-flash smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    if weights is None:
        rec["reason"] = (
            "Tencent Hy4.1-Flash is too big for nimo; no local ROCm GGUF "
            "(official INT4 82.58 GiB and SAGE-REXL3 101.45 GiB exceed the 64 GiB VRAM carve-out)"
        )
        return 2
    rec["reason"] = (
        f"A file is present at {weights} ({rec['checks']['gguf_bytes']} bytes) "
        "but Hy4.1-Flash is not loaded (catalog-only: too big for nimo, no ROCm GGUF trial)"
    )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 247, "checks": {}}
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
