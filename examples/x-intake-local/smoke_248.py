#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 248 (Dory2.0-4B). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_248.py

Local availability only. No network and no weight download.

  $DORY2_GGUF   a .gguf file, or a directory that contains one shard.
                When set, a missing path does not search elsewhere.
                When unset, search $DOLIOS_TMP/dory2-0-4b (bounded).
  $DORY2_LLAMA_SERVER
                llama-server binary. When set, a missing path does not
                fall through to PATH. When unset, $DOLIOS_TMP/llama.cpp/llama-server
                or llama-server on PATH.

When a non-empty regular .gguf and an executable llama-server are both present,
the child argv is exactly [llama-server, "--version"]. The weight path is never
passed. The model is never loaded. The binary is Dory2.0-capable only when its
bytes contain the architecture name dory2 and the file is at most 512 MiB.
A stock llama-server --version is not that capability. Host device nodes are
recorded and do not change the exit code.

Never exits 0 and never records a measured result.

Exit 1 = --version ran and failed, or the smoke wrote under the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = the GGUF is not local, llama-server is not
         available, the binary is not Dory2.0-capable, --version timed out,
         or a capable binary's --version succeeded and the model was still
         not loaded (I0 awareness).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/dory2-0-4b/latest.json,
else pipelines/smoke/dory2-0-4b/latest.json.
"""
from __future__ import annotations

import hashlib
import math
import os
import platform
import subprocess
import tempfile
from pathlib import Path

from smoke import TMP, find_bin, run_isolated, timeout_reason, write

SLUG = "dory2-0-4b"
WATCHED = (".cache/huggingface", ".cache/llama.cpp")
# Intake text, not a measurement of files on this machine.
INTAKE_BYTES = 8243634912
INTAKE_GIB = 7.68
VRAM_GIB = 64
_NEEDLE = b"dory2"
_SCAN_CAP = 512 << 20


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
    root = TMP / "dory2-0-4b"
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
    explicit = os.environ.get("DORY2_GGUF")
    if explicit is not None:
        return _gguf_file(Path(explicit))
    return _search_tmp()


def _server() -> str | None:
    explicit = os.environ.get("DORY2_LLAMA_SERVER")
    if explicit is not None:
        if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
            return explicit
        return None
    return find_bin("DORY2_LLAMA_SERVER", "llama.cpp/llama-server", "llama-server")


def _dory2_capable(path: str) -> bool:
    """True when the binary itself contains the dory2 architecture name.

    A file over 512 MiB is not scanned. The GGUF is that large and is not a server.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if size <= 0 or size > _SCAN_CAP:
        return False
    try:
        with open(path, "rb") as handle:
            prev = b""
            while True:
                chunk = handle.read(1 << 20)
                if not chunk:
                    return False
                if _NEEDLE in prev + chunk:
                    return True
                prev = chunk[-(len(_NEEDLE) - 1):]
    except OSError:
        return False


def _host_caps() -> dict:
    """Device nodes only. Missing nodes do not change the exit code."""
    return {
        "rocm_kfd": Path("/dev/kfd").exists(),
        "vulkan_dri": Path("/dev/dri").is_dir(),
        "machine": platform.machine(),
    }


def body(rec: dict, home: str) -> int:
    timeout = _limit()
    weights = _locate_gguf()
    server = _server()
    capable = bool(server) and _dory2_capable(server)
    rec["checks"]["gguf"] = str(weights) if weights else ""
    rec["checks"]["llama_server"] = server or ""
    rec["checks"]["loaded"] = False
    rec["checks"]["dory2_capable"] = capable
    rec["checks"]["host_caps"] = _host_caps()
    rec["checks"]["intake_gguf_bytes"] = INTAKE_BYTES
    rec["checks"]["intake_gib"] = INTAKE_GIB
    rec["checks"]["vram_gib"] = VRAM_GIB
    rec["checks"]["fits_carveout"] = INTAKE_GIB < VRAM_GIB
    if weights is not None:
        rec["checks"]["gguf_bytes"] = weights.stat().st_size
    cmd = [server, "--version"] if weights is not None and server else None
    before = _sig(Path(home))
    after = before
    proc = None
    code = None
    try:
        try:
            if cmd is not None:
                with tempfile.TemporaryDirectory(prefix="dolios-xi-dory2-") as child_home:
                    proc = run_isolated(
                        cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                    )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("dory2 llama-server", timeout)
            code = 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "dory2 smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    if code is not None:
        return code
    if weights is None:
        if server:
            rec["reason"] = (
                "Dory2.0-4B GGUF is not on this machine; "
                f"llama-server found at {server} and not started"
            )
        else:
            rec["reason"] = (
                "Dory2.0-4B GGUF is not on this machine; "
                "llama-server is not available locally"
            )
        return 2
    if not server:
        rec["reason"] = (
            f"Dory2.0-4B GGUF is present at {weights} ({rec['checks']['gguf_bytes']} bytes) "
            "but a Dory2.0 llama-server is not available locally; model not loaded"
        )
        return 2
    assert proc is not None
    text = ((proc.stdout or "") + (proc.stderr or "")).strip()
    rec["checks"]["version"] = text[-500:]
    rec["checks"]["version_rc"] = proc.returncode
    if proc.returncode != 0:
        rec["reason"] = f"llama-server --version failed (exit {proc.returncode})"
        return 1
    if not capable:
        rec["reason"] = (
            f"Dory2.0-4B GGUF is present at {weights} ({rec['checks']['gguf_bytes']} bytes) "
            f"but llama-server at {server} is not Dory2.0-capable "
            "(upstream support is pending in ggml-org/llama.cpp#32766); model not loaded"
        )
        return 2
    rec["reason"] = (
        f"Dory2.0-4B GGUF is present at {weights} ({rec['checks']['gguf_bytes']} bytes) "
        f"and llama-server at {server} is Dory2.0-capable; model not loaded "
        "(I0 awareness, no inference)"
    )
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 248, "checks": {}}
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
