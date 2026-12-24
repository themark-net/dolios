#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 243 (Tameru). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_243.py

Local checkout or install only. No network and no install.

  $TAMERU_ROOT   checkout root. When set, it is authoritative: a missing tree
                 does not fall through to a system install.
                 A checkout has src/tameru/compress_context.py or
                 tameru/compress_context.py.
  When unset, $DOLIOS_TMP/tameru-compaction-system, then an importable tameru.

When present, the child calls compress_context on a short repetitive log with
ccr=False and citations=False. Exit 0 only if the returned text still contains
the evidence marker and is no longer than the input.

Exit 1 = the call ran and dropped the marker, grew the text, or wrote under
         the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = the package or checkout is not installed, the
         import or call could not run, or the call timed out.

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/tameru-compaction-system/latest.json,
else pipelines/smoke/tameru-compaction-system/latest.json.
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

SLUG = "tameru-compaction-system"
WATCHED = (".cache/tameru", ".local/share/tameru")
CHECK = r"""
import json, sys
root = sys.argv[1]
marker = "DOLIOS-KEEP-243"
if root:
    sys.path.insert(0, root + "/src")
    sys.path.insert(0, root)
try:
    from tameru.compress_context import compress_context
except Exception as exc:
    print(json.dumps({"error": "import", "detail": "%s: %s" % (type(exc).__name__, exc)}))
    raise SystemExit(2)
body = "\n".join(["info line %s routine ok" % i for i in range(40)] + ["error: %s disk full" % marker])
try:
    result = compress_context(body, marker, ccr=False, citations=False)
except Exception as exc:
    print(json.dumps({"error": "run", "detail": "%s: %s" % (type(exc).__name__, exc)}))
    raise SystemExit(2)
text = getattr(result, "compressed_text", None)
if not isinstance(text, str):
    print(json.dumps({"error": "shape", "detail": type(result).__name__}))
    raise SystemExit(1)
print(json.dumps({
    "ok": marker in text,
    "shorter_or_equal": len(text) <= len(body),
    "out_len": len(text),
    "in_len": len(body),
    "fail_open": bool(getattr(result, "fail_open", False)),
}))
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
    if (path / "src" / "tameru" / "compress_context.py").is_file():
        return path
    if (path / "tameru" / "compress_context.py").is_file():
        return path
    return None


def _resolve() -> tuple[str, str | None] | None:
    """(checkout root or '', PYTHONPATH) or None when Tameru is not installed."""
    explicit = os.environ.get("TAMERU_ROOT")
    if explicit is not None:
        found = _checkout(Path(explicit))
        if found is None:
            return None
        return str(found), None
    found = _checkout(TMP / "tameru-compaction-system")
    if found is not None:
        return str(found), None
    spec = importlib.util.find_spec("tameru")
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
    if resolved is None:
        rec["reason"] = "tameru package/checkout is not installed locally"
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
            with tempfile.TemporaryDirectory(prefix="dolios-xi-tameru-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, extra=extra,
                    bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("tameru compaction", timeout)
            return 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "tameru smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    assert proc is not None
    rec["checks"]["check_rc"] = proc.returncode
    payload = _last_json(proc.stdout or "")
    if payload and payload.get("error") in ("import", "run"):
        rec["reason"] = "tameru compaction cannot run here: %s" % (payload.get("detail") or payload.get("error"))
        return 2
    if proc.returncode == 2:
        detail = (payload or {}).get("detail") or ((proc.stderr or "")[-300:]) or proc.returncode
        rec["reason"] = "tameru compaction cannot run here: %s" % detail
        return 2
    if not payload:
        rec["reason"] = "tameru compaction JSON parse failed"
        return 2
    if proc.returncode != 0:
        rec["reason"] = "tameru compaction failed (exit %s)" % proc.returncode
        return 1
    rec["checks"]["out_len"] = payload.get("out_len")
    rec["checks"]["in_len"] = payload.get("in_len")
    rec["checks"]["fail_open"] = payload.get("fail_open")
    if not payload.get("ok"):
        rec["reason"] = "tameru compaction dropped the evidence marker"
        return 1
    if not payload.get("shorter_or_equal"):
        rec["reason"] = "tameru compaction grew the input"
        return 1
    rec["reason"] = "tameru compress_context kept the evidence marker"
    return 0


def main() -> int:
    rec = {"tool": SLUG, "entry": 243, "checks": {}}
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
