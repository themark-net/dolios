#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 242 (NemoChonk Nano). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_242.py

Local availability only. No network and no weight download.

  $NEMOCHONK_GGUF   a .gguf file, or a directory that contains one shard.
                    When set, a missing path does not search elsewhere.
                    When unset, search $DOLIOS_TMP/nemochonk (bounded).
  $NEMOCHONK_LLAMA_SERVER
                    llama-server binary. When set, a missing path does not
                    fall through to PATH. When unset, $DOLIOS_TMP/llama.cpp/llama-server
                    or llama-server on PATH.

When a non-empty regular .gguf and an executable llama-server are both present,
the child argv is exactly [llama-server, "--version"]. The weight path is never
passed. The model is never loaded.

Never exits 0 and never records a measured result.

Exit 1 = --version ran and failed, or the smoke wrote under the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = weights are not downloaded, llama-server is
         not available, --version timed out, or --version succeeded and the
         model was still not loaded (I0 awareness).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/nemochonk-nano-95b-a7b/latest.json,
else pipelines/smoke/nemochonk-nano-95b-a7b/latest.json.
"""
from __future__ import annotations

import hashlib
import math
import os
import subprocess
import tempfile
import sys
from pathlib import Path

from smoke import TMP, find_bin, run_isolated, timeout_reason, write

SLUG = "nemochonk-nano-95b-a7b"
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
    root = TMP / "nemochonk"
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
    explicit = os.environ.get("NEMOCHONK_GGUF")
    if explicit is not None:
        return _gguf_file(Path(explicit))
    return _search_tmp()


def _server() -> str | None:
    explicit = os.environ.get("NEMOCHONK_LLAMA_SERVER")
    if explicit is not None:
        if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
            return explicit
        return None
    return find_bin("NEMOCHONK_LLAMA_SERVER", "llama.cpp/llama-server", "llama-server")


def body(rec: dict, home: str) -> int:
    timeout = _limit()
    weights = _locate_gguf()
    server = _server()
    rec["checks"]["gguf"] = str(weights) if weights else ""
    rec["checks"]["llama_server"] = server or ""
    rec["checks"]["loaded"] = False
    if weights is not None:
        rec["checks"]["gguf_bytes"] = weights.stat().st_size
    cmd = [server, "--version"] if weights is not None and server else None
    before = _sig(Path(home))
    after = before
    proc = None
    try:
        try:
            if cmd is not None:
                with tempfile.TemporaryDirectory(prefix="dolios-xi-nemochonk-") as child_home:
                    proc = run_isolated(
                        cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                    )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("nemochonk llama-server", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "nemochonk smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    if weights is None:
        if server:
            rec["reason"] = (
                "NemoChonk GGUF weights are not downloaded locally; "
                f"llama-server found at {server} and not started"
            )
        else:
            rec["reason"] = (
                "NemoChonk GGUF weights are not downloaded locally; "
                "llama-server is not available locally"
            )
        return 2
    if not server:
        rec["reason"] = (
            f"NemoChonk GGUF is present at {weights} ({rec['checks']['gguf_bytes']} bytes) "
            "but llama-server is not available locally; model not loaded"
        )
        return 2
    assert proc is not None
    text = ((proc.stdout or "") + (proc.stderr or "")).strip()
    rec["checks"]["version"] = text[-500:]
    rec["checks"]["version_rc"] = proc.returncode
    if proc.returncode != 0:
        rec["reason"] = f"llama-server --version failed (exit {proc.returncode})"
        return 1
    rec["reason"] = (
        f"NemoChonk GGUF is present at {weights} ({rec['checks']['gguf_bytes']} bytes) "
        f"and llama-server --version succeeded at {server}; model not loaded "
        "(I0 awareness, catalog only)"
    )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 242, "checks": {}}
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
