#!/usr/bin/env python3
"""Host-side prefetch of a catalog card's pinned upstream tree, before the cage starts.

The lane cage reaches only x.ai and grok.com, so a lane agent cannot clone
upstream code itself. The driver (eval_lane.sh, integrate_lane.sh) runs this on
the host first. It reads `github` and `pin` from the stage card and runs
scripts/quarantine_clone.py with the full pin, which fetches just that commit
(shallow, blobless, no submodules, hooks off, file:// off, https GitHub, GitLab
or Codeberg only), strips agent instruction files, writes QUARANTINE.json and
makes the tree read-only. lane_cage.py mounts the quarantine root read-only and
sets DOLIOS_QUARANTINE_DIR to it, so the agent reads $DOLIOS_QUARANTINE_DIR/<slug>.

Upstream content is untrusted data. This script never reads, runs or prints any
of it. Card strings are shown only after they pass a strict pattern.

  lane_prefetch.py --slug SLUG --card data/stages/SLUG.json [--root DIR]

One line on stdout, and the exit code:
  0  prefetch=ok slug=SLUG head=SHA path=DIR   tree is at DIR = <root>/<slug>
  3  prefetch=skip reason=...              no fetchable git pin: run card-only
  1  prefetch=fail reason=...              fetch was tried and failed or timed out: park (retryable)
  4  prefetch=oversize reason=...          fetch killed over the size cap: park, NOT retryable
  2  bad arguments
A skip, fail or oversize also removes any older tree at <root>/<slug>, so the
cage never shows a tree for a different pin.

The size cap (DOLIOS_PREFETCH_MAX_BYTES, default 512 MiB) is enforced DURING the
fetch: quarantine_clone runs git in its own process group and kills the whole
group once the bytes on disk pass the cap, or after DOLIOS_PREFETCH_TIMEOUT_SECS
(default 900). A timeout parks (exit 1); it never falls back to card-only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import quarantine_clone as qc  # noqa: E402

DEFAULT_MAX_BYTES = 512 * 1024 * 1024
TIMEOUT_SECS = 900
BACKSTOP_SLACK_SECS = 60
ALLOWED_HOSTS = ("github.com", "gitlab.com", "codeberg.org")
HOST_OK = re.compile(r"^[a-z0-9.-]{1,80}$")


def _clean(text: str, limit: int = 160) -> str:
    """One printable ASCII line, so card or git text cannot inject prompt lines."""
    out = "".join(c if 32 <= ord(c) < 127 else "?" for c in str(text))
    return out.strip()[:limit]


def max_bytes() -> int:
    raw = os.environ.get("DOLIOS_PREFETCH_MAX_BYTES", "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_BYTES
    return value if value > 0 else DEFAULT_MAX_BYTES


def timeout_secs() -> float:
    raw = os.environ.get("DOLIOS_PREFETCH_TIMEOUT_SECS", "")
    try:
        value = float(raw)
    except ValueError:
        return float(TIMEOUT_SECS)
    return value if value > 0 else float(TIMEOUT_SECS)


def describe_host(url: str) -> str:
    """The host of a card url for a message: lower-case, no userinfo, no port, printable."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    return host if HOST_OK.match(host) else "unparseable"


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
        host = describe_host(url)
        if not url.lower().startswith("https://"):
            return "skip", "git url not allowed (not https); only https github.com, gitlab.com, codeberg.org", ""
        if host in ALLOWED_HOSTS:
            return ("skip", f"git url form not allowed (host {host}); need a plain lower-case "
                    "https://<host>/<owner>/<repo> with no userinfo, port, query or extra path", "")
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
    cap = max_bytes()
    limit = timeout_secs()
    cmd = [sys.executable, str(SCRIPT_DIR / "quarantine_clone.py"), "--slug", slug, "--url", url,
           "--pin", pin, "--root", str(root), "--max-bytes", str(cap), "--timeout-secs", str(limit)]
    # Backstop: quarantine_clone enforces the cap and the timeout itself, and
    # kills git's process group. This outer deadline only matters if quarantine_clone
    # itself hangs; it kills that process group.
    r = qc.run_group(cmd, env=dict(os.environ), timeout=limit + BACKSTOP_SLACK_SECS)
    if r.reason == "timeout":
        qc.discard(dest)
        return 1, "prefetch=fail reason=fetch timed out"
    if r.returncode == qc.RC_OVERSIZE:
        qc.discard(dest)
        return 4, f"prefetch=oversize reason=over the {cap} byte cap"
    if r.returncode == qc.RC_TIMEOUT:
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
    size = qc.tree_bytes(dest)
    if size > cap:
        qc.discard(dest)
        return 4, f"prefetch=oversize reason=tree is {size} bytes, over the {cap} byte cap"
    return 0, f"prefetch=ok slug={slug} head={head} path={dest}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Host-side pinned prefetch for a lane (data only).")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--card", required=True)
    ap.add_argument("--root", default="", help="quarantine root (default DOLIOS_QUARANTINE_DIR or ~/.cache/dolios/quarantine)")
    args = ap.parse_args(argv)
    root = Path(args.root).expanduser() if args.root else qc.default_root()
    bad = qc.root_refusal(root)
    if bad:
        print(f"prefetch=fail reason={_clean(bad)}")
        return 2
    rc, line = run(args.slug, Path(args.card), root)
    print(line)
    if rc in (1, 2, 4):
        print(line, file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
