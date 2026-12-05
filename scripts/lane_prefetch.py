#!/usr/bin/env python3
"""Host-side prefetch of a catalog card's pinned upstream tree, before the cage starts.

The lane cage reaches only x.ai and grok.com, so a lane agent cannot clone
upstream code itself. The driver (eval_lane.sh, integrate_lane.sh) runs this on
the host first. It reads `github` and `pin` from the stage card and runs
scripts/quarantine_clone.py with the full pin, which fetches just that commit
(shallow, blobless, no submodules, hooks off, file:// off, https GitHub, GitLab
or Codeberg only), strips agent instruction files, writes QUARANTINE.json and
makes the tree read-only. lane_cage.py mounts the quarantine root read-only and
sets PFY_QUARANTINE_DIR to it, so the agent reads $PFY_QUARANTINE_DIR/<slug>.

Upstream content is untrusted data. This script never reads, runs or prints any
of it. Card strings are shown only after they pass a strict pattern.

  lane_prefetch.py --slug SLUG --card data/stages/SLUG.json [--root DIR]

One line on stdout, and the exit code:
  0  prefetch=ok slug=SLUG head=SHA path=DIR   tree is at DIR = <root>/<slug>
  3  prefetch=skip reason=...              no fetchable git pin: run card-only
  1  prefetch=fail reason=...              fetch was tried and failed: park
  2  bad arguments
A skip or fail also removes any older tree at <root>/<slug>, so the cage never
shows a tree for a different pin.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import quarantine_clone as qc  # noqa: E402

HOST_RE = re.compile(r"^https://([a-z0-9.-]{1,80})(?:[:/]|$)", re.IGNORECASE)
DEFAULT_MAX_BYTES = 512 * 1024 * 1024
TIMEOUT_SECS = 900


def _clean(text: str, limit: int = 160) -> str:
    """One printable ASCII line, so card or git text cannot inject prompt lines."""
    out = "".join(c if 32 <= ord(c) < 127 else "?" for c in str(text))
    return out.strip()[:limit]


def tree_bytes(root: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def max_bytes() -> int:
    raw = os.environ.get("PFY_PREFETCH_MAX_BYTES", "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_BYTES
    return value if value > 0 else DEFAULT_MAX_BYTES


def classify(card_path: Path) -> tuple[str, str, str]:
    """Return ("fetch", url, pin) or ("skip", reason, "")."""
    try:
        card = json.loads(card_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "skip", "card unreadable", ""
    if not isinstance(card, dict):
        return "skip", "card is not an object", ""
    url = card.get("github")
    pin = card.get("pin")
    if not isinstance(url, str) or not url.strip():
        return "skip", "card has no git url", ""
    url = url.strip()
    if not qc.URL_RE.match(url):
        m = HOST_RE.match(url)
        host = m.group(1).lower() if m else "unparseable"
        return "skip", f"git host not allowed ({host}); only github.com, gitlab.com, codeberg.org", ""
    if not isinstance(pin, str) or not pin.strip():
        return "skip", "card has no pin", ""
    pin = pin.strip()
    if not qc.FULL_PIN_RE.match(pin):
        return "skip", "pin is not a full 40-hex commit", ""
    return "fetch", url, pin


def run(slug: str, card_path: Path, root: Path) -> tuple[int, str]:
    if not qc.SLUG_RE.match(slug):
        return 2, "prefetch=fail reason=bad slug"
    dest = root / slug
    kind, a, b = classify(card_path)
    if kind == "skip":
        qc.discard(dest)
        return 3, f"prefetch=skip reason={a}"
    url, pin = a, b
    cmd = [sys.executable, str(SCRIPT_DIR / "quarantine_clone.py"), "--slug", slug, "--url", url,
           "--pin", pin, "--root", str(root)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SECS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        qc.discard(dest)
        return 1, "prefetch=fail reason=fetch timed out"
    if r.returncode != 0:
        qc.discard(dest)
        why = _clean((r.stderr.strip().splitlines() or ["no message"])[-1])
        return 1, f"prefetch=fail reason=quarantine_clone exit {r.returncode}: {why}"
    manifest = dest / "QUARANTINE.json"
    try:
        head = json.loads(manifest.read_text(encoding="utf-8")).get("head", "")
    except (OSError, UnicodeError, json.JSONDecodeError):
        head = ""
    if head != pin:
        qc.discard(dest)
        return 1, "prefetch=fail reason=manifest head does not match the pin"
    size = tree_bytes(dest)
    if size > max_bytes():
        qc.discard(dest)
        return 1, f"prefetch=fail reason=tree is {size} bytes, over the {max_bytes()} byte cap"
    return 0, f"prefetch=ok slug={slug} head={head} path={dest}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Host-side pinned prefetch for a lane (data only).")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--card", required=True)
    ap.add_argument("--root", default="", help="quarantine root (default PFY_QUARANTINE_DIR or ~/.cache/pfy/quarantine)")
    args = ap.parse_args(argv)
    root = Path(args.root).expanduser() if args.root else qc.default_root()
    if not root.is_absolute():
        print("prefetch=fail reason=quarantine root must be an absolute path")
        return 2
    rc, line = run(args.slug, Path(args.card), root)
    print(line)
    if rc in (1, 2):
        print(line, file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
