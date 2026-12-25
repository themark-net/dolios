#!/usr/bin/env python3
"""Write the needs-mark queue. Same inputs, same bytes.

The queue is operator state, so it never goes in the public repo. Default
output: $DOLIOS_OPS_ROOT/eval/catalog-queue/needs-mark.tsv, or
tmp/ops/eval/catalog-queue/needs-mark.tsv (gitignored) when DOLIOS_OPS_ROOT is
unset. --out overrides both.

Columns: slug, kind, reason, evidence, since.

Only hard stops are listed (operator decision 2026-11-10, 7:04am PT: rules
move cards, nobody signs off). kind is hard-stop and reason starts with the
rule ID from data/promotion-rules.json:
  HS-live-money, HS-release-deploy, HS-secrets, HS-runtime-takeover,
  HS-gpu-unapproved, HS-pull-over-25gb-unapproved.
Hard stops read structured card fields (risk_class, planned or observed
actions, explicit GPU requests, measured download sizes), evaluated for host
promotion (I3). At host promotion a category whose structured field is absent
falls back to card prose, so such a card still writes a row. A card's optional
hard_stop_scope string is appended to the reason, so the row names the one
action still waiting (for example "real install only"). The scope is also
enforced: a host-only scope does not block a sandboxed eval launch.
approvals.tsv rows clear a stop for their slug and category, at the stage
they name (a legacy row with no stage clears every stage).

A slug in exclusions.tsv is closed and never launches. It gets no hard-stop
approval row. Two non-approval kinds keep closed facts visible:
  capacity-exclusion  the exclusion reason says the artifact does not fit
                      the host memory or VRAM budget (clef-2,
                      tencent-hy4-1-flash). Not an approval ask.
  closed-hard-stop    the closed card carries a structured live-money,
                      release-deploy, secrets, or runtime-takeover stop
                      (antigravity-manager, risk_class secrets).
Rows are deduped by slug+kind+reason.

since is the UTC date the row first appeared. Regenerating keeps the since
of a row already in the output file (matched by slug, kind, and rule ID or
reason), and stamps today's UTC date on a new row. DOLIOS_NEEDS_TODAY
overrides today in tests.
Atomic replace. No write when the bytes already match.
"""
from __future__ import annotations

import argparse
import os
import re
from datetime import datetime, timezone
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.catalog_auto_raise import (  # noqa: E402
    load_approvals,
    hard_stops,
)
from scripts.catalog_eval_queue import load_exclusions  # noqa: E402
from scripts.ops_paths import NEEDS_MARK_REL, ops_path  # noqa: E402

HEADER = ("slug", "kind", "reason", "evidence", "since")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
MARK_RE = re.compile(r"\b(mark|operator|maintainer)\b", re.IGNORECASE)
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ROW_RE = re.compile(r"^\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*$")


class NeedsError(Exception):
    """A named failure. The output file is left untouched."""


def cell(value: str) -> str:
    return " ".join(value.replace("\t", " ").split())


def evidence_for(root: Path, path: Path) -> str:
    """Repo-relative path when the file lives in the repo. Never an absolute host path."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return f"parked/{path.name}"


def _since_text(text: str) -> str:
    match = DATE_RE.search(text)
    return match.group(1) if match else "-"


CAPACITY_RE = re.compile(r"carve-out|vram|ram\+vram|does not fit|out of memory", re.IGNORECASE)
CLOSED_STOPS = ("HS-live-money", "HS-release-deploy", "HS-secrets", "HS-runtime-takeover")


def is_capacity_exclusion(reason: str) -> bool:
    """True when an exclusion reason is a host capacity limit, not an approval ask."""
    return bool(CAPACITY_RE.search(reason))


def utc_today() -> str:
    override = os.environ.get("DOLIOS_NEEDS_TODAY", "").strip()
    if override:
        return override
    return datetime.now(timezone.utc).date().isoformat()


def row_key(row) -> tuple[str, str, str]:
    reason = row[2]
    head = reason.split(":", 1)[0]
    return (row[0], row[1], head if head.startswith("HS-") else reason)


def previous_since(dest: Path) -> dict:
    """since values already written in dest, by row key. Only ISO dates count."""
    found: dict = {}
    if not dest.is_file():
        return found
    try:
        lines = dest.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return found
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != 5:
            continue
        row = tuple(parts)
        if DATE_RE.fullmatch(parts[4].strip()):
            found.setdefault(row_key(row), parts[4].strip())
    return found


def stamp_since(rows, previous: dict, today: str):
    out = []
    for row in rows:
        since = previous.get(row_key(row), today)
        out.append((row[0], row[1], row[2], row[3], since))
    return out


def _load_cards(stages: Path) -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    if not stages.is_dir():
        raise NeedsError(f"missing-stages: {stages}")
    for path in sorted(stages.glob("*.json")):
        if not path.is_file() or path.name.startswith("_"):
            continue
        import json
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise NeedsError(f"malformed-card: {path.name}: {exc}") from exc
        if not isinstance(card, dict):
            raise NeedsError(f"malformed-card: {path.name}: top level is not an object")
        rows.append((path.stem, card))
    return rows


def collect(
    stages: Path,
    exclusions: Path,
    report: Path,
    parked_roots: list[Path],
    root: Path,
) -> list[tuple[str, str, str, str, str]]:
    cards = _load_cards(stages)
    try:
        approvals = load_approvals(root)
    except Exception as exc:
        raise NeedsError(f"approvals: {exc}") from exc
    excluded: dict[str, str] = {}
    if exclusions.is_file():
        try:
            excluded = load_exclusions(exclusions)
        except Exception as exc:
            raise NeedsError(f"exclusions: {exc}") from exc
    rows: list[tuple[str, str, str, str, str]] = []
    by_slug = dict(cards)
    for slug, card in cards:
        if slug in excluded:
            continue
        scope = card.get("hard_stop_scope")
        for rid, detail in hard_stops(card, approvals.get(slug, frozenset()), target="I3", mode="apply", root=root):
            if isinstance(scope, str) and scope.strip():
                detail = f"{detail}; {scope.strip()}"
            rows.append((slug, "hard-stop", cell(f"{rid}: {detail}"), f"data/stages/{slug}.json", "-"))
    if exclusions.is_file():
        evidence = evidence_for(root, exclusions)
        for slug in sorted(excluded):
            reason = excluded[slug]
            if is_capacity_exclusion(reason):
                rows.append((slug, "capacity-exclusion", cell(f"capacity exclusion, not an approval ask: {reason}"), evidence, "-"))
            card = by_slug.get(slug)
            if card is None:
                continue
            for rid, detail in hard_stops(card, approvals.get(slug, frozenset()), target="I3", mode="apply", root=root):
                if rid in CLOSED_STOPS:
                    rows.append((slug, "closed-hard-stop", cell(f"{rid}: {detail}; closed in exclusions.tsv"), f"data/stages/{slug}.json", "-"))
    deduped: list[tuple[str, str, str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        key = (row[0], row[1], row[2])
        if key in seen:
            continue
        if not SLUG_RE.match(row[0]):
            continue
        seen.add(key)
        deduped.append(row)
    deduped.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
    return deduped


def render(rows: list[tuple[str, str, str, str, str]]) -> bytes:
    lines = ["\t".join(HEADER)]
    for row in rows:
        lines.append("\t".join(row))
    return ("\n".join(lines) + "\n").encode("utf-8")


def publish(dest: Path, payload: bytes) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.read_bytes() == payload:
        return False
    fd, name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=dest.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write needs-mark.tsv from cards, exclusions, mismatches, and parked lanes.")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--stages", default="")
    parser.add_argument("--exclusions", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--parked", action="append", default=[], help="Directory of <slug>.parked markers. Repeatable.")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()

    def pick(text: str, default: Path) -> Path:
        if not text:
            return default
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = root / path
        return path

    stages = pick(args.stages, root / "data" / "stages")
    exclusions = pick(args.exclusions, root / "eval" / "catalog-queue" / "exclusions.tsv")
    report = pick(args.report, root / "eval" / "catalog-verdicts" / "CEILING-MISMATCHES.md")
    dest = pick(args.out, ops_path(NEEDS_MARK_REL, root))
    parked = [Path(item).expanduser() for item in args.parked]
    try:
        rows = collect(stages, exclusions, report, parked, root)
        payload = render(stamp_since(rows, previous_since(dest), utc_today()))
        changed = publish(dest, payload)
    except NeedsError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    count = payload.count(b"\n") - 1
    print(f"{'wrote' if changed else 'unchanged'} {count} {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
