#!/usr/bin/env python3
"""Write one small loop-state file without following symlinks.

  state_write.py PATH TEXT
  state_write.py --append PATH LINE   (land-nonces: one line per bound receipt)

The parent dir is created if missing; it and the target must not be symlinks.
The bytes go to a random O_CREAT|O_EXCL|O_NOFOLLOW temp file in that dir and
are renamed over PATH (rename replaces a planted link, never writes through
it). Exit 0 written, 1 refused or failed.
"""
from __future__ import annotations

import os
import secrets
import stat
import sys
from pathlib import Path


def safe_write(path: Path, text: str) -> None:
    parent = path.parent
    if parent.is_symlink():
        raise OSError(f"symlinked state dir: {parent.name}")
    parent.mkdir(parents=True, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(parent).st_mode):
        raise OSError("state dir is not a directory")
    tmp = parent / f".{path.name}.{secrets.token_hex(8)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def safe_append(path: Path, line: str) -> None:
    """Append one line; the dir and the file must not be links (O_NOFOLLOW)."""
    parent = path.parent
    if parent.is_symlink():
        raise OSError(f"symlinked state dir: {parent.name}")
    parent.mkdir(parents=True, exist_ok=True)
    # O_NONBLOCK: a planted FIFO fails (ENXIO) or returns at once instead of
    # hanging the lane; it is then refused by the S_ISREG check on the fd.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError("state file is not a regular single-link file")
        os.write(fd, (line.rstrip("\n") + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def main(argv: list[str]) -> int:
    append = bool(argv) and argv[0] == "--append"
    if append:
        argv = argv[1:]
    if len(argv) != 2:
        sys.stderr.write("usage: state_write.py [--append] PATH TEXT\n")
        return 1
    try:
        if append:
            safe_append(Path(argv[0]), argv[1])
        else:
            safe_write(Path(argv[0]), argv[1] + "\n")
    except OSError as exc:
        sys.stderr.write(f"state-write refused: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
