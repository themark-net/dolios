"""Remove build worktrees left behind when a fixture repo is deleted.

A non-PASS cloud build with edits keeps its doliosb-* directory on purpose
("Resume from that tree"). The harness2 socket does not fit inside the test
scratch, so that directory is created outside the fixture. tearDown deletes
only the fixture. The kept directory's .git file still says `gitdir: <fixture>`,
and that path is gone, so nothing owns it.

The sweep removes a directory only when both are true: the gitdir resolves
under <scratch_root>/<name>/... and <name> ends with "-tests", and that gitdir
path no longer exists. Anything else stays, including a live fixture, a pregate
gitdir under <main>/tmp/pg/..., a sibling whose name merely starts with the
same prefix (sweep-tests-evil), and a symlink.

No git process and no network. A lock in the fixture repo must not stall
interpreter exit. Decisions are local file reads; the only deletion is the
doliosb-* directory itself.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Sequence
from pathlib import Path

_GITDIR_MAX = 4096
_TESTS_SUFFIX = "-tests"


def default_parents() -> list[Path]:
    """Directories short_worktree_path may have used. Missing ones are skipped.

    Main checkout tmp (parent of the git common dir, plus tmp), ~/.cache,
    $TMPDIR, and $DOLIOS_BUILD_WORKTREE_ROOT when it is set and not under /var.
    The same directory reached two ways is returned once. Never creates a
    directory and never raises.
    """
    try:
        return _default_parents()
    except Exception:
        return []


REGISTRY_ENV = "DOLIOS_TEST_BUILD_WORKTREE_REGISTRY"


def new_registry() -> str:
    """Create this test process's own empty registry file and return its path.

    Only build worktrees recorded in it may be swept. The file lives in a 0700
    directory under /tmp (never TMPDIR: that points inside a checkout).
    """
    import tempfile

    folder = tempfile.mkdtemp(prefix="dolios-wt-registry-", dir="/tmp")
    path = os.path.join(folder, "paths")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    return path


def registered_paths() -> set[str] | None:
    """Real paths recorded in this process's registry, or None when there is none.

    None means "sweep nothing". An unreadable or missing registry is None too.
    """
    name = (os.environ.get(REGISTRY_ENV) or "").strip()
    if not name:
        return None
    try:
        with open(name, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read(1_000_000).splitlines()
    except OSError:
        return None
    found: set[str] = set()
    for line in lines:
        line = line.strip()
        if line.startswith(os.sep):
            try:
                found.add(os.path.realpath(line))
            except OSError:
                continue
    return found


def sweep_orphans(
    parents: Sequence[Path],
    scratch_root: Path,
    registered: set[str] | None = None,
) -> list[Path]:
    """Remove owned doliosb-* orphans under parents that this process created.

    registered is the set of real paths from this process's registry (see
    registered_paths). None, or an empty set, removes nothing: a doliosb-*
    directory that an earlier run left behind is never this process's to delete.

    Returns the directories that were removed. The gitdir text is only a
    decision. The only path deleted is the listed doliosb-* directory itself.
    """
    try:
        if not registered:
            return []
        return _sweep(parents, scratch_root, registered)
    except Exception:
        return []


def _default_parents() -> list[Path]:
    candidates: list[Path] = []
    main_tmp = _main_checkout_tmp()
    if main_tmp is not None:
        candidates.append(main_tmp)
    try:
        candidates.append(Path.home() / ".cache")
    except (RuntimeError, OSError):
        pass
    tmpdir = (os.environ.get("TMPDIR") or "").strip()
    if tmpdir:
        candidates.append(Path(tmpdir).expanduser())
    override = (os.environ.get("DOLIOS_BUILD_WORKTREE_ROOT") or "").strip()
    if override:
        path = Path(override).expanduser()
        # Same rule as the builder: an override under /var is not a parent we
        # chose, and /variety must not count as /var.
        if not _is_under_var(path):
            candidates.append(path)
    found: list[Path] = []
    seen: set[str] = set()
    for cand in candidates:
        try:
            if not cand.is_dir():
                continue
            key = os.path.realpath(cand)
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        found.append(Path(key))
    return found


def _main_checkout_tmp() -> Path | None:
    """Parent of the git common dir, joined with tmp. Matches `git rev-parse --git-common-dir`.

    A worktree's .git is a file. Its commondir names the shared .git. The
    parent of that directory is the main checkout. No git subprocess: a lock
    in the common dir would stall process exit.
    """
    root = Path(__file__).resolve().parents[1]
    git_meta = root / ".git"
    try:
        st = os.lstat(git_meta)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
        return root / "tmp"
    if not _is_regular(git_meta, st):
        return None
    line = _first_line(git_meta)
    gitdir = _gitdir_from_line(line or "", git_meta.parent)
    if gitdir is None:
        return None
    try:
        gitdir_real = Path(os.path.realpath(gitdir))
    except OSError:
        return None
    common_line = _first_line(gitdir_real / "commondir")
    if common_line:
        common = Path(common_line.strip())
        if not common.is_absolute():
            common = gitdir_real / common
    elif gitdir_real.parent.name == "worktrees":
        common = gitdir_real.parent.parent
    else:
        return None
    try:
        return Path(os.path.realpath(common)).parent / "tmp"
    except OSError:
        return None


def _is_under_var(path: Path) -> bool:
    try:
        parts = Path(os.path.realpath(path)).parts
    except OSError:
        return True
    return len(parts) >= 2 and parts[0] == os.sep and parts[1] == "var"


def _sweep(parents: Sequence[Path] | None, scratch_root: Path, registered: set[str]) -> list[Path]:
    if parents is None:
        return []
    # A single path is not a list of parents. A str would otherwise iterate
    # one character at a time and stat nonsense paths at exit.
    if isinstance(parents, (str, bytes, os.PathLike)):
        parents = [Path(os.fsdecode(parents) if isinstance(parents, bytes) else parents)]
    try:
        scratch = Path(os.path.realpath(scratch_root))
    except OSError:
        return []
    # One pass. A pool neighbor may still be resumed into a kept worktree in
    # this same main tmp; deleting that directory out from under it is worse
    # than leaving an orphan until the next exit.
    cwds = _process_cwds()
    removed: list[Path] = []
    for parent in parents:
        try:
            removed.extend(_sweep_parent(Path(parent), scratch, cwds, registered))
        except Exception:
            continue
    return removed


def _sweep_parent(parent: Path, scratch: Path, cwds: list[str], registered: set[str]) -> list[Path]:
    try:
        if not parent.is_dir():
            return []
        parent_real = Path(os.path.realpath(parent))
    except OSError:
        return []
    removed: list[Path] = []
    try:
        entries = list(os.scandir(parent_real))
    except OSError:
        return []
    for entry in entries:
        try:
            if not entry.name.startswith("doliosb-"):
                continue
            if entry.is_symlink():
                continue
            if not entry.is_dir(follow_symlinks=False):
                continue
            path = Path(entry.path)
            # Not recorded by this process: left by an earlier run. Keep it.
            if os.path.realpath(path) not in registered:
                continue
            if not _is_orphan(path, scratch, cwds):
                continue
            if _remove_real_dir(path):
                removed.append(path)
        except Exception:
            continue
    return removed


def _process_cwds() -> list[str]:
    """Absolute cwds of live processes, as readlink reports them.

    readlink only. Do not realpath the cwd: that stats the target, and a dead
    mount would stall interpreter exit. Permission errors on another user's
    /proc entries are skipped.
    """
    found: list[str] = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        try:
            raw = os.readlink("/proc/%s/cwd" % name)
        except OSError:
            continue
        if not raw.startswith(os.sep):
            continue
        found.append(raw)
    return found


def _cwd_inside(path: Path, cwds: list[str]) -> bool:
    spellings = [os.fspath(path)]
    try:
        spellings.append(os.path.realpath(path))
    except OSError:
        return True
    for directory in spellings:
        prefix = directory + os.sep
        for cwd in cwds:
            if cwd == directory or cwd.startswith(prefix):
                return True
    return False


def _is_orphan(path: Path, scratch: Path, cwds: list[str]) -> bool:
    if _protects_checkout(path, scratch) or _cwd_inside(path, cwds):
        return False
    gitdir = _worktree_gitdir(path)
    if gitdir is None:
        return False
    # Owned and missing. A gitdir outside the scratch is not stat'd, so a path
    # on a dead mount cannot stall exit. Symlinks are followed only while they
    # stay under scratch/<name>-tests.
    return _missing_owned(gitdir, scratch)


def _missing_owned(gitdir: Path, scratch: Path) -> bool:
    """True when gitdir is under scratch/<name>-tests and that path is gone.

    normpath (no filesystem) runs first. Only a path that is already lexically
    owned is walked, and the walk uses lstat so a symlink is not followed until
    its target is checked. A link that leaves the owned tree is not an orphan.
    """
    norm = Path(os.path.normpath(os.fspath(gitdir)))
    if not norm.is_absolute() or not _owned_by_scratch(norm, scratch):
        return False
    try:
        _walk_owned(norm, scratch, 0)
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    return False


def _walk_owned(path: Path, scratch: Path, depth: int) -> None:
    if depth > 16:
        raise ValueError("symlink depth")
    norm = Path(os.path.normpath(os.fspath(path)))
    if not _owned_by_scratch(norm, scratch):
        raise ValueError("outside")
    current = scratch
    parts = norm.relative_to(scratch).parts
    for index, part in enumerate(parts):
        if part in (os.curdir, os.pardir):
            raise ValueError("dot")
        nxt = current / part
        try:
            st = os.lstat(nxt)
        except FileNotFoundError:
            raise
        if not stat.S_ISLNK(st.st_mode):
            current = nxt
            continue
        try:
            link = os.readlink(nxt)
        except OSError as exc:
            raise ValueError("readlink") from exc
        target = Path(link) if os.path.isabs(link) else current / link
        rest = parts[index + 1 :]
        if rest:
            target = target.joinpath(*rest)
        _walk_owned(target, scratch, depth + 1)
        return


def _owned_by_scratch(resolved: Path, scratch: Path) -> bool:
    """True when resolved is under scratch/<name>/... and name ends with -tests.

    Component check, after realpath, so scratch/sweep-tests/../sweep-tests-evil
    and scratch/pg/.../cloud-build-tests are not owned. A string prefix would
    treat both as owned.
    """
    try:
        rel = resolved.relative_to(scratch)
    except ValueError:
        return False
    if not rel.parts:
        return False
    name = rel.parts[0]
    if name in (os.curdir, os.pardir):
        return False
    return name.endswith(_TESTS_SUFFIX)


def _protects_checkout(path: Path, scratch: Path) -> bool:
    """True when deleting path would take the checkout, the scratch, or cwd with it.

    The lane worktree itself is named doliosb-* and sits in the main checkout
    tmp next to real build leftovers. Its gitdir is not under tmp/*-tests, and
    it is also a parent of the scratch, so either check keeps it.
    """
    try:
        real = Path(os.path.realpath(path))
        roots = [scratch, Path(os.path.realpath(Path(__file__).resolve().parents[1]))]
        roots.append(Path(os.path.realpath(os.getcwd())))
    except OSError:
        return True
    for root in roots:
        try:
            root.relative_to(real)
        except ValueError:
            continue
        return True
    return False


def _worktree_gitdir(worktree: Path) -> Path | None:
    git_file = worktree / ".git"
    try:
        st = os.lstat(git_file)
    except OSError:
        return None
    if not _is_regular(git_file, st):
        return None
    line = _first_line(git_file)
    if line is None:
        return None
    return _gitdir_from_line(line, worktree)


def _is_regular(path: Path, st: os.stat_result | None = None) -> bool:
    """True for a regular file. A symlink is never regular, even when its target is."""
    try:
        if st is None:
            st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return False
    return stat.S_ISREG(st.st_mode)


def _first_line(path: Path) -> str | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not _is_regular(path, st) or st.st_size > _GITDIR_MAX:
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            line = handle.readline(_GITDIR_MAX)
    except OSError:
        return None
    if not line or ("\n" not in line and len(line) >= _GITDIR_MAX):
        return None
    return line.strip()


def _gitdir_from_line(line: str, base: Path) -> Path | None:
    if not line.startswith("gitdir:"):
        return None
    raw = line[len("gitdir:") :].strip()
    if not raw or "\x00" in raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        # git resolves a relative gitdir against the directory that holds the
        # .git file, not against the process cwd.
        path = base / path
    return path


def _remove_real_dir(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    # Re-check at the open. shutil.rmtree refuses a symlink that lost the race
    # with lstat (the fd path compares lstat with fstat) and does not follow
    # directory symlinks inside the tree. ignore_errors covers a parallel sweep
    # deleting the same orphan.
    shutil.rmtree(path, ignore_errors=True)
    try:
        return not os.path.lexists(path)
    except OSError:
        return False
