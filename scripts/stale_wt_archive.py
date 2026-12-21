#!/usr/bin/env python3
"""Classify a stale lane worktree and archive its ignored-only leftovers.

  stale_wt_archive.py --wt WT --classify
  stale_wt_archive.py --wt WT --archive-dir DIR --slug SLUG [--dry-run]

A parked lane can leave a worktree whose only content beyond git is ignored
(dolioslib/__pycache__/, tmp/ notes). Holding on it forever stops the slug from
ever relaunching. Classes (git status --porcelain --ignored --untracked-files=all):
  clean     nothing beyond the commit
  ignored   only ignored paths ("!!"): archive, then the caller removes it
  dirty     a tracked change or an unignored untracked path: hold
  error     git failed: hold
A clean/ignored status is re-checked with git ls-files -v: a tracked entry
with a lowercase tag (assume-unchanged) or "S" (skip-worktree) hides changes
from status, so such a worktree is classed dirty (or error if ls-files fails).
The archive is DIR/stale-<slug>-<branch>-<epoch>.tar.gz, created O_EXCL |
O_NOFOLLOW, mode 0600. It holds every ignored regular file except bytecode
(__pycache__/, *.pyc, *.pyo); links and special files are left out. Per the
project rule tmp/ is disposable once recorded: the archive is that record.
The branch ref is never touched (worktree removal keeps it).

Limits (a lane controls this content and the loop is uncaged): at most
MAX_FILES=2000 archived files, MAX_FILE_BYTES=8 MiB each and MAX_TOTAL_BYTES
=32 MiB in all, judged on lstat sizes before any byte is read; files stream
into the tar (never read whole). Over a limit, a nested git repo (.git dir or
file anywhere in ignored content) or a hardlinked file (nlink>1) is a HOLD:
nothing archived, nothing removed (stale-worktree-oversize, -nested-repo,
-hardlink). The archive is written to .stale-tmp-<slug>-<epoch>-<pid>.tar.gz
(O_EXCL|O_NOFOLLOW, 0600), fsynced, then hard-linked to its final name
(fails if it exists) so a kill never leaves a partial final file; our own
temp files older than 10 minutes are swept on the next run. The newest
KEEP_PER_SLUG=20 archives per slug are kept. Prints one line:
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
MAX_FILES = 2000
MAX_FILE_BYTES = 8 << 20
MAX_TOTAL_BYTES = 32 << 20
MAX_WALK = 50000
KEEP_PER_SLUG = 20
TMP_AGE = 600


class Hold(Exception):
    """The worktree must stay: reason is the park-retry hold word."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _status(wt: Path) -> list[str] | None:
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "status", "--porcelain=v1", "-z", "--ignored", "--untracked-files=all"],
                       capture_output=True)
    if r.returncode != 0:
        return None
    return [e.decode("utf-8", "surrogateescape") for e in r.stdout.split(b"\0") if e]


def _has_hidden_flags(wt: Path) -> bool | None:
    """True if any tracked entry is hidden from status via ls-files -v flags.

    Each NUL-separated entry is one tag character, a space, then the path.
    Lowercase tags (e.g. 'h' assume-unchanged, 's' skip-worktree in the
    lowercase form) and 'S' (skip-worktree) hide changes from git status.
    Returns None if git ls-files fails.
    """
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "ls-files", "-v", "-z"],
                       capture_output=True)
    if r.returncode != 0:
        return None
    for raw in r.stdout.split(b"\0"):
        if not raw:
            continue
        tag = raw[:1].decode("utf-8", "surrogateescape")
        if tag == "S" or (tag and tag.islower()):
            return True
    return False


def classify(wt: Path) -> str:
    if wt.is_symlink() or not wt.is_dir():
        return "error"
    entries = _status(wt)
    if entries is None:
        return "error"
    if not entries:
        cls = "clean"
    elif all(e.startswith("!! ") for e in entries):
        cls = "ignored"
    else:
        return "dirty"
    # status cannot see assume-unchanged / skip-worktree changes.
    hidden = _has_hidden_flags(wt)
    if hidden is None:
        return "error"
    if hidden:
        return "dirty"
    return cls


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
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            continue
        if rel.endswith("/") or ".git" in rel.rstrip("/").split("/"):
            raise Hold("stale-worktree-nested-repo")  # git lists a nested repo as "dir/"
        if _bytecode(rel):
            continue
        try:
            st = os.lstat(wt / rel)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            out.append(rel)
    return sorted(out)


def _nested_repo(wt: Path) -> bool:
    """Any .git (dir or file) below the worktree root, links not followed."""
    seen = 0
    for top, dirs, files in os.walk(wt, followlinks=False):
        seen += len(dirs) + len(files)
        if seen > MAX_WALK:
            raise Hold("stale-worktree-oversize")
        if Path(top) != wt and (".git" in dirs or ".git" in files):
            return True
        if Path(top) == wt:
            dirs[:] = [d for d in dirs if d != ".git"]
    return False


def plan(wt: Path) -> list[tuple[str, int]]:
    """The files to archive with their lstat sizes, or Hold. Reads no content."""
    if _nested_repo(wt):
        raise Hold("stale-worktree-nested-repo")
    files = ignored_files(wt)
    if len(files) > MAX_FILES:
        raise Hold("stale-worktree-oversize")
    out, total = [], 0
    for rel in files:
        st = os.lstat(wt / rel)
        if st.st_nlink > 1:
            raise Hold("stale-worktree-hardlink")
        if st.st_size > MAX_FILE_BYTES:
            raise Hold("stale-worktree-oversize")
        total += st.st_size
        if total > MAX_TOTAL_BYTES:
            raise Hold("stale-worktree-oversize")
        out.append((rel, st.st_size))
    return out


def branch_of(wt: Path) -> str:
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def _open_rel(wt: Path, rel: str) -> int:
    """Open wt/rel walking each component with O_NOFOLLOW relative to its
    parent's fd, so a directory swapped for a symlink is refused."""
    parts = rel.split("/")
    fd = os.open(wt, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)


def _sweep(dest_dir: Path, slug: str, now: float) -> None:
    for p in dest_dir.glob(f".stale-tmp-{slug}-*.tar.gz"):
        try:
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode) and st.st_mtime + TMP_AGE < now:
                p.unlink()
        except OSError:
            pass


def _prune(dest_dir: Path, slug: str) -> None:
    keep = []
    for p in dest_dir.glob(f"stale-{slug}-bot_*.tar.gz"):
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            keep.append((st.st_mtime, p.name, p))
    for _m, _n, p in sorted(keep, reverse=True)[KEEP_PER_SLUG:]:
        try:
            p.unlink()
        except OSError:
            pass


def archive(wt: Path, dest_dir: Path, slug: str, now: float) -> tuple[Path, int]:
    if not SAFE.fullmatch(slug):
        raise OSError("bad slug")
    files = plan(wt)  # Hold before any write or read of content
    branch_name = branch_of(wt)
    branch = re.sub(r"[^A-Za-z0-9._-]", "_", branch_name)
    if dest_dir.is_symlink():
        raise OSError("symlinked archive dir")
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(dest_dir).st_mode):
        raise OSError("archive dir is not a directory")
    _sweep(dest_dir, slug, now)
    dest = dest_dir / f"stale-{slug}-{branch}-{int(now)}.tar.gz"
    if os.path.lexists(dest):
        raise OSError("archive exists")
    tmp = dest_dir / f".stale-tmp-{slug}-{int(now)}-{os.getpid()}.tar.gz"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            with tarfile.open(fileobj=fh, mode="w:gz") as tar:
                head = subprocess.run(["git", "--no-optional-locks", "-C", str(wt), "rev-parse", "HEAD"],
                                      capture_output=True, text=True).stdout.strip()
                manifest = (f"slug {slug}\nbranch {branch_name}\nhead {head}\nfiles {len(files)}\n"
                            "bytecode (__pycache__, *.pyc, *.pyo) left out; the branch ref is kept\n").encode()
                minfo = tarfile.TarInfo("STALE-WORKTREE-MANIFEST")
                minfo.size, minfo.mtime, minfo.mode = len(manifest), int(now), 0o600
                tar.addfile(minfo, io.BytesIO(manifest))
                for rel, size in files:
                    src = _open_rel(wt, rel)
                    with os.fdopen(src, "rb") as sf:
                        st = os.fstat(sf.fileno())
                        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1 or st.st_size != size:
                            raise OSError(f"changed while archiving: {rel}")
                        info = tarfile.TarInfo(rel)
                        info.size, info.mtime, info.mode = size, int(st.st_mtime), 0o600
                        tar.addfile(info, sf)  # streams exactly size bytes
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, dest, follow_symlinks=False)  # fails if dest exists
        os.unlink(tmp)
        dfd = os.open(dest_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _prune(dest_dir, slug)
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
    try:
        if args.dry_run:
            files = plan(wt)
            print(f"would-archive files={len(files)} bytes={sum(n for _r, n in files)} branch={branch_of(wt)} "
                  f"into {args.archive_dir}/stale-{args.slug}-<branch>-<epoch>.tar.gz")
            for rel, size in files:
                print(f"  {rel} {size}")
            return 0
        dest, n = archive(wt, Path(args.archive_dir), args.slug or "", time.time())
    except Hold as hold:
        print(f"hold {hold.reason}")
        return 1
    except OSError as exc:
        print(f"archive-failed {exc}")
        return 1
    print(f"archived {dest} files={n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
