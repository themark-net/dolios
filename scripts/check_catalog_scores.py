#!/usr/bin/env python3
"""Check that catalog Overall scores equal the weighted S1-S4 sum and tiers match their band.

Overall = 35% S1 + 25% S2 + 25% S3 + 15% S4, rounded half up (CATEGORIZATION.md section 6).
A listed Overall may differ only if the tool is in the "Documented overall adjustments"
table in CATEGORIZATION.md, with the same listed and computed values and a reason.

Also checks the copies of Overall and Tier in data/stages/*.json (catalog_overall,
catalog_tier, tier) and data/tools.json (scores.overall, tier).

Exit 0 when consistent, 1 otherwise.
"""
from __future__ import annotations

import json
import math
import re
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = [Fraction(35, 100), Fraction(25, 100), Fraction(25, 100), Fraction(15, 100)]


def band(overall: int) -> str:
    if overall >= 90:
        return "S"
    if overall >= 80:
        return "A"
    if overall >= 65:
        return "B"
    if overall >= 50:
        return "C"
    return "D"


def weighted(scores: list[int]) -> Fraction:
    return sum(w * s for w, s in zip(WEIGHTS, scores))


def half_up(value: Fraction) -> int:
    return int(math.floor(value + Fraction(1, 2)))


def _int(cell: str) -> int | None:
    m = re.fullmatch(r"\**(\d+)\**", cell.strip())
    return int(m.group(1)) if m else None


def _name(cell: str) -> tuple[str, str]:
    m = re.match(r"\*\*([^*]+)\*\*(.*)", cell.strip())
    if not m:
        return cell.strip(), cell.strip()
    short = m.group(1).strip()
    full = re.sub(r"\s+", " ", f"{short} {m.group(2).strip()}".strip())
    return short, full


def active_catalog_rows(text: str) -> list[dict]:
    rows = []
    in_table = False
    for line in text.splitlines():
        if line.startswith("## Active Catalog"):
            in_table = True
            continue
        if in_table and line.startswith("## "):
            break
        if not in_table or not line.startswith("| **"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 9:
            continue
        short, full = _name(cells[0])
        s = [_int(c) for c in cells[3:7]]
        rows.append({
            "short": short,
            "full": full,
            "scores": s,
            "overall": _int(cells[7]),
            "tier": cells[8].replace("*", "").strip(),
        })
    return rows


def documented_adjustments(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    m = re.search(r"^### Documented overall adjustments\s*$", text, re.M)
    if not m:
        return out
    for line in text[m.end():].splitlines():
        if line.startswith("#"):
            break
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or cells[0] in ("Tool", "") or set(cells[0]) <= {"-", ":"}:
            continue
        short, full = _name(cells[0])
        out[full] = {
            "short": short,
            "listed": _int(cells[1]),
            "computed": _int(cells[2]),
            "reason": cells[3],
        }
    return out


def _adjustment_for(row: dict, adjustments: dict[str, dict]) -> dict | None:
    for key, adj in adjustments.items():
        if key in (row["full"], row["short"]) or adj["short"] == row["short"]:
            return adj
    return None


def check(root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    rows = active_catalog_rows((root / "TOOLS.md").read_text(encoding="utf-8"))
    adjustments = documented_adjustments((root / "CATEGORIZATION.md").read_text(encoding="utf-8"))
    if not rows:
        return ["TOOLS.md: no Active Catalog rows found"]
    expected: dict[str, tuple[int, str]] = {}
    used_adjustments: set[str] = set()
    for row in rows:
        label = row["full"]
        if row["overall"] is None or None in row["scores"]:
            continue
        computed = half_up(weighted(row["scores"]))
        listed = row["overall"]
        adj = _adjustment_for(row, adjustments)
        if listed != computed:
            if adj is None:
                problems.append(
                    f"TOOLS.md {label}: Overall {listed} != weighted {float(weighted(row['scores'])):.2f} "
                    f"(rounded {computed}); no documented adjustment"
                )
            elif adj["listed"] != listed or adj["computed"] != computed or not adj["reason"]:
                problems.append(
                    f"CATEGORIZATION.md adjustment for {label} does not match: table listed "
                    f"{adj['listed']} computed {adj['computed']}, TOOLS.md listed {listed} computed {computed}"
                )
            else:
                used_adjustments.add(label)
        elif adj is not None:
            problems.append(f"CATEGORIZATION.md adjustment for {label} is stale: listed equals computed {computed}")
        want_tier = band(listed)
        if row["tier"] != want_tier:
            problems.append(f"TOOLS.md {label}: Tier {row['tier']} does not match band for Overall {listed} ({want_tier})")
        expected[row["short"]] = (listed, row["tier"])
        expected[row["full"]] = (listed, row["tier"])

    stages = root / "data" / "stages"
    for path in sorted(stages.glob("*.json")) if stages.is_dir() else []:
        if path.name.startswith("_"):
            continue
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(card, dict):
            continue
        exp = expected.get(str(card.get("name") or "").strip())
        if exp is None:
            continue
        rel = path.relative_to(root).as_posix()
        for key in ("catalog_overall",):
            if key in card and str(card[key]).strip() and str(card[key]).strip() != str(exp[0]):
                problems.append(f"{rel}: {key} {card[key]} != TOOLS.md Overall {exp[0]}")
        for key in ("catalog_tier", "tier"):
            if key in card and str(card[key]).strip() and str(card[key]).strip() != exp[1]:
                problems.append(f"{rel}: {key} {card[key]} != TOOLS.md Tier {exp[1]}")

    tj = root / "data" / "tools.json"
    if tj.is_file():
        data = json.loads(tj.read_text(encoding="utf-8"))
        for tool in data.get("tools", []) if isinstance(data, dict) else []:
            exp = expected.get(str(tool.get("name") or "").strip())
            if exp is None:
                continue
            scores = tool.get("scores") or {}
            if "overall" in scores and str(scores["overall"]) != str(exp[0]):
                problems.append(f"data/tools.json {tool.get('name')}: scores.overall {scores['overall']} != TOOLS.md Overall {exp[0]}")
            if tool.get("tier") and str(tool["tier"]).strip() != exp[1]:
                problems.append(f"data/tools.json {tool.get('name')}: tier {tool['tier']} != TOOLS.md Tier {exp[1]}")
    return problems


def main() -> int:
    problems = check()
    if problems:
        print("FAIL check_catalog_scores")
        for p in problems:
            print("  " + p)
        return 1
    print("PASS check_catalog_scores: Overall = weighted S1-S4 (half up); tiers match bands; copies agree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
