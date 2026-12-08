#!/usr/bin/env python3
"""Re-open parked catalog lanes once main is green, with a cap and a backoff.

Most lane parks on Nov 8 were "run_tests failed" while main itself was red.
Nothing ever re-opened them, so the slugs sat in needs-mark. The catalog
loop calls this once per tick, before it writes needs-mark and before it
launches lanes:

  catalog_park_retry.py --repo "$PWD" --dir eval="$STATE/eval" \
      --dir integrate="$STATE/integrate" [--history FILE]

For each <dir>/<slug>.parked:
  1. Record it in park-history.tsv (once per park): slug, kind, reason,
     parked_at (marker mtime, UTC), retries so far, origin/main SHA.
  2. Re-open it only when all of these hold, else leave it and print why:
       the reason is one a green main can fix (RETRYABLE, or a
       RETRYABLE_PREFIXES prefix such as "receipt run failed")   not-retryable
       retries so far are under --max-retries (default 2)        cap
       now >= parked_at + backoff * 2**retries (default 2 h)     backoff
       the lane worktree <wt-root>/<slug> (default <dir>/wt), if any,
       is clean, with no untracked or ignored files, not a link   dirty-worktree
       a lane-cage park only when the test image exists again
       (`podman image exists`, DOLIOS_PODMAN / DOLIOS_LANE_IMAGE) cage-still-unavailable
       eval-structural on origin/main's SHA concluded success    main-not-green
  Allowlisted dirt (eval/evals/<slug>/ or eval/integrate/<slug>/ and the
  stage card) is committed first. "dirty worktree after grok" and
  "worktree path exists" then retry. Unexpected dirt on those reasons
  is not-retryable. A clean tree with today's branch still retries: the
  worktree is removed and the branch is kept so the lane can reuse it.
  3. Re-open: remove the clean worktree (its branch and commits stay),
     rename <slug>.parked to <slug>.parked.<n>, drop <slug>.dispatched,
     write <slug>.retry-count n. The loop's normal launch path then picks
     the slug up, so the 20-a-day and 4-at-once caps still apply.

Main green is read from the public GitHub API, no token. DOLIOS_MAIN_GREEN=1
or 0 overrides it (tests). Any API error counts as not green. The API is
called only when some park would otherwise retry. Prints one line per
park: "retry <kind> <slug> <n>" or "hold <kind> <slug> <why>".
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stale_wt_archive  # noqa: E402

RETRYABLE = (
    "run_tests failed",
    "test_select failed",
    "git fetch failed",
    "rebase failed",
    "land failed",
    "push failed",
)
# These parks are the lane stopping on dirt or a leftover worktree. They retry
# only after the leftover is allowlist-clean. Unexpected dirt stays not-retryable.
DIRT_RETRY = (
    "dirty worktree after grok",
    "worktree path exists",
)
# Prefixes a green main can also fix (the receipt reruns on the new main).
# "host prefetch failed" is a network or upstream hiccup before any model call:
# retrying costs nothing, and the retry cap and backoff still bound it.
# A lane-cage park retries only after the test image exists again. Until
# then the hold reason is cage-still-unavailable. Cap, backoff, and the
# worktree rules still apply. DOLIOS_PODMAN and DOLIOS_LANE_IMAGE select
# the check command (tests pass a stub binary).
CAGE_PREFIXES = (
    "lane cage unavailable",
    "parked: lane cage unavailable",
)
RETRYABLE_PREFIXES = ("receipt run failed", "host prefetch failed", *CAGE_PREFIXES)
DEFAULT_LANE_IMAGE = "localhost/dolios-test:3.12"
HISTORY_HEADER = "slug\tkind\treason\tparked_at\tretries\tmain_sha\n"


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)


def main_sha(repo: Path) -> str:
    out = git(repo, "rev-parse", "origin/main")
    return out.stdout.strip() if out.returncode == 0 else ""


def github_slug(repo: Path) -> str:
    url = git(repo, "remote", "get-url", "origin").stdout.strip()
    for mark in ("github.com:", "github.com/"):
        if mark in url:
            tail = url.split(mark, 1)[1]
            return tail[:-4] if tail.endswith(".git") else tail
    return ""


def main_green(repo: Path, sha: str) -> bool:
    forced = os.environ.get("DOLIOS_MAIN_GREEN")
    if forced is not None:
        return forced == "1"
    slug = github_slug(repo)
    if not slug or not sha:
        return False
    url = f"https://api.github.com/repos/{slug}/actions/workflows/eval-structural.yml/runs?head_sha={sha}&per_page=5"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "dolios-park-retry"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            runs = json.load(resp).get("workflow_runs", [])
    except Exception:
        return False
    done = [r for r in runs if r.get("head_sha") == sha and r.get("status") == "completed"]
    return bool(done) and done[0].get("conclusion") == "success"


def read_count(path: Path) -> int:
    try:
        return max(0, int(path.read_text(encoding="utf-8").split()[0]))
    except (OSError, ValueError, IndexError):
        return 0


def record(history: Path, row: tuple[str, ...]) -> None:
    key = "\t".join(row[:4])
    if history.is_file():
        for line in history.read_text(encoding="utf-8").splitlines():
            if line.startswith(key + "\t"):
                return
    history.parent.mkdir(parents=True, exist_ok=True)
    new = not history.is_file()
    with history.open("a", encoding="utf-8") as fh:
        if new:
            fh.write(HISTORY_HEADER)
        fh.write("\t".join(row) + "\n")


def _tree_state(kind: str, slug: str, wt: Path) -> str:
    """clean, unexpected, or error. Commits allowlisted dirt in place."""
    if not wt.exists():
        return "clean"
    try:
        import lane_path_guard
    except ImportError:
        return "error"
    code, _lines = lane_path_guard.commit_allowlist(kind, slug, wt)
    if code == 0:
        return "clean"
    if code == 3:
        return "unexpected"
    return "error"


def _retryable(reason: str) -> bool:
    return reason in RETRYABLE or reason in DIRT_RETRY or reason.startswith(RETRYABLE_PREFIXES)


def _cage_reason(reason: str) -> bool:
    return reason.startswith(CAGE_PREFIXES)


def _cage_image_ready() -> bool:
    """True when `podman image exists localhost/dolios-test:3.12` exits 0.

    A missing binary, a timeout, or any other status means the cage is still down.
    """
    podman = os.environ.get("DOLIOS_PODMAN") or "podman"
    image = os.environ.get("DOLIOS_LANE_IMAGE") or DEFAULT_LANE_IMAGE
    try:
        result = subprocess.run([podman, "image", "exists", image], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _has_untracked_or_ignored(wt: Path) -> bool:
    """True when the worktree holds anything git does not track (or git fails)."""
    r = subprocess.run(["git", "-C", str(wt), "status", "--porcelain", "--ignored", "--untracked-files=all"],
                       capture_output=True, text=True)
    return r.returncode != 0 or bool(r.stdout.strip())


def _one_slug(repo: Path, kind: str, base: Path, parked: Path, slug: str, history: Path, now: float,
              cap: int, backoff_h: float, wt_roots: dict[str, Path] | None, sha: str | None,
              ctx: dict, out: list[str]) -> None:
    try:
        reason = (parked.read_text(encoding="utf-8").splitlines() or [""])[0].strip()
        mtime = parked.stat().st_mtime
    except OSError:
        return
    count_path = base / f"{slug}.retry-count"
    n = read_count(count_path)
    parked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))
    record(history, (slug, kind, reason or "-", parked_at, str(n), sha or "-"))
    why = ""
    # The lane keeps its worktree under its own marker root
    # (<loop wt>/tmp/integrate/wt), not beside the loop-state mirror.
    wt = (wt_roots or {}).get(kind, base / "wt") / slug
    if not _retryable(reason):
        why = "not-retryable"
    elif n >= cap:
        why = "cap"
    elif now < mtime + backoff_h * 3600 * (2 ** n):
        why = "backoff"
    else:
        state = _tree_state(kind, slug, wt)
        if state == "unexpected":
            why = "not-retryable" if reason in DIRT_RETRY else "dirty-worktree"
        elif state == "error":
            why = "dirty-worktree"
        else:
            # Allowlist-clean, including a committed leftover and a
            # tree whose branch already exists. The lane reuses that
            # branch. Hold branch-exists only for unexpected dirt,
            # which is already classified above.
            # Check the image before removing the worktree. A missing
            # image leaves the park, the count, and the worktree as they are.
            if _cage_reason(reason) and not _cage_image_ready():
                why = "cage-still-unavailable"
            else:
                if ctx.get("green") is None:
                    ctx["green"] = main_green(repo, sha)
                if not ctx["green"]:
                    why = "main-not-green"
    if why:
        out.append(f"hold {kind} {slug} {why}")
        return
    if wt.exists() or wt.is_symlink():
        # Ignored-only leftovers (pycache, tmp/ notes) are archived
        # into <dir>/stale-<slug>-<branch>-<epoch>.tar.gz and the
        # worktree removed; tracked or unignored dirt still holds.
        cls = "error" if wt.is_symlink() else stale_wt_archive.classify(wt)
        if cls not in ("clean", "ignored"):
            out.append(f"hold {kind} {slug} dirty-worktree")
            return
        if cls == "ignored":
            root = (wt_roots or {}).get(kind, base / "wt")
            if not stale_wt_archive.safe_lane_wt(repo, root, kind, slug, wt):
                out.append(f"hold {kind} {slug} stale-worktree-unsafe")
                return
            try:
                dest, nfiles = stale_wt_archive.archive(wt, base, slug, now)
            except stale_wt_archive.Hold as hold:
                out.append(f"hold {kind} {slug} {hold.reason}")
                return
            except OSError:
                out.append(f"hold {kind} {slug} archive-failed")
                return
            out.append(f"archive {kind} {slug} {dest.name} files={nfiles}")
        # No --force: git re-checks tracked and unignored dirt at
        # removal time (ignored files do not block it).
        rm = git(repo, "worktree", "remove", str(wt))
        if rm.returncode != 0:
            out.append(f"hold {kind} {slug} worktree-remove-failed")
            return
    n += 1
    parked.rename(base / f"{slug}.parked.{n}")
    (base / f"{slug}.dispatched").unlink(missing_ok=True)
    count_path.write_text(f"{n}\n", encoding="utf-8")
    out.append(f"retry {kind} {slug} {n}")


def run(repo: Path, dirs: list[tuple[str, Path]], history: Path, now: float, cap: int, backoff_h: float,
        wt_roots: dict[str, Path] | None = None) -> list[str]:
    out: list[str] = []
    sha = main_sha(repo)
    ctx: dict = {"green": None}
    for kind, base in dirs:
        if not base.is_dir():
            continue
        for parked in sorted(base.glob("*.parked")):
            slug = parked.name[: -len(".parked")]
            try:
                _one_slug(repo, kind, base, parked, slug, history, now, cap, backoff_h, wt_roots, sha, ctx, out)
            except Exception as exc:  # one slug must never stop the others
                print(f"park-retry {kind} {slug}: {type(exc).__name__}: {exc}", file=sys.stderr)
                out.append(f"hold {kind} {slug} error-{type(exc).__name__}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Re-open parked lanes once main is green.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--dir", action="append", default=[], help="kind=path, e.g. eval=$STATE/eval")
    parser.add_argument("--wt-root", action="append", default=[],
                        help="kind=path of the lane worktree root, e.g. integrate=$WT/tmp/integrate/wt")
    parser.add_argument("--history", help="default: park-history.tsv beside the first --dir")
    parser.add_argument("--max-retries", type=int, default=2)
    parser.add_argument("--backoff-hours", type=float, default=2.0)
    parser.add_argument("--now", type=float, help="epoch seconds (tests)")
    args = parser.parse_args(argv)
    dirs: list[tuple[str, Path]] = []
    for item in args.dir:
        kind, sep, path = item.partition("=")
        if not sep or kind not in ("eval", "integrate") or not path:
            sys.stderr.write(f"bad --dir {item!r}\n")
            return 2
        dirs.append((kind, Path(path)))
    if not dirs:
        sys.stderr.write("no --dir\n")
        return 2
    wt_roots: dict[str, Path] = {}
    for item in args.wt_root:
        kind, sep, path = item.partition("=")
        if not sep or kind not in ("eval", "integrate") or not path:
            sys.stderr.write(f"bad --wt-root {item!r}\n")
            return 2
        wt_roots[kind] = Path(path)
    history = Path(args.history) if args.history else dirs[0][1].parent / "park-history.tsv"
    now = args.now if args.now is not None else time.time()
    for line in run(Path(args.repo), dirs, history, now, args.max_retries, args.backoff_hours, wt_roots):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
