#!/usr/bin/env python3
"""Write one small loop-state file without following symlinks.

  state_write.py PATH TEXT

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


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: state_write.py PATH TEXT\n")
        return 1
    try:
        safe_write(Path(argv[0]), argv[1] + "\n")
    except OSError as exc:
        sys.stderr.write(f"state-write refused: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
