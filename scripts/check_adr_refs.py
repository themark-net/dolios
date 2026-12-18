#!/usr/bin/env python3
"""Check that ADR status is enforced by machine, not memory.

1. Status agreement: each docs/adr/NNNN-*.md Status header and its row in
   docs/adr/README.md must agree on whether the ADR is superseded, and on the
   successor ID when it is. Rows are matched by linked file name, because two
   ADRs share the ID 0012.
2. Superseded citations: a card (data/stages/*.json), a rule
   (data/promotion-rules.json), a TOOLS.md row, a supersede-watchlist entry,
   or a doc that cites a fully superseded ADR must also cite its successor.
   A partly superseded ADR (status starts with Accepted, e.g. ADR-0011
   "inference spine superseded by 0014") is not enforced here.
3. ADR-cited ceilings: a card whose tier_ceiling is below the ceiling its
   catalog tier gives by rule (S I3, A/B I1, C I0) and that cites an ADR must
   carry a machine-readable "ceiling_scope" object:
     {"adr": "ADR-0013", "scope": "<what the ADR limits>", "caps": "I2"}
   or a non-empty "ceiling_reason" string that cites the ADR.

Historical records (eval/, pipelines/, docs/automation/) are not scanned.
Exit 0 when clean, 1 when problems are found.

  python3 scripts/check_adr_refs.py [--root DIR]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR_DIR = "docs/adr"
INDEX = "docs/adr/README.md"
TIER_CEILING = {"S": "I3", "A": "I1", "B": "I1", "C": "I0"}
DOC_SUFFIXES = {".md"}
SKIP_PREFIXES = ("docs/adr/", "eval/", "pipelines/", "docs/automation/", "tmp/")
CITE = re.compile(r"adr[-_ ]?(\d{4})", re.I)
SUPERSEDED_BY = re.compile(r"superseded\s+by\s*\**\s*(?:\[)?(?:ADR-)?(\d{4})", re.I)
STATUS_LINE = re.compile(r"^\s*(?:-\s*)?\**Status:?\**\s*:?\s*(.+)$", re.I | re.M)


def _rank(stage: object) -> int:
    if isinstance(stage, str) and len(stage) == 2 and stage[0] == "I" and stage[1].isdigit():
        return int(stage[1])
    return -1


def _clean(text: str) -> str:
    return text.replace("*", "").strip()


def load_adrs(root: Path) -> tuple[dict[str, dict], list[str]]:
    """Map file name -> {id, status, superseded, successor}. Also index problems."""
    problems: list[str] = []
    adrs: dict[str, dict] = {}
    adr_dir = root / ADR_DIR
    for path in sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        m = STATUS_LINE.search(text)
        status = _clean(m.group(1)) if m else ""
        if not m:
            problems.append("%s: no Status header" % path.name)
        sup = status.lower().startswith("superseded")
        succ = SUPERSEDED_BY.search(status)
        adrs[path.name] = {
            "id": path.name[:4],
            "status": status,
            "superseded": sup,
            "successor": succ.group(1) if (sup and succ) else None,
        }
        if sup and not succ:
            problems.append("%s: status is Superseded but names no successor" % path.name)
    index = root / INDEX
    if not index.is_file():
        return adrs, problems + ["%s: missing" % INDEX]
    seen: set[str] = set()
    for line in index.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ["):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        link = re.search(r"\]\(([^)]+\.md)\)", cells[0])
        if not link or len(cells) < 3:
            continue
        fname = Path(link.group(1)).name
        seen.add(fname)
        if fname not in adrs:
            problems.append("%s: index row links missing file %s" % (INDEX, fname))
            continue
        istatus = _clean(cells[2])
        isup = istatus.lower().startswith("superseded")
        a = adrs[fname]
        if isup != a["superseded"]:
            problems.append(
                "%s: index status %r disagrees with file status %r" % (fname, istatus, a["status"])
            )
            continue
        if isup:
            isucc = SUPERSEDED_BY.search(istatus)
            if not isucc or isucc.group(1) != a["successor"]:
                problems.append(
                    "%s: index successor %r disagrees with file successor %r"
                    % (fname, isucc.group(1) if isucc else None, a["successor"])
                )
    for fname in sorted(set(adrs) - seen):
        problems.append("%s: %s has no index row" % (fname, INDEX))
    return adrs, problems


def superseded_ids(adrs: dict[str, dict]) -> dict[str, str | None]:
    """ADR id -> successor, only for ids whose every file is fully superseded."""
    by_id: dict[str, list[dict]] = {}
    for a in adrs.values():
        by_id.setdefault(a["id"], []).append(a)
    out: dict[str, str | None] = {}
    for aid, items in by_id.items():
        if all(i["superseded"] for i in items):
            out[aid] = items[0]["successor"]
    return out


def cited(text: str) -> set[str]:
    return {m.group(1) for m in CITE.finditer(text)}


def _citation_problems(where: str, text: str, sup: dict[str, str | None]) -> list[str]:
    ids = cited(text)
    out = []
    for aid in sorted(ids & set(sup)):
        succ = sup[aid]
        if succ and succ not in ids:
            out.append("%s: cites superseded ADR-%s without its successor ADR-%s" % (where, aid, succ))
    return out


def _strings(obj: object) -> list[str]:
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return [obj] if isinstance(obj, str) else []


def check(root: Path) -> list[str]:
    adrs, problems = load_adrs(root)
    sup = superseded_ids(adrs)

    stages = root / "data" / "stages"
    for path in sorted(stages.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append("%s: unreadable card: %s" % (path.name, exc))
            continue
        if not isinstance(card, dict):
            continue
        rel = "data/stages/%s" % path.name
        text = "\n".join(_strings(card))
        problems.extend(_citation_problems(rel, text, sup))
        tier = card.get("catalog_tier") or card.get("tier")
        ceiling = card.get("tier_ceiling")
        rule = TIER_CEILING.get(str(tier).strip().upper()) if tier else None
        ids = cited(text)
        if (
            rule
            and _rank(ceiling) >= 0
            and _rank(ceiling) < _rank(rule)
            and ids
        ):
            scope = card.get("ceiling_scope")
            reason = card.get("ceiling_reason")
            ok = (
                isinstance(scope, dict)
                and isinstance(scope.get("adr"), str)
                and bool(cited(scope["adr"]))
                and isinstance(scope.get("scope"), str)
                and scope["scope"].strip() != ""
                and scope.get("caps") == ceiling
            ) or (isinstance(reason, str) and bool(cited(reason)))
            if not ok:
                problems.append(
                    "%s: tier_ceiling %s is below the rule ceiling %s (tier %s) and the card cites %s, "
                    "but has no ceiling_scope {adr, scope, caps=%s} or ceiling_reason citing an ADR"
                    % (rel, ceiling, rule, tier, ", ".join("ADR-" + i for i in sorted(ids)), ceiling)
                )

    for rel in ("data/promotion-rules.json", "data/supersede-watchlist.json", "TOOLS.md"):
        p = root / rel
        if p.is_file():
            problems.extend(_citation_problems(rel, p.read_text(encoding="utf-8", errors="replace"), sup))
    for p in sorted((root / "data").glob("*.json")):
        rel = "data/%s" % p.name
        if rel in ("data/promotion-rules.json", "data/supersede-watchlist.json"):
            continue
        problems.extend(_citation_problems(rel, p.read_text(encoding="utf-8", errors="replace"), sup))

    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix not in DOC_SUFFIXES:
            continue
        rel = p.relative_to(root).as_posix()
        if rel.startswith(SKIP_PREFIXES) or rel == "TOOLS.md" or "/node_modules/" in rel:
            continue
        if "/skills-external/" in rel or rel.startswith("gui/operator/frontend/vendor/"):
            continue
        problems.extend(_citation_problems(rel, p.read_text(encoding="utf-8", errors="replace"), sup))
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ADR status and citation check.")
    ap.add_argument("--root", default=str(ROOT))
    args = ap.parse_args(argv)
    problems = check(Path(args.root).resolve())
    for item in problems:
        print("FAIL " + item)
    if problems:
        print("check_adr_refs: %d problem(s)" % len(problems))
        return 1
    print("check_adr_refs: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
