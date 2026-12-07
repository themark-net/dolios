#!/usr/bin/env python3
"""Classify a stale lane worktree and archive its ignored-only leftovers.

  stale_wt_archive.py --wt WT --classify
  stale_wt_archive.py --wt WT --archive-dir DIR --slug SLUG [--dry-run]

A parked lane can leave a worktree whose only content beyond git is ignored
(pfylib/__pycache__/, tmp/ notes). Holding on it forever stops the slug from
ever relaunching. Classes (git status --porcelain --ignored --untracked-files=all):
  clean     nothing beyond the commit
  ignored   only ignored paths ("!!"): archive, then the caller removes it
  dirty     a tracked change or an unignored untracked path: hold
  error     git failed: hold
The archive is DIR/stale-<slug>-<branch>-<epoch>.tar.gz, created O_EXCL |
O_NOFOLLOW, mode 0600. It holds every ignored regular file except bytecode
(__pycache__/, *.pyc, *.pyo); links and special files are left out. Per the
project rule tmp/ is disposable once recorded: the archive is that record.
The branch ref is never touched (worktree removal keeps it). Prints one line:
"<class>" or "archived <path> files=<n>" or "would-archive files=<n> ...".
"""
from __future__ import annotations

import argparse
import io
import os
import re
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path

SAFE = re.compile(r"[A-Za-z0-9._-]+")


def _status(wt: Path) -> list[str] | None:
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "status", "--porcelain=v1", "-z", "--ignored", "--untracked-files=all"],
                       capture_output=True)
    if r.returncode != 0:
        return None
    return [e.decode("utf-8", "surrogateescape") for e in r.stdout.split(b"\0") if e]


def classify(wt: Path) -> str:
    if wt.is_symlink() or not wt.is_dir():
        return "error"
    entries = _status(wt)
    if entries is None:
        return "error"
    if not entries:
        return "clean"
    # -z keeps rename sources as their own entry; any non-"!!" entry is dirt.
    return "ignored" if all(e.startswith("!! ") for e in entries) else "dirty"


def _bytecode(rel: str) -> bool:
    parts = rel.split("/")
    return "__pycache__" in parts or rel.endswith((".pyc", ".pyo"))


def ignored_files(wt: Path) -> list[str]:
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "ls-files", "-z", "--others", "--ignored", "--exclude-standard"],
                       capture_output=True)
    if r.returncode != 0:
        raise OSError("git ls-files failed")
    out = []
    for raw in r.stdout.split(b"\0"):
        rel = raw.decode("utf-8", "surrogateescape")
        if not rel or _bytecode(rel) or rel.startswith("/") or ".." in rel.split("/"):
            continue
        try:
            st = os.lstat(wt / rel)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            out.append(rel)
    return sorted(out)


def branch_of(wt: Path) -> str:
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def archive(wt: Path, dest_dir: Path, slug: str, now: float) -> tuple[Path, int]:
    if not SAFE.fullmatch(slug):
        raise OSError("bad slug")
    files = ignored_files(wt)
    branch = re.sub(r"[^A-Za-z0-9._-]", "_", branch_of(wt))
    if dest_dir.is_symlink():
        raise OSError("symlinked archive dir")
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(dest_dir).st_mode):
        raise OSError("archive dir is not a directory")
    dest = dest_dir / f"stale-{slug}-{branch}-{int(now)}.tar.gz"
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh, tarfile.open(fileobj=fh, mode="w:gz") as tar:
            head = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "rev-parse", "HEAD"],
                                  capture_output=True, text=True).stdout.strip()
            manifest = (f"slug {slug}\nbranch {branch_of(wt)}\nhead {head}\nfiles {len(files)}\n"
                        "bytecode (__pycache__, *.pyc, *.pyo) left out; the branch ref is kept\n").encode()
            minfo = tarfile.TarInfo("STALE-WORKTREE-MANIFEST")
            minfo.size, minfo.mtime, minfo.mode = len(manifest), int(now), 0o600
            tar.addfile(minfo, io.BytesIO(manifest))
            for rel in files:
                src = os.open(wt / rel, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(src, "rb") as sf:
                    st = os.fstat(sf.fileno())
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    data = sf.read()
                info = tarfile.TarInfo(rel)
                info.size, info.mtime, info.mode = len(data), int(st.st_mtime), 0o600
                tar.addfile(info, io.BytesIO(data))
    except BaseException:
        try:
            os.unlink(dest)
        except OSError:
            pass
        raise
    return dest, len(files)


def safe_lane_wt(repo: Path, wt_root: Path, kind: str, slug: str, wt: Path) -> bool:
    """The existing stale-removal checks: not a link, realpath is
    <wt_root>/<slug>, registered as a worktree of repo, on bot/<kind>-<slug>-MMDD."""
    if wt.is_symlink() or not wt.is_dir() or not SAFE.fullmatch(slug):
        return False
    try:
        real = os.path.realpath(wt, strict=True)
        want = os.path.join(os.path.realpath(wt_root, strict=True), slug)
    except OSError:
        return False
    if real != want:
        return False
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), "worktree", "list", "--porcelain"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return False
    branch = None
    cur = None
    for line in r.stdout.splitlines():
        if line.startswith("worktree "):
            cur = line[len("worktree "):]
        elif line.startswith("branch ") and cur == real:
            branch = line[len("branch refs/heads/"):]
    return branch is not None and re.fullmatch(rf"bot/{kind}-{re.escape(slug)}-[0-9]{{4}}", branch) is not None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--wt", required=True)
    ap.add_argument("--classify", action="store_true")
    ap.add_argument("--archive-dir")
    ap.add_argument("--slug")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    wt = Path(args.wt)
    cls = classify(wt)
    if args.classify or not args.archive_dir:
        print(cls)
        return 0
    if cls != "ignored":
        print(cls)
        return 1
    if args.dry_run:
        files = ignored_files(wt)
        print(f"would-archive files={len(files)} branch={branch_of(wt)} into "
              f"{args.archive_dir}/stale-{args.slug}-<branch>-<epoch>.tar.gz")
        for rel in files:
            print(f"  {rel}")
        return 0
    try:
        dest, n = archive(wt, Path(args.archive_dir), args.slug or "", time.time())
    except OSError as exc:
        print(f"archive-failed {exc}")
        return 1
    print(f"archived {dest} files={n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
