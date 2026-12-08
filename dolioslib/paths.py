"""Generic Dolios path defaults (no private checkout paths, no host /tmp scratch)."""

from __future__ import annotations

import os
from pathlib import Path


def dolios_root() -> Path:
    """Repo root: ``$DOLIOS_ROOT``, else two levels above this file."""
    raw = os.environ.get("DOLIOS_ROOT")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[1]


def dolios_tmp() -> Path:
    """Operator scratch directory.

    Prefer ``$DOLIOS_TMP``. Otherwise ``$DOLIOS_ROOT/tmp`` (this checkout's gitignored
    tmp/). Do not default to ``/tmp/dolios`` or ``$XDG_CACHE_HOME/dolios/tmp``:
    the tmp-cleanup check treats any mkdir under host /tmp, outside the child's
    TMPDIR, as a leak, and CI tests often place XDG_CACHE_HOME under /tmp
    (dolios #9).
    """
    raw = os.environ.get("DOLIOS_TMP")
    if raw:
        return Path(raw)
    return dolios_root() / "tmp"
