#!/usr/bin/env python3
"""Tick re-run of flagged integrate main checks (needs-main-check, main-check-failed).

  integrate_main_recheck.py --repo WT --state STATE/integrate [--cap 3] [--backoff-hours 24] [--now EPOCH]

For each <slug>.needs-main-check or <slug>.main-check-failed in STATE: hold
while now < last try + backoff; past --cap tries, print one ALERT and stop
retrying. Otherwise run scripts/integrate_main_check.py at the tick
worktree's HEAD (it must be on origin/main) with a fresh nonce. A pass
writes eval/integrate/<slug>/receipt.json there, clears the flags, and
prints "main-check-pass <slug> <sha>" (the tick's LANDED apply and
commit_generated pick the receipt up). A fail rewrites the flag and prints
an ALERT line, which the tick puts in its journal and status. The cap
is sticky per pinned check: it resets when the registry sha256 for the slug
changes, or by deleting STATE/integrate/<slug>.main-check-{tries,last,capped}.
A pass appends "<slug> <nonce>" to STATE/integrate/land-nonces.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from state_write import safe_append, safe_write  # noqa: E402

FLAGS = ("needs-main-check", "main-check-failed")
# Written by the lane before its land, cleared once the check outcome (or the
# LANDED mirror) is recorded. One older than this means the lane died between
# land and check (fix-3 FU F6).
PENDING = "main-check-pending"
PENDING_STALE_S = 2 * 3600
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,80}")


def _read_int(path: Path) -> int:
    try:
        return max(0, int(path.read_text(encoding="utf-8").split()[0]))
    except (OSError, ValueError, IndexError):
        return 0


def _pin(repo: Path, slug: str) -> str:
    """The registry's pinned sha256 for slug, or "-"."""
    try:
        data = json.loads((repo / "data" / "main-checks.json").read_text(encoding="utf-8"))
        pin = data["checks"][slug]["sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return "-"
    return pin if isinstance(pin, str) and re.fullmatch(r"[0-9a-f]{64}", pin) else "-"


def run(repo: Path, state: Path, now: float, cap: int, backoff_h: float) -> list[str]:
    out: list[str] = []
    if not state.is_dir():
        return out
    slugs = {p.name.rsplit(".", 1)[0] for flag in FLAGS for p in state.glob(f"*.{flag}")
             if not p.is_symlink()}
    for p in state.glob(f"*.{PENDING}"):
        try:
            st = p.lstat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_mtime + PENDING_STALE_S <= now:
            slugs.add(p.name[: -len(PENDING) - 1])
    slugs = sorted(slugs)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    for slug in slugs:
        if SLUG.fullmatch(slug) is None:
            continue
        tries_path = state / f"{slug}.main-check-tries"
        last_path = state / f"{slug}.main-check-last"
        capped = state / f"{slug}.main-check-capped"
        # The cap is per pinned check: a new sha256 in data/main-checks.json
        # (a fixed check) resets tries, last and the capped marker.
        pin = _pin(repo, slug)
        pin_path = state / f"{slug}.main-check-pin"
        try:
            old_pin = pin_path.read_text(encoding="utf-8").strip()
        except OSError:
            old_pin = ""
        if old_pin != pin:
            for p in (tries_path, last_path, capped):
                p.unlink(missing_ok=True)
            safe_write(pin_path, pin + "\n")
        tries = _read_int(tries_path)
        last = _read_int(last_path)
        flag = next((f for f in FLAGS if (state / f"{slug}.{f}").is_file()), PENDING)
        if tries >= cap:
            if not capped.exists():
                safe_write(capped, f"{int(now)}\n")
                out.append(f"ALERT main-check {slug} {flag}: gave up after {tries} tries; needs the operator")
            else:
                out.append(f"hold main-check {slug} cap")
            continue
        if last and now < last + backoff_h * 3600:
            out.append(f"hold main-check {slug} backoff")
            continue
        tries += 1
        safe_write(tries_path, f"{tries}\n")
        safe_write(last_path, f"{int(now)}\n")
        receipt = repo / "eval" / "integrate" / slug / "receipt.json"
        nonce = secrets.token_hex(16)
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent / "integrate_main_check.py"),
             "--root", str(repo), "--slug", slug, "--receipt", str(receipt),
             "--expect-sha", head or "none", "--nonce", nonce],
            capture_output=True, text=True, timeout=600)
        line = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
        why = line[-1] if line else f"exit-{proc.returncode}"
        if proc.returncode == 0:
            safe_append(state / "land-nonces", f"{slug} {nonce}")
            for f in (*FLAGS, PENDING):
                (state / f"{slug}.{f}").unlink(missing_ok=True)
            for p in (tries_path, last_path, capped, pin_path):
                p.unlink(missing_ok=True)
            out.append(f"main-check-pass {slug} {head}")
            continue
        new_flag = "needs-main-check" if proc.returncode == 3 else "main-check-failed"
        for f in (*FLAGS, PENDING):
            if f != new_flag:
                (state / f"{slug}.{f}").unlink(missing_ok=True)
        safe_write(state / f"{slug}.{new_flag}", f"{head} {why}\n")
        out.append(f"ALERT main-check {slug} {new_flag} try {tries}/{cap}: {why}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--cap", type=int, default=3)
    ap.add_argument("--backoff-hours", type=float, default=24.0)
    ap.add_argument("--now", type=float)
    args = ap.parse_args(argv)
    now = args.now if args.now is not None else time.time()
    for line in run(Path(os.path.realpath(args.repo)), Path(args.state), now, args.cap, args.backoff_hours):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
