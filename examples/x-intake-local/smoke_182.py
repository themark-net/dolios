#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 182 (RustXNG). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_182.py

The upstream repository was removed (2026-12-08), so there is no source to
check a commit against. This smoke does not fetch, clone, or install anything
and does not touch any agent home. It records that the source is unavailable
and exits 2.

Exit 2 = source unavailable; the tool was not installed.
Exit 1 = the smoke wrote under the real HOME.

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/rustxng/latest.json, else pipelines/smoke/rustxng/latest.json.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from smoke import find_bin, write

WATCHED = ('.cargo/bin/rustxng', '.config/rustxng', '.local/share/rustxng', '.cache/rustxng')
SOURCE_UNAVAILABLE = "rustxng source unavailable: the upstream repository was removed; nothing fetched, tool not installed"


def _sig(home: Path) -> dict:
    return {rel: (home / rel).exists() for rel in WATCHED}


def body(rec: dict, home: str) -> int:
    before = _sig(Path(home))
    rec["checks"]["local_bin"] = find_bin("RUSTXNG_BIN", "rustxng/rustxng", "rustxng")
    rec["checks"]["source"] = "unavailable"
    after = _sig(Path(home))
    if after != before:
        rec["reason"] = "rustxng smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    rec["reason"] = SOURCE_UNAVAILABLE
    return 2


def main() -> int:
    rec = {"tool": "rustxng", "entry": 182, "checks": {}}
    home = os.environ.get("HOME") or str(Path.home())
    try:
        code = body(rec, home)
    except Exception as exc:
        rec["reason"] = f"unhandled: {type(exc).__name__}: {exc}"
        code = 1
    write("rustxng", rec, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
