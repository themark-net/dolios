#!/usr/bin/env python3
"""Fail when tracked paths or file contents still use the pre-Dolios names.

The product token is matched in any case. The servant token is matched only
when not preceded by a letter, so ordinary words stay intact.
docs/REBRAND-EXCEPTIONS.md lists allowed paths in the machine-readable section,
one glob or path per line.

Usage: python3 scripts/check_legacy_names.py [--root DIR]
Exit 0 when clean, 1 when hits remain, 2 on a usage or git error.
"""
from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

# Built from parts so this file does not contain the tokens it searches for.
_PRODUCT = "p" + "fy"
_HOUSE = "dea" + "nery"
_SERVANT = "men" + "tat"
_BUMP = "pim" + "ply"

CONTENT_RES = (
    re.compile(_PRODUCT, re.I),
    re.compile(_HOUSE, re.I),
    re.compile(_BUMP, re.I),
    re.compile(r"(?<![A-Za-z])" + _SERVANT, re.I),
)
PATH_RE = re.compile(
    r"%s|%s|%s|(^|[^A-Za-z])%s" % (_PRODUCT, _HOUSE, _BUMP, _SERVANT),
    re.I,
)


def git_files(root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip() or "git ls-files failed")
    return [item for item in proc.stdout.decode("utf-8", "replace").split("\0") if item]


def exception_patterns(root: Path) -> list[str]:
    path = root / "docs" / "REBRAND-EXCEPTIONS.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    marker = "## Machine-readable"
    if marker not in text:
        return []
    section = text.split(marker, 1)[1]
    section = re.split(r"\n## ", section, maxsplit=1)[0]
    patterns = []
    for raw in section.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("```") or line.startswith("---"):
            continue
        if line.startswith("- "):
            line = line[2:].strip()
        if line:
            patterns.append(line)
    return patterns


def is_exempt(rel: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if rel == pattern or fnmatch.fnmatchcase(rel, pattern):
            return True
    return False


def content_hits(text: str) -> list[tuple[int, str]]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if any(pattern.search(line) for pattern in CONTENT_RES):
            found.append((number, line))
    return found


def check(root: Path) -> list[str]:
    patterns = exception_patterns(root)
    problems = []
    for rel in git_files(root):
        if is_exempt(rel, patterns):
            continue
        if PATH_RE.search(rel):
            problems.append("%s: path contains a legacy name" % rel)
        path = root / rel
        if path.is_symlink() or not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            problems.append("%s: unreadable (%s)" % (rel, exc))
            continue
        if b"\0" in data[:8192]:
            low = data.lower()
            if any(token.encode() in low for token in (_PRODUCT, _HOUSE, _BUMP, _SERVANT)):
                problems.append("%s: binary contains a legacy name" % rel)
            continue
        text = data.decode("utf-8", "replace")
        for number, line in content_hits(text):
            shown = line.strip()
            if len(shown) > 180:
                shown = shown[:180] + "..."
            problems.append("%s:%s: %s" % (rel, number, shown))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail when pre-Dolios names remain in the tracked tree.")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    try:
        problems = check(root)
    except RuntimeError as exc:
        print("check_legacy_names: %s" % exc, file=sys.stderr)
        return 2
    if problems:
        for line in problems[:200]:
            print("FAIL %s" % line)
        if len(problems) > 200:
            print("FAIL ... %s more" % (len(problems) - 200))
        return 1
    print("PASS check_legacy_names")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
