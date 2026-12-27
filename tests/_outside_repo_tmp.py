"""Temporary directories for tests that need credentials outside any git checkout."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from dolioslib.key_store import inside_git_repo


def _outside_repo(path: Path) -> bool:
    absolute = Path(path).absolute()
    return not inside_git_repo(absolute) and not inside_git_repo(absolute.resolve())


def _make_outside_repo_tempdir(case, prefix: str = "dolios-keys-") -> Path:
    """Create a private temp dir outside any git checkout and remove it after the test.

    pregate.sh and the test runner may place TMPDIR inside the checkout. Key
    storage rightly refuses such locations, so fall back to /tmp in that case.
    """
    candidates: list[str] = []
    try:
        candidates.append(tempfile.gettempdir())
    except OSError:
        pass
    if "/tmp" not in candidates:
        candidates.append("/tmp")

    for candidate in candidates:
        base = Path(candidate)
        if not base.is_dir() or not _outside_repo(base):
            continue
        try:
            # Resolve symlinked system temp roots such as /tmp on macOS.
            created = tempfile.mkdtemp(prefix=prefix, dir=str(base.resolve()))
        except OSError:
            continue
        case.addCleanup(shutil.rmtree, created, ignore_errors=True)
        path = Path(created)
        if _outside_repo(path):
            return path
        shutil.rmtree(created, ignore_errors=True)

    raise RuntimeError(
        "No writable temporary directory outside a git checkout; checked: "
        + (", ".join(candidates) or "none")
    )
