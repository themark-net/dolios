#!/usr/bin/env python3
"""Landing path allowlist for catalog lane results (fix 2).

A lane agent reads hostile text. Whatever it commits must stay inside its
own slug's data, or it goes to the full Tester + Reviewer gate instead of
main. The driver runs this before it executes anything from the lane
worktree on the host, and before land.

  eval:      eval/evals/<slug>/**, data/stages/<slug>.json,
             examples/x-intake-local/smoke_<slug_>.py
             and smoke_<slug_>_<digits>.py
  integrate: eval/integrate/<slug>/**, data/stages/<slug>.json,
             the same smoke names. smoke_foo_bar.py is not slug foo.
  supersede: data/supersede-watchlist.json

Always parked, whatever the kind: scripts/, dolioslib/, bootstrap/, harness/,
ci/, .github/, ops/, tests/, Makefile, install.sh, pyproject.toml, dolios,
any SKILL.md, AGENTS.md, CLAUDE.md, GEMINI.md, .cursor/, .grok/, .claude/;
symlinks; a new file with the executable bit; a mode or type change,
including on an allowlisted file. A plain delete of an allowlisted file
is committed. So is a rename that stays inside the allowlist.

  python3 scripts/lane_path_guard.py --kind eval --slug foo --wt WT [--base origin/main]

Exit 0 allowed (prints "ok N paths"), 3 park for the full gate (prints each
path and why), 2 usage or git error.
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import posixpath
import re
import stat
import subprocess
import sys
from pathlib import Path

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
PARK_PREFIXES = ("scripts/", "dolioslib/", "bootstrap/", "harness/", "ci/", ".github/", "ops/", "tests/",
                 ".cursor/", ".grok/", ".claude/", "gui/", "dolios/", "tools/", "config/")
PARK_FILES = frozenset({"Makefile", "install.sh", "pyproject.toml", "dolios", "AGENTS.md", "CLAUDE.md",
                        "GEMINI.md", ".gitattributes", ".gitmodules", ".gitignore",
                        # Main-check registry: it pins scripts/main_checks/<slug>.py by sha256.
                        "data/main-checks.json"})
PARK_BASENAMES = frozenset({"SKILL.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules",
                            "copilot-instructions.md"})


def _canonical(rel: str) -> str | None:
    """rel when it is already a plain relative path, else None.

    Checked before any prefix or allowlist match, so eval//integrate/..,
    ./eval/integrate/.., ../x, /abs and backslash forms cannot slip past a
    startswith() test.
    """
    if not rel or "\\" in rel or "\0" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    if posixpath.normpath(rel) != rel:
        return None
    return rel


def _smoke_ok(rel: str, slug: str) -> bool:
    """Exact smoke_<slug>.py, or smoke_<slug>_<digits...>.py. Not a longer slug."""
    under = slug.replace("-", "_").replace(".", "_")
    directory, _, name = rel.rpartition("/")
    if directory != "examples/x-intake-local" or not name.endswith(".py"):
        return False
    if name == f"smoke_{under}.py":
        return True
    head = f"smoke_{under}_"
    if not name.startswith(head):
        return False
    middle = name[len(head):-3]
    # ASCII digits only. str.isdigit() accepts superscript and Arabic-Indic digits.
    return re.fullmatch(r"[0-9]+", middle) is not None


def allow_globs(kind: str, slug: str) -> list[str]:
    under = slug.replace("-", "_").replace(".", "_")
    smoke = [f"examples/x-intake-local/smoke_{under}.py"]
    if kind == "eval":
        return [f"eval/evals/{slug}/**", f"data/stages/{slug}.json", *smoke]
    if kind == "integrate":
        return [f"eval/integrate/{slug}/**", f"data/stages/{slug}.json", *smoke]
    if kind == "supersede":
        return ["data/supersede-watchlist.json"]
    raise ValueError(kind)


# Any path some lane kind may write for some slug: the union of allow_globs
# over every kind and slug. Registry main checks never see these paths.
_ANY_EDITABLE = re.compile(
    r"(eval/evals/[^/]+/.+|eval/integrate/[^/]+/.+|data/stages/[^/]+\.json"
    r"|examples/x-intake-local/smoke_[^/]+\.py|data/supersede-watchlist\.json)")


def lane_editable_any(rel: str) -> bool:
    """True when any lane kind could change REL for some slug."""
    return _ANY_EDITABLE.fullmatch(rel) is not None


def _match(rel: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        return rel.startswith(pattern[:-2])
    return fnmatch.fnmatchcase(rel, pattern) and "/" not in rel[len(pattern.split("*")[0]):]


def classify(kind: str, slug: str, changes: list[tuple[str, str, str]]) -> list[str]:
    """changes: (status, old_mode_new_mode_or_type, path). Returns park reasons."""
    reasons = []
    globs = allow_globs(kind, slug)
    for status, mode, rel in changes:
        canon = _canonical(rel)
        if canon is None:
            reasons.append(f"{rel}: not a canonical repo path (full gate)")
            continue
        rel = canon
        base = rel.rsplit("/", 1)[-1]
        if rel.startswith(PARK_PREFIXES) or rel in PARK_FILES:
            reasons.append(f"{rel}: protected path (full gate)")
            continue
        if base == "run-on-main.sh":
            # It writes the main-run receipt once on main, so a lane never
            # adds, edits, renames or deletes one (fix-3 FU F3).
            reasons.append(f"{rel}: run-on-main.sh is trusted (full gate)")
            continue
        if base in PARK_BASENAMES:
            reasons.append(f"{rel}: agent instruction file (full gate)")
            continue
        if mode == "120000":
            reasons.append(f"{rel}: symlink (full gate)")
            continue
        if _smoke_ok(rel, slug):
            continue
        if not any(_match(rel, g) for g in globs):
            reasons.append(f"{rel}: outside the {kind} allowlist for {slug} (full gate)")
    return reasons


def changed(wt: Path, base: str) -> list[tuple[str, str, str]]:
    mb = subprocess.run(["git", "-C", str(wt), "merge-base", base, "HEAD"], capture_output=True, text=True)
    if mb.returncode != 0:
        raise RuntimeError(f"merge-base failed: {mb.stderr.strip()}")
    r = subprocess.run(["git", "-C", str(wt), "diff", "--raw", "--no-renames", "-z", mb.stdout.strip(), "HEAD"],
                       capture_output=True, check=True)
    out = []
    parts = r.stdout.split(b"\0")
    i = 0
    while i < len(parts) - 1:
        meta = parts[i].decode()
        path = parts[i + 1].decode("utf-8", "surrogateescape")
        i += 2
        if not meta.startswith(":"):
            continue
        fields = meta[1:].split()
        new_mode = fields[1]
        status = fields[4]
        out.append((status, new_mode, path))
    # Uncommitted or untracked files are also lane output.
    st = subprocess.run(["git", "-C", str(wt), "status", "--porcelain", "-z", "--untracked-files=all"],
                        capture_output=True, check=True).stdout.split(b"\0")
    for entry in st:
        if len(entry) > 3:
            out.append(("W", "", entry[3:].decode("utf-8", "surrogateescape")))
    return out


def _is_scratch(rel: str) -> bool:
    """Lane tickets and ops notes live under tmp/ and are not verdict dirt."""
    return rel == "tmp" or rel.startswith("tmp/")


def porcelain_records(wt: Path) -> list[tuple[str, str, str]]:
    """porcelain=v1 -z rows: (XY, path, other).

    other is the source path of a rename or copy. The header path is the
    destination. Both sides are kept so neither can hide a protected path.
    """
    raw = subprocess.run(
        ["git", "-C", str(wt), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        capture_output=True, check=True,
    ).stdout
    parts = raw.split(b"\0")
    records: list[tuple[str, str, str]] = []
    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if len(entry) < 4:
            continue
        xy = entry[:2].decode("ascii", "replace")
        path = entry[3:].decode("utf-8", "surrogateescape")
        other = ""
        if "R" in xy or "C" in xy:
            if index >= len(parts):
                break
            other = parts[index].decode("utf-8", "surrogateescape")
            index += 1
        records.append((xy, path, other))
    return records


def porcelain_paths(wt: Path) -> list[str]:
    """Uncommitted and untracked paths. Renames and copies include both sides."""
    paths: list[str] = []
    for _xy, path, other in porcelain_records(wt):
        for rel in (path, other):
            if rel:
                paths.append(rel)
    return paths


def _diff_modes(wt: Path) -> list[tuple[str, str, list[str]]]:
    """(old_mode, new_mode, paths) from git diff --raw -z HEAD. Rename order is old then new."""
    proc = subprocess.run(
        ["git", "-C", str(wt), "diff", "--raw", "-z", "HEAD"],
        capture_output=True, check=True,
    )
    parts = proc.stdout.split(b"\0")
    out: list[tuple[str, str, list[str]]] = []
    index = 0
    while index < len(parts) and parts[index]:
        meta = parts[index]
        index += 1
        if not meta.startswith(b":"):
            continue
        fields = meta[1:].decode("utf-8", "surrogateescape").split()
        if len(fields) < 5:
            continue
        old_mode, new_mode, status = fields[0], fields[1], fields[4]
        if status[:1] in {"R", "C"}:
            if index + 1 >= len(parts):
                break
            old = parts[index].decode("utf-8", "surrogateescape")
            new = parts[index + 1].decode("utf-8", "surrogateescape")
            index += 2
            out.append((old_mode, new_mode, [old, new]))
            continue
        if index >= len(parts):
            break
        path = parts[index].decode("utf-8", "surrogateescape")
        index += 1
        out.append((old_mode, new_mode, [path]))
    return out


def _git_exec(mode: str) -> bool:
    try:
        return bool(int(mode, 8) & 0o111)
    except ValueError:
        return False


def _head_has(wt: Path, rel: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(wt), "cat-file", "-e", f"HEAD:{rel}"],
        capture_output=True,
    )
    return proc.returncode == 0


def _mode_reasons(wt: Path, paths: list[str]) -> list[str]:
    """Symlinks and mode or type changes on the paths about to be committed.

    A deletion (new mode 000000) is not a mode change. A new file with an
    executable bit is parked. A mode change on a file already in HEAD stays
    a mode change.
    """
    wanted = {path for path in paths if not _is_scratch(path)}
    reasons: list[str] = []
    seen: set[str] = set()

    def add(rel: str, text: str) -> None:
        line = f"{rel}: {text}"
        if line not in seen:
            seen.add(line)
            reasons.append(line)

    for old_mode, new_mode, rels in _diff_modes(wt):
        interesting = [rel for rel in rels if rel in wanted]
        if not interesting:
            continue
        target = interesting[-1]
        if old_mode == "120000" or new_mode == "120000":
            add(target, "symlink (full gate)")
        elif new_mode == "000000":
            continue
        elif old_mode == "000000" and _git_exec(new_mode):
            add(target, "executable bit (full gate)")
        elif old_mode not in {"000000", new_mode}:
            add(target, "mode change (full gate)")
    for rel in wanted:
        try:
            info = os.lstat(wt / rel)
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode):
            add(rel, "symlink (full gate)")
        elif stat.S_ISREG(info.st_mode) and (info.st_mode & 0o111) and not _head_has(wt, rel):
            add(rel, "executable bit (full gate)")
    return reasons


def _stage_paths(wt: Path, paths: list[str]) -> tuple[int, str]:
    """Stage allowlisted paths. A missing source of a staged rename is not an error."""
    existing: list[str] = []
    missing: list[str] = []
    for rel in paths:
        if os.path.lexists(wt / rel):
            existing.append(rel)
        else:
            missing.append(rel)
    if existing:
        add = subprocess.run(
            ["git", "-C", str(wt), "add", "-A", "--", *existing],
            capture_output=True, text=True,
        )
        if add.returncode != 0:
            return 2, add.stderr.strip()
    if missing:
        add = subprocess.run(
            ["git", "-C", str(wt), "add", "-u", "--", *missing],
            capture_output=True, text=True,
        )
        if add.returncode != 0 and "did not match" not in add.stderr:
            return 2, add.stderr.strip()
    return 0, ""


def commit_allowlist(kind: str, slug: str, wt: Path) -> tuple[int, list[str]]:
    """Commit dirt that is entirely on the lane allowlist.

    Returns (0, ["clean"]) or (0, ["committed"]) when the worktree is clean
    or every dirty path was committed. (3, reasons) when any path is outside
    the allowlist, is a symlink, is a new executable, or changes mode or type:
    nothing is committed. A deletion is not a mode change. (2, [error]) on
    git failure. Renames and copies are parked unless both the source and
    the destination are allowlisted. A source that git mv already removed
    is staged with git add -u, and a pathspec that does not match is ignored.
    """
    try:
        records = porcelain_records(wt)
    except subprocess.CalledProcessError as exc:
        return 2, [f"path guard: git error: {exc}"]
    paths: list[str] = []
    seen_paths: set[str] = set()
    for _xy, path, other in records:
        for rel in (path, other):
            if rel and not _is_scratch(rel) and rel not in seen_paths:
                seen_paths.add(rel)
                paths.append(rel)
    if not paths:
        return 0, ["clean"]
    try:
        reasons = classify(kind, slug, [("W", "", path) for path in paths])
        reasons.extend(_mode_reasons(wt, paths))
    except subprocess.CalledProcessError as exc:
        return 2, [f"path guard: git error: {exc}"]
    if reasons:
        lines = list(reasons)
        lines.append(f"park: {len(reasons)} path(s) need the full Tester + Reviewer gate")
        return 3, lines
    code, err = _stage_paths(wt, paths)
    if code != 0:
        return 2, [f"path guard: git add failed: {err}"]
    commit = subprocess.run(
        ["git", "-C", str(wt), "commit", "-m", "lane: commit verdict artifacts"],
        capture_output=True, text=True,
    )
    if commit.returncode != 0:
        return 2, [f"path guard: git commit failed: {commit.stderr.strip()}"]
    return 0, ["committed"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lane landing path allowlist.")
    ap.add_argument("--kind", required=True, choices=("eval", "integrate", "supersede"))
    ap.add_argument("--slug", required=True)
    ap.add_argument("--wt", required=True)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--commit-allowlist", action="store_true",
                    help="Commit dirty paths that are all on the allowlist. Park when any path is not.")
    args = ap.parse_args(argv)
    if args.kind != "supersede" and not SLUG_RE.match(args.slug):
        print(f"bad slug: {args.slug!r}", file=sys.stderr)
        return 2
    if args.commit_allowlist:
        code, lines = commit_allowlist(args.kind, args.slug, Path(args.wt))
        for line in lines:
            print(line)
        return code
    try:
        changes = changed(Path(args.wt), args.base)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"path guard: git error: {exc}", file=sys.stderr)
        return 2
    reasons = classify(args.kind, args.slug, changes)
    if reasons:
        for r in reasons:
            print(r)
        print(f"park: {len(reasons)} path(s) need the full Tester + Reviewer gate")
        return 3
    print(f"ok {len(changes)} paths")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
