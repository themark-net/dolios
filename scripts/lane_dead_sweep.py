#!/usr/bin/env python3
"""Clear the dispatch marker of a lane whose unit died without its EXIT trap.

  lane_dead_sweep.py --dir KIND=DIR [--dir KIND=DIR ...] [--min-age-s N]

A SIGKILLed or OOM-killed lane leaves <slug>.dispatched with no done, parked
or LANDED_ sibling, and the tick refuses to relaunch it forever (Tester #2).
A slug is dead only when all of these hold, else it is left alone:
  - no <slug>.done / <slug>.parked / LANDED_<slug> in any dir of its kind
  - every marker is a regular file (not a link) older than --min-age-s
    (covers the gap between the tick's marker and systemd-run)
  - no pid named in a marker or <slug>.pid is a live lane process
  - `systemctl --user is-active dolios-lane-<kind>-<slug>` says inactive or
    failed (any other answer, or no systemctl, holds)
Markers are renamed to <slug>.dispatched.dead-<epoch>, never deleted.
One line per dead lane on stdout: "dead-lane KIND SLUG UNIT-STATE".
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
LANE_CMD = ("integrate_lane", "eval_lane")


def _live_lane_pid(text: str) -> bool:
    for tok in re.findall(r"\b\d{1,9}\b", text):
        try:
            cmd = Path(f"/proc/{tok}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if any(mark in cmd for mark in LANE_CMD):
            return True
    return False


def unit_state(systemctl: str, unit: str) -> str:
    try:
        proc = subprocess.run([systemctl, "--user", "is-active", unit], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return (proc.stdout or "").strip().splitlines()[0] if (proc.stdout or "").strip() else "unknown"


def sweep(dirs: list[tuple[str, Path]], min_age: float, now: float, systemctl: str) -> list[str]:
    out: list[str] = []
    slugs: dict[tuple[str, str], list[Path]] = {}
    for kind, d in dirs:
        if not d.is_dir():
            continue
        for p in d.glob("*.dispatched"):
            slug = p.name[: -len(".dispatched")]
            if SLUG.fullmatch(slug) and slug != "recheck":
                slugs.setdefault((kind, slug), []).append(p)
    for (kind, slug), markers in sorted(slugs.items()):
        kind_dirs = [d for k, d in dirs if k == kind]
        if any((d / n).exists() or (d / n).is_symlink()
               for d in kind_dirs for n in (f"{slug}.done", f"{slug}.parked", f"LANDED_{slug}")):
            continue
        ok = True
        texts = []
        for m in markers:
            try:
                st = os.lstat(m)
                if not stat.S_ISREG(st.st_mode) or st.st_mtime + min_age > now:
                    ok = False
                    break
                texts.append(m.read_text(encoding="utf-8", errors="replace")[:200])
            except OSError:
                ok = False
                break
        if not ok:
            continue
        for d in kind_dirs:
            try:
                texts.append((d / f"{slug}.pid").read_text(encoding="utf-8", errors="replace")[:200])
            except OSError:
                pass
        if any(_live_lane_pid(t) for t in texts):
            continue
        unit = f"dolios-lane-{kind}-{slug}"
        state = unit_state(systemctl, unit)
        if state not in ("inactive", "failed"):
            continue
        for m in markers:
            try:
                m.rename(m.with_name(f"{m.name}.dead-{int(now)}"))
            except OSError:
                pass
        out.append(f"dead-lane {kind} {slug} {state}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", action="append", default=[], help="KIND=DIR")
    ap.add_argument("--min-age-s", type=float, default=900.0)
    ap.add_argument("--now", type=float)
    ap.add_argument("--systemctl", default=os.environ.get("DOLIOS_SYSTEMCTL", "systemctl"))
    args = ap.parse_args(argv)
    dirs = []
    for spec in args.dir:
        kind, sep, path = spec.partition("=")
        if not sep or kind not in ("integrate", "eval") or not path:
            ap.error(f"bad --dir {spec!r}")
        dirs.append((kind, Path(path)))
    now = args.now if args.now is not None else time.time()
    for line in sweep(dirs, args.min_age_s, now, args.systemctl):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
