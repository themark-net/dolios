"""Reusable secure key storage for Dolios local and free-tier tools.

Keys live as `<key_dir>/<provider>.key` files (mode 0600) inside a directory
owned by the current user with mode 0700. Reads and writes fail closed on
symlinks, loose permissions, foreign ownership, and directories inside a git
checkout. Errors and reports never contain key material.
"""
from __future__ import annotations

import os
import re
import secrets
import stat
from pathlib import Path

PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_KEY_BYTES = 8192
DIR_MODE = 0o700
FILE_MODE = 0o600
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


class KeyStoreError(Exception):
    """A sanitized key-store failure. Messages never include key material.

    `fix` is an optional one-command remediation hint for humans.
    """

    def __init__(self, message: str, *, fix: str | None = None, missing: bool = False):
        super().__init__(message)
        self.fix = fix
        self.missing = missing


def validate_provider(provider: str) -> str:
    if not isinstance(provider, str) or not PROVIDER_RE.match(provider):
        raise KeyStoreError("invalid provider name (use lowercase letters, digits, '-' or '_')")
    return provider


def env_var_name(provider: str) -> str:
    return validate_provider(provider).upper().replace("-", "_") + "_API_KEY"


def _abs(path: str | os.PathLike) -> Path:
    return Path(os.path.abspath(os.path.expanduser(os.fspath(path))))


def _xdg_base() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg and Path(xdg).expanduser().is_absolute():
        return _abs(xdg)
    return _abs(Path.home() / ".config")


def resolve_key_dir(key_dir: str | os.PathLike | None = None) -> tuple[Path, str, bool]:
    """Return (directory, source label, explicit).

    Precedence: explicit argument, DOLIOS_KEY_DIR, DOLIOS_FREE_TIER_KEYS_DIR,
    XDG_CONFIG_HOME/dolios/keys, ~/.config/dolios/keys. `explicit` is true
    when the caller or an environment variable chose the directory; legacy
    fallback locations are then not consulted.
    """
    if key_dir is not None and str(key_dir).strip():
        return _abs(key_dir), "argument", True
    for name in ("DOLIOS_KEY_DIR", "DOLIOS_FREE_TIER_KEYS_DIR"):
        value = os.environ.get(name, "").strip()
        if value:
            return _abs(value), name, True
    return _xdg_base() / "dolios" / "keys", "default", False


def legacy_key_dirs() -> list[Path]:
    """Older free-tier key locations, read only when the primary store lacks a key."""
    out: list[Path] = []
    for candidate in (_xdg_base() / "free-tier-keys", _abs(Path.home() / ".config") / "free-tier-keys"):
        if candidate not in out:
            out.append(candidate)
    return out


def display_path(path: Path) -> str:
    """Show a path with the home directory abbreviated, for human output."""
    try:
        home = _abs(Path.home())
        rel = path.relative_to(home)
        return "~/" + str(rel) if str(rel) != "." else "~"
    except (ValueError, RuntimeError):
        return str(path)


OUTSIDE_REPO_FIX = "choose a directory outside any git checkout, e.g. --key-dir ~/.config/dolios/keys"
HARDLINK_FIX = "remove the extra hard links to this key file, then run: python3 scripts/free_tier.py keys doctor"


def inside_git_repo(path: Path) -> bool:
    """True when the lexical or resolved path, or any ancestor, is inside a git checkout.

    Resolving symlinks catches parent directories that lead into a checkout.
    Nonexistent leaves are fine: their existing ancestors are still checked.
    """
    lexical = _abs(path)
    try:
        resolved = Path(os.path.realpath(lexical))
    except (OSError, RuntimeError, ValueError):
        return True
    paths = [lexical]
    if resolved != lexical:
        paths.append(resolved)
    for current in paths:
        for candidate in (current, *current.parents):
            try:
                os.lstat(candidate / ".git")
                return True
            except FileNotFoundError:
                continue
            except OSError:
                return True
    return False


def _lstat(path: Path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def check_dir(path: Path, *, label: str = "key directory") -> dict:
    """Inspect a key directory without following symlinks. Never raises for findings."""
    info = _check_dir(path, label=label)
    if inside_git_repo(path):
        info["fixable"] = False
        info["fix"] = OUTSIDE_REPO_FIX
    return info


def _check_dir(path: Path, *, label: str = "key directory") -> dict:
    info: dict = {"path": display_path(path), "exists": False, "ok": False, "problems": [], "fixable": False}
    in_repo = inside_git_repo(path)
    st = _lstat(path)
    if in_repo:
        info["problems"].append(f"{label} is inside a git checkout; keys must not be stored in a repository")
        info["fix"] = OUTSIDE_REPO_FIX
    if st is None:
        info["missing"] = True
        if not info["problems"]:
            info["ok"] = True
        return info
    info["exists"] = True
    if stat.S_ISLNK(st.st_mode):
        info["problems"].append(f"{label} is a symlink; refusing to follow it")
        info["fix"] = "replace the symlink with a real directory owned by you (mode 0700)"
        return info
    if not stat.S_ISDIR(st.st_mode):
        info["problems"].append(f"{label} is not a directory")
        return info
    if st.st_uid != os.getuid():
        info["problems"].append(f"{label} is not owned by the current user")
        info["fix"] = "use a key directory owned by your user"
        return info
    mode = stat.S_IMODE(st.st_mode)
    info["mode"] = format(mode, "04o")
    if mode != DIR_MODE:
        info["problems"].append(f"{label} mode is {mode:04o}; it must be 0700")
        info["fixable"] = not in_repo
        info["fix"] = f"chmod 700 {display_path(path)}  (or: python3 scripts/free_tier.py keys doctor --fix)"
    if not info["problems"]:
        info["ok"] = True
    return info


def _require_dir_ok(path: Path) -> None:
    info = check_dir(path)
    if not info["ok"]:
        raise KeyStoreError("; ".join(info["problems"]), fix=info.get("fix"))
    if not info["exists"]:
        raise KeyStoreError("key directory does not exist", missing=True,
                            fix="python3 scripts/free_tier.py keys setup")


def read_key_file(path: Path, provider: str, *, check_parent_dir: bool = True) -> str:
    """Read one key file with fail-closed symlink, type, owner, and mode checks."""
    provider = validate_provider(provider)
    path = _abs(path)
    if inside_git_repo(path.parent):
        raise KeyStoreError(f"{provider}: key file is inside a git checkout; refusing to read it",
                            fix="move the key file outside any git checkout")
    if check_parent_dir:
        _require_dir_ok(path.parent)
    st = _lstat(path)
    if st is None:
        raise KeyStoreError(f"{provider}: API key is missing", missing=True)
    problems = check_file_stat(st, f"{provider}: key file")
    if problems:
        fix = None
        if any("hard links" in p for p in problems):
            fix = HARDLINK_FIX
        elif not any("symlink" in p or "owned" in p or "regular" in p for p in problems):
            fix = "python3 scripts/free_tier.py keys doctor --fix"
        raise KeyStoreError("; ".join(problems), fix=fix)
    try:
        fd = os.open(path, os.O_RDONLY | _NOFOLLOW | _NONBLOCK)
    except OSError:
        raise KeyStoreError(f"{provider}: cannot read API key file") from None
    data = b""
    try:
        info = os.fstat(fd)
        problems = check_file_stat(info, f"{provider}: key file")
        if problems:
            raise KeyStoreError("; ".join(problems))
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_KEY_BYTES:
                raise KeyStoreError(f"{provider}: key file is too large")
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    return normalize_key(data, provider)


def check_file_stat(st, label: str) -> list[str]:
    if stat.S_ISLNK(st.st_mode):
        return [f"{label} is a symlink; refusing to follow it"]
    problems = []
    if not stat.S_ISREG(st.st_mode):
        problems.append(f"{label} is not a regular file")
    elif st.st_nlink > 1:
        problems.append(f"{label} has multiple hard links; refusing to use it")
    if st.st_uid != os.getuid():
        problems.append(f"{label} is not owned by the current user")
    mode = stat.S_IMODE(st.st_mode)
    if mode != FILE_MODE:
        problems.append(f"{label} mode is {mode:04o}; it must be 0600 (chmod 600)")
    return problems


def normalize_key(value: str | bytes, provider: str = "key") -> str:
    """Validate key material. Error messages never echo the value."""
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeError:
            raise KeyStoreError(f"{provider}: API key has an invalid format") from None
    if not isinstance(value, str):
        raise KeyStoreError(f"{provider}: API key has an invalid format")
    value = value.rstrip("\r\n")
    if not value.strip():
        raise KeyStoreError(f"{provider}: API key is empty")
    if any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise KeyStoreError(f"{provider}: API key has an invalid format")
    if len(value) > MAX_KEY_BYTES:
        raise KeyStoreError(f"{provider}: API key is too large")
    return value


def _present(path: Path) -> bool:
    return _lstat(path) is not None


def locate_key(provider: str, key_dir: str | os.PathLike | None = None) -> dict:
    """Describe where a provider key would load from, without exposing problems' values."""
    provider = validate_provider(provider)
    name = env_var_name(provider)
    result: dict = {"provider": provider}
    env_value = os.environ.get(name)
    if env_value is not None and env_value.strip():
        result["source"] = f"environment {name}"
        try:
            result["value"] = normalize_key(env_value.strip(), provider)
        except KeyStoreError as exc:
            result["error"] = str(exc)
        return result
    explicit = os.environ.get(name + "_FILE", "").strip()
    if explicit:
        result["source"] = f"file from {name}_FILE"
        try:
            result["value"] = read_key_file(Path(explicit), provider, check_parent_dir=False)
        except KeyStoreError as exc:
            result["error"] = str(exc)
            result["fix"] = exc.fix
        return result
    directory, _dir_source, explicit_dir = resolve_key_dir(key_dir)
    candidates = [(directory, "key store")]
    if not explicit_dir:
        candidates += [(legacy, "legacy key store") for legacy in legacy_key_dirs() if legacy != directory]
    for folder, label in candidates:
        path = folder / f"{provider}.key"
        if not _present(path):
            continue
        result["source"] = label
        result["location"] = display_path(path)
        try:
            result["value"] = read_key_file(path, provider)
        except KeyStoreError as exc:
            result["error"] = str(exc)
            result["fix"] = exc.fix
        return result
    result["source"] = "none"
    result["error"] = f"{provider}: API key is missing"
    result["missing"] = True
    result["fix"] = f"python3 scripts/free_tier.py keys set {provider}"
    return result


def load_key(provider: str, key_dir: str | os.PathLike | None = None) -> str:
    found = locate_key(provider, key_dir)
    if "value" in found:
        return found["value"]
    raise KeyStoreError(found.get("error", f"{provider}: API key is missing"),
                        fix=found.get("fix"), missing=bool(found.get("missing")))


def ensure_dir(key_dir: str | os.PathLike | None = None, *, fix_perms: bool = True) -> Path:
    """Create the key directory with mode 0700, or tighten it when safe."""
    directory, _, _ = resolve_key_dir(key_dir)
    if inside_git_repo(directory):
        raise KeyStoreError("key directory is inside a git checkout; keys must not be stored in a repository",
                            fix=OUTSIDE_REPO_FIX)
    st = _lstat(directory)
    if st is None:
        missing = []
        current = directory
        while _lstat(current) is None:
            missing.append(current)
            if current.parent == current:
                break
            current = current.parent
        for folder in reversed(missing):
            try:
                os.mkdir(folder, DIR_MODE)
            except FileExistsError:
                pass
            fst = _lstat(folder)
            if fst is not None and stat.S_ISDIR(fst.st_mode) and fst.st_uid == os.getuid() \
                    and folder in (directory, directory.parent):
                # Newly created store (and its dolios config parent) stay private.
                if folder == directory or not (stat.S_IMODE(fst.st_mode) & 0o077):
                    os.chmod(folder, DIR_MODE)
        st = _lstat(directory)
    if st is None:
        raise KeyStoreError("cannot create key directory")
    if stat.S_ISLNK(st.st_mode):
        raise KeyStoreError("key directory is a symlink; refusing to follow it")
    if not stat.S_ISDIR(st.st_mode):
        raise KeyStoreError("key directory path is not a directory")
    if st.st_uid != os.getuid():
        raise KeyStoreError("key directory is not owned by the current user")
    if stat.S_IMODE(st.st_mode) != DIR_MODE:
        if not fix_perms:
            raise KeyStoreError(
                f"key directory mode is {stat.S_IMODE(st.st_mode):04o}; it must be 0700",
                fix="python3 scripts/free_tier.py keys init --fix-perms")
        try:
            repaired = _repair_mode(directory, directory=True)
        except OSError:
            repaired = False
        if not repaired:
            raise KeyStoreError(
                f"key directory mode is {stat.S_IMODE(st.st_mode):04o}; it must be 0700",
                fix="python3 scripts/free_tier.py keys init --fix-perms")
    _require_dir_ok(directory)
    return directory


def _repair_mode(path: Path, *, directory: bool) -> bool:
    """Set exact private permissions on an owned, non-symlink path outside git.

    Hardlinked files are never changed. Returns False when repair is unsafe.
    """
    if inside_git_repo(path if directory else path.parent):
        return False
    st = _lstat(path)
    if st is None or st.st_uid != os.getuid():
        return False

    def safe(info) -> bool:
        if info.st_uid != os.getuid():
            return False
        if directory:
            return stat.S_ISDIR(info.st_mode)
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1

    if not safe(st):
        return False
    mode = DIR_MODE if directory else FILE_MODE
    flags = os.O_RDONLY | _NOFOLLOW | _NONBLOCK
    if directory:
        flags |= getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(path, flags)
    except PermissionError:
        # An owned path without read permission cannot be opened. Recheck it
        # immediately before using the platform's non-following chmod.
        again = _lstat(path)
        if again is None or not safe(again) or (again.st_dev, again.st_ino) != (st.st_dev, st.st_ino):
            return False
        os.chmod(path, mode, follow_symlinks=False)
        return True
    try:
        if not safe(os.fstat(fd)):
            return False
        os.fchmod(fd, mode)
        return True
    finally:
        os.close(fd)


def set_key(provider: str, value: str | bytes, key_dir: str | os.PathLike | None = None) -> Path:
    """Atomically store a key as <key_dir>/<provider>.key with mode 0600."""
    provider = validate_provider(provider)
    clean = normalize_key(value, provider)
    directory = ensure_dir(key_dir, fix_perms=True)
    target = directory / f"{provider}.key"
    st = _lstat(target)
    if st is not None and stat.S_ISLNK(st.st_mode):
        raise KeyStoreError(f"{provider}: existing key file is a symlink; refusing to replace it")
    if st is not None and not stat.S_ISREG(st.st_mode):
        raise KeyStoreError(f"{provider}: existing key path is not a regular file")
    if st is not None and st.st_uid != os.getuid():
        raise KeyStoreError(f"{provider}: existing key file is not owned by the current user")
    if st is not None and st.st_nlink > 1:
        raise KeyStoreError(f"{provider}: existing key file has multiple hard links; refusing to replace it",
                            fix=HARDLINK_FIX)
    dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW)
    tmp_name = f".{provider}.{secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(tmp_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW, FILE_MODE, dir_fd=dir_fd)
        try:
            os.fchmod(fd, FILE_MODE)
            data = (clean + "\n").encode("utf-8")
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_name, target.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.fsync(dir_fd)
    except OSError:
        try:
            os.unlink(tmp_name, dir_fd=dir_fd)
        except OSError:
            pass
        raise KeyStoreError(f"{provider}: cannot write key file") from None
    finally:
        os.close(dir_fd)
    return target


def unset_key(provider: str, key_dir: str | os.PathLike | None = None) -> bool:
    """Remove a stored key. Returns False when no key file existed."""
    provider = validate_provider(provider)
    directory, _, _ = resolve_key_dir(key_dir)
    if _lstat(directory) is None:
        return False
    _require_dir_ok(directory)
    target = directory / f"{provider}.key"
    st = _lstat(target)
    if st is None:
        return False
    if stat.S_ISLNK(st.st_mode):
        raise KeyStoreError(f"{provider}: key file is a symlink; refusing to remove it",
                            fix="inspect the symlink and remove it manually if it is no longer needed")
    if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
        raise KeyStoreError(f"{provider}: key path is a directory; refusing to remove it")
    try:
        os.unlink(target)
    except OSError:
        raise KeyStoreError(f"{provider}: cannot remove key file") from None
    return True


def stored_providers(directory: Path) -> list[str]:
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    out = []
    for name in sorted(names):
        if name.endswith(".key") and PROVIDER_RE.match(name[:-4]):
            out.append(name[:-4])
    return out


def status(providers, key_dir=None) -> dict:
    directory, dir_source, _explicit = resolve_key_dir(key_dir)
    report: dict = {
        "key_dir": display_path(directory),
        "key_dir_source": dir_source,
        "directory": check_dir(directory),
        "providers": {},
    }
    for provider in providers:
        found = locate_key(provider, key_dir)
        row: dict = {"configured": "value" in found, "source": found["source"]}
        if "value" in found:
            row["length"] = len(found["value"])
        else:
            row["problem"] = found.get("error")
            if found.get("fix"):
                row["fix"] = found["fix"]
        if "location" in found:
            row["location"] = found["location"]
        report["providers"][provider] = row
    return report


def doctor(providers, key_dir=None, *, fix: bool = False) -> dict:
    """Check key-store security. With fix=True, repair safe permission problems."""
    directory, dir_source, explicit = resolve_key_dir(key_dir)

    def scan():
        issues: list[dict] = []
        dinfo = check_dir(directory)
        if not dinfo["ok"]:
            issues.append({"where": "key directory", "problem": "; ".join(dinfo["problems"]),
                           "fix": dinfo.get("fix"), "fixable": bool(dinfo.get("fixable"))})
        folders = [directory]
        if not explicit:
            folders += [d for d in legacy_key_dirs() if d != directory and _lstat(d) is not None]
        files = []
        for folder in folders:
            finfo = check_dir(folder)
            fst = _lstat(folder)
            if folder != directory and not finfo["ok"]:
                issues.append({"where": "legacy:" + str(folder),
                               "problem": "; ".join(finfo["problems"]),
                               "fix": finfo.get("fix"), "fixable": bool(finfo.get("fixable"))})
            if fst is None or not stat.S_ISDIR(fst.st_mode):
                continue
            for provider in stored_providers(folder):
                path = folder / f"{provider}.key"
                st = _lstat(path)
                if st is None:
                    continue
                row: dict = {"provider": provider, "location": display_path(path), "ok": True,
                             "mode": format(stat.S_IMODE(st.st_mode), "04o"),
                             "owner_ok": st.st_uid == os.getuid()}
                problems = check_file_stat(st, f"{provider}: key file")
                if problems:
                    in_repo = inside_git_repo(folder)
                    if in_repo:
                        problems = [p.replace(" (chmod 600)", "") for p in problems]
                    row["ok"] = False
                    row["problems"] = problems
                    hardlinked = stat.S_ISREG(st.st_mode) and st.st_nlink > 1
                    fixable = (bool(finfo["ok"] or finfo.get("fixable")) and st.st_uid == os.getuid()
                               and stat.S_ISREG(st.st_mode) and not hardlinked and not in_repo)
                    if in_repo:
                        file_fix = OUTSIDE_REPO_FIX
                    elif hardlinked:
                        file_fix = HARDLINK_FIX
                    elif fixable:
                        file_fix = f"chmod 600 {display_path(path)}  (or: python3 scripts/free_tier.py keys doctor --fix)"
                    else:
                        file_fix = "replace it with an owner-only regular file (not a symlink)"
                    issues.append({"where": "file:" + str(path), "problem": "; ".join(problems),
                                   "fixable": fixable, "fix": file_fix})
                files.append(row)
        env = {}
        for provider in providers:
            name = env_var_name(provider)
            env[provider] = {
                "env_set": bool(os.environ.get(name, "").strip()),
                "file_env_set": bool(os.environ.get(name + "_FILE", "").strip()),
            }
            found = locate_key(provider, key_dir)
            if "value" not in found and not found.get("missing"):
                problem = found.get("error", "unusable key")
                if not any(problem in i["problem"] or i["problem"] in problem for i in issues):
                    issues.append({"where": provider, "problem": problem, "fix": found.get("fix"),
                                   "fixable": False})
        return {"directory": dinfo, "files": files, "env": env}, issues

    state, findings = scan()
    fixed: list[str] = []
    if fix and findings:
        for issue in list(findings):
            if not issue.get("fixable"):
                continue
            where = issue["where"]
            try:
                if where == "key directory":
                    if _repair_mode(directory, directory=True):
                        fixed.append(f"set {display_path(directory)} to 0700")
                elif where.startswith("legacy:"):
                    folder = Path(where[len("legacy:"):])
                    if _repair_mode(folder, directory=True):
                        fixed.append(f"set {display_path(folder)} to 0700")
                elif where.startswith("file:"):
                    path = Path(where[len("file:"):])
                    parent = check_dir(path.parent)
                    if parent["ok"] and _repair_mode(path, directory=False):
                        fixed.append(f"set {display_path(path)} to 0600")
            except OSError:
                pass
        state, findings = scan()
    shown = []
    for issue in findings:
        item = dict(issue)
        where = item["where"]
        if where.startswith("legacy:"):
            item["where"] = "legacy key directory " + display_path(Path(where[len("legacy:"):]))
        elif where.startswith("file:"):
            item["where"] = display_path(Path(where[len("file:"):]))
        shown.append(item)
    return {
        "key_dir": display_path(directory),
        "key_dir_source": dir_source,
        **state,
        "fixed": fixed,
        "findings": shown,
        "ok": not shown,
    }
