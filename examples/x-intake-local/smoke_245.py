#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 245 (GEPA). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_245.py

Local checkout or install only. No network and no install.

  $GEPA_ROOT   checkout root. When set, it is authoritative: a missing tree
               does not fall through to a system install.
               A checkout has src/gepa/optimize_anything.py or
               gepa/optimize_anything.py.
  When unset, $DOLIOS_TMP/gepa, then an importable gepa.

When present, the child imports optimize_anything and calls list_engines.
It does not call optimize_anything. Exit 0 only if that function is callable
and the returned names include gepa. Exit 0 is not a measured search.

Exit 1 = the import worked and gepa is absent from the engine list, or
         optimize_anything is not callable, or the smoke wrote under the
         real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = gepa is not installed, the import or
         list_engines could not run, or the call timed out.

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/gepa/latest.json,
else pipelines/smoke/gepa/latest.json.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import subprocess
import tempfile
import sys
from pathlib import Path

from smoke import TMP, run_isolated, timeout_reason, write

SLUG = "gepa"
WATCHED = (".cache/gepa", ".local/share/gepa")
CHECK = r"""
import json, sys
root = sys.argv[1]
marker = "DOLIOS-KEEP-245"
if root:
    sys.path.insert(0, root + "/src")
    sys.path.insert(0, root)
try:
    from gepa.optimize_anything import list_engines, optimize_anything
except Exception as exc:
    print(json.dumps({"error": "import", "detail": "%s: %s" % (type(exc).__name__, exc)}))
    raise SystemExit(2)
try:
    engines = list_engines()
except Exception as exc:
    print(json.dumps({"error": "run", "detail": "%s: %s" % (type(exc).__name__, exc)}))
    raise SystemExit(2)
if not isinstance(engines, (list, tuple)):
    print(json.dumps({"error": "shape", "detail": type(engines).__name__}))
    raise SystemExit(1)
names = [str(item) for item in engines]
ok = callable(optimize_anything) and "gepa" in names and marker
print(json.dumps({"ok": bool(ok), "engines": names[:8]}))
"""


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


def _checkout(path: Path) -> Path | None:
    if (path / "src" / "gepa" / "optimize_anything.py").is_file():
        return path
    if (path / "gepa" / "optimize_anything.py").is_file():
        return path
    return None


def _resolve() -> tuple[str, str | None] | None:
    """(checkout root or '', PYTHONPATH) or None when GEPA is not installed."""
    explicit = os.environ.get("GEPA_ROOT")
    if explicit is not None:
        found = _checkout(Path(explicit))
        if found is None:
            return None
        return str(found), None
    found = _checkout(TMP / "gepa")
    if found is not None:
        return str(found), None
    spec = importlib.util.find_spec("gepa")
    if spec is None or not spec.origin:
        return None
    return "", str(Path(spec.origin).resolve().parent.parent)


def _last_json(stdout: str) -> dict | None:
    lines = (stdout or "").strip().splitlines()
    if not lines:
        return None
    try:
        payload = json.loads(lines[-1])
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def body(rec: dict, home: str) -> int:
    timeout = _limit()
    resolved = _resolve()
    rec["checks"]["installed"] = resolved is not None
    rec["checks"]["search_started"] = False
    if resolved is None:
        rec["reason"] = "gepa is not installed locally"
        return 2
    root, pythonpath = resolved
    rec["checks"]["root"] = root or "(import)"
    extra = {"PYTHONDONTWRITEBYTECODE": "1"}
    if pythonpath:
        extra["PYTHONPATH"] = pythonpath
    cmd = [sys.executable, "-c", CHECK, root]
    before = _sig(Path(home))
    after = before
    proc = None
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-gepa-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, extra=extra,
                    bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("gepa engine list", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "gepa smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    assert proc is not None
    rec["checks"]["check_rc"] = proc.returncode
    payload = _last_json(proc.stdout or "")
    if payload and payload.get("error") in ("import", "run"):
        rec["reason"] = "gepa engine list cannot run here: %s" % (payload.get("detail") or payload.get("error"))
        return 2
    if proc.returncode == 2:
        detail = (payload or {}).get("detail") or ((proc.stderr or "")[-300:]) or proc.returncode
        rec["reason"] = "gepa engine list cannot run here: %s" % detail
        return 2
    if not payload:
        rec["reason"] = "gepa engine list JSON parse failed"
        return 2
    if proc.returncode != 0 or not payload.get("ok"):
        rec["reason"] = "gepa engine is not registered"
        rec["checks"]["engines"] = payload.get("engines")
        return 1
    rec["checks"]["engines"] = payload.get("engines")
    rec["reason"] = "gepa optimize_anything is importable and the gepa engine is registered (search not started)"
    return 0


def main() -> int:
    rec = {"tool": SLUG, "entry": 245, "checks": {}}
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
