#!/usr/bin/env python3
"""Run a slug's trusted check at the landed main commit and write a bound receipt.

  integrate_main_check.py --root WT --slug SLUG --receipt PATH --expect-sha SHA --nonce N
  integrate_main_check.py --bind-existing ...   (bind an unchanged run-on-main.sh receipt)

Runs after an integrate land. --root is the lane worktree whose HEAD is the
commit that was just pushed to origin/main; it is used for git checks only.
The check never runs there: it runs from a fresh export (git archive into a
private 0700 temp dir, removed after) of the landed tree with PRE_MAIN's
copies of every lane-editable path (--pre-main; lane_path_guard integrate
globs), so ignored or untracked files (a planted __pycache__/*.pyc) and lane
edits to fixtures or smoke files are not there. Bytecode in the export is
stripped, and python runs with -B and a pycache prefix on the sandbox tmpfs.
Only trusted code runs:

  * data/main-checks.json "checks"[slug] -> {"script", "sha256", "timeout",
    "net", "pass"}. The script must be scripts/main_checks/<slug>.py (realpath
    under the repo root, no symlink anywhere on the path, a regular file) and
    its bytes must hash to "sha256". lane_path_guard parks every lane kind on
    scripts/, data/main-checks.json and this file, so a lane cannot change them.
  * The check runs in a bwrap sandbox: only /usr, /bin, /lib*, a few /etc
    files, the repo root, the tool cache and the venv interpreter are bound
    (read-only, at their own paths); $HOME, /root, /var, /opt, /run are not
    there. A tmpfs /tmp is HOME and the only writable place; a clean env, a
    new session and
    process group. No "net": no network. "net": "loopback" with "ports":
    [p, ...] runs under pasta in its own netns: only lo, each declared port
    forwarded to the host's 127.0.0.1 (Phoenix 6006), no route anywhere else.
    Any other "net" value is refused. No pasta, or a pasta that cannot
    start a command, fails closed (sandbox-unavailable).
    No working bwrap = fail closed (exit 1, sandbox-unavailable).
  * It must exit 0 and print one JSON object. With "pass" every named field
    must match exactly (type too); without it "outcome" must be exactly "pass".
  * A timeout kills the whole process group.

Exit 0: passed; PATH holds a pipeline receipt with main_sha = HEAD and
land_nonce = N. Exit 3: needs-main-check (no registry entry). Exit 1: failed,
refused or HEAD is not the landed SHA on origin/main. On exit 1 or 3 any
receipt at PATH is removed so an old receipt cannot stand in for this land.
One coded line on stdout or stderr; raw check output is never printed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,80}")
NONCE = re.compile(r"[0-9a-f]{16,64}")
REGISTRY = "data/main-checks.json"
TRUSTED_DIR = "scripts/main_checks"
BWRAP_PATHS = ("/usr/bin/bwrap", "/bin/bwrap")
PASTA_PATHS = ("/usr/bin/pasta", "/bin/pasta")
SYSTEM_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
ETC_FILES = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/alternatives",
             "/etc/ssl", "/etc/ca-certificates", "/etc/hosts", "/etc/nsswitch.conf",
             "/etc/localtime", "/etc/passwd", "/etc/group", "/etc/resolv.conf", "/etc/gai.conf")
SAFE_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPYCACHEPREFIX": "/tmp/pycache"}
BYTECODE = (".pyc", ".pyo")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _cache() -> str:
    raw = os.environ.get("DOLIOS_TOOL_CACHE", "").strip()
    return raw or str(Path.home() / ".cache" / "dolios")


def _lane_editable(slug: str):
    """lane_path_guard's integrate allowlist: the only paths a lane can change."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import lane_path_guard as guard
    finally:
        sys.path.pop(0)
    globs = guard.allow_globs("integrate", slug)
    return lambda rel: any(guard._match(rel, g) for g in globs) or guard._smoke_ok(rel, slug)


def _any_editable():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import lane_path_guard as guard
    finally:
        sys.path.pop(0)
    return guard.lane_editable_any


def check_tree(git_root: Path, sha: str, pre_main: str | None, slug: str,
               exclude_editable: bool = False) -> str | None:
    """The tree a main check runs on, built in a throwaway index (nothing in
    the worktree changes).

    exclude_editable (registry checks, lane and tick recheck alike): the
    landed tree minus every path any lane kind may write for any slug
    (lane_path_guard.lane_editable_any). No lane content can reach a pinned
    check, whatever base it runs at.
    Otherwise (run-on-main): the landed tree with this slug's lane-editable
    paths replaced by PRE_MAIN's copy (lane-added ones dropped)."""
    with tempfile.TemporaryDirectory(prefix="dolios-mc-index-") as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))

        def g(*args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
            return subprocess.run(["git", "-C", str(git_root), *args], input=data, capture_output=True,
                                  env=env, timeout=120)

        if g("read-tree", f"{sha}^{{tree}}").returncode != 0:
            return None
        if exclude_editable:
            any_editable = _any_editable()
            listed = g("ls-files", "-z")
            if listed.returncode != 0:
                return None
            drop = [p for p in listed.stdout.split(b"\0")
                    if p and any_editable(p.decode("utf-8", "surrogateescape"))]
            if drop and g("update-index", "-z", "--force-remove", "--stdin",
                          data=b"\0".join(drop) + b"\0").returncode != 0:
                return None
        elif pre_main:
            editable = _lane_editable(slug)
            listed = g("ls-files", "-z")
            if listed.returncode != 0:
                return None
            drop = [p for p in listed.stdout.split(b"\0") if p and editable(p.decode("utf-8", "surrogateescape"))]
            if drop and g("update-index", "-z", "--force-remove", "--stdin",
                          data=b"\0".join(drop) + b"\0").returncode != 0:
                return None
            pre = g("ls-tree", "-r", "-z", "--full-tree", pre_main)
            if pre.returncode != 0:
                return None
            keep = [e for e in pre.stdout.split(b"\0")
                    if e and editable(e.split(b"\t", 1)[1].decode("utf-8", "surrogateescape"))]
            if keep and g("update-index", "-z", "--index-info", data=b"\0".join(keep) + b"\0").returncode != 0:
                return None
        tree = g("write-tree")
        out = tree.stdout.decode().strip()
        return out if tree.returncode == 0 and SHA.fullmatch(out) else None


def strip_bytecode(top: Path) -> int:
    """Remove every __pycache__ dir and .pyc/.pyo file (defense in depth: an
    export of tracked content has none unless main tracks one)."""
    removed = 0
    for dirpath, dirnames, filenames in os.walk(top):
        for name in list(dirnames):
            if name == "__pycache__":
                shutil.rmtree(os.path.join(dirpath, name), ignore_errors=True)
                dirnames.remove(name)
                removed += 1
        for name in filenames:
            if name.endswith(BYTECODE):
                os.unlink(os.path.join(dirpath, name))
                removed += 1
    return removed


def export_tree(git_root: Path, tree: str, slug: str, prefix: str | None = None) -> Path | None:
    """git archive TREE into a fresh private (0700) temp dir outside any worktree."""
    dest = Path(tempfile.mkdtemp(prefix=prefix or f"dolios-mc-{slug}-"))
    os.chmod(dest, 0o700)
    try:
        arch = subprocess.Popen(["git", "-C", str(git_root), "archive", "--format=tar", tree],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        untar = subprocess.run(["tar", "-x", "-f", "-", "-C", str(dest), "--no-same-owner"],
                               stdin=arch.stdout, capture_output=True, timeout=300)
        arch.stdout.close()
        if arch.wait(timeout=300) != 0 or untar.returncode != 0:
            raise OSError("export failed")
        strip_bytecode(dest)
        return dest
    except (OSError, subprocess.SubprocessError):
        shutil.rmtree(dest, ignore_errors=True)
        return None


def lookup(root: Path, slug: str) -> dict | None:
    try:
        data = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    checks = data.get("checks") if isinstance(data, dict) else None
    entry = checks.get(slug) if isinstance(checks, dict) else None
    if isinstance(entry, dict) and isinstance(entry.get("script"), str):
        return entry
    return None


def trusted_script(root: Path, slug: str, rel: str) -> Path | None:
    """scripts/main_checks/<slug>.py exactly, after normalising, with no symlink anywhere."""
    # Exact string match before any filesystem use: no normalising a lane
    # spelling (scripts//main_checks, ./scripts, ..) into the trusted path.
    if not isinstance(rel, str) or rel != f"{TRUSTED_DIR}/{slug}.py" or posixpath.normpath(rel) != rel:
        return None
    norm = rel
    root_real = Path(os.path.realpath(root))
    path = root_real / norm
    walk = root_real
    for part in norm.split("/"):
        walk = walk / part
        try:
            if stat.S_ISLNK(os.lstat(walk).st_mode):
                return None
        except OSError:
            return None
    real = Path(os.path.realpath(path))
    if real != path:
        return None
    try:
        if not stat.S_ISREG(os.lstat(real).st_mode):
            return None
    except OSError:
        return None
    return real


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_script_once(path: Path) -> bytes | None:
    """The script bytes, read once through an O_NOFOLLOW fd: a regular file
    with one link (no hardlink alias), at most 1 MB. The runner hashes and
    executes exactly these bytes, never the path again."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > 1024 * 1024:
            return None
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            if sum(map(len, chunks)) > 1024 * 1024:
                return None
        return b"".join(chunks)
    finally:
        os.close(fd)


# Runs the hashed bytes from stdin with __file__ set to the trusted path.
STDIN_RUNNER = ("import sys; p = sys.argv[1]; src = sys.stdin.buffer.read(); sys.argv = [p]; "
                "exec(compile(src, p, 'exec'), {'__name__': '__main__', '__file__': p, "
                "'__builtins__': __builtins__})")


def _sandbox_hidden() -> bool:
    # Test/pregate parity only (T3): the runner finds bwrap and pasta by
    # absolute path, so hiding them from PATH (as ubuntu CI lacks them) did
    # not hide them here. This switch can only disable the sandbox, and a
    # disabled sandbox fails closed (sandbox-unavailable).
    return os.environ.get("DOLIOS_TEST_HIDE_SANDBOX") == "1"


def bwrap_path() -> str | None:
    if _sandbox_hidden():
        return None
    for cand in BWRAP_PATHS:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


UV_PYTHON_RE = re.compile(r"/uv/python/cpython-[0-9][0-9A-Za-z.+_-]*$")


def venv_base_ok(base: str) -> bool:
    """A venv interpreter base to bind. Under /home or /root only a single uv
    python install dir (.../uv/python/cpython-X); never a home, ~/.local or
    another broad dir. Elsewhere: an install dir with bin/, not / or a top dir."""
    if not os.path.isdir(base) or base.count("/") < 2:
        return False
    home = os.path.realpath(Path.home())
    under_home = home not in ("", "/") and (base == home or base.startswith(home.rstrip("/") + "/"))
    if base == "/home" or base.startswith(("/home/", "/root")) or under_home:
        return UV_PYTHON_RE.search(base) is not None and base != home
    return os.path.isdir(os.path.join(base, "bin"))


CACHE_ENTRY_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,80}(/[A-Za-z0-9_][A-Za-z0-9._-]{0,80}){0,3}")


def cache_binds(cache_real: str, entries) -> list[str] | None:
    """The tool-cache paths a check may see (FU1): the registry's "cache" list,
    e.g. ["tools/phoenix", "tools/otel"]; none when absent. Each must stay
    inside the cache after symlinks. None when the list is malformed."""
    if entries is None:
        return []
    if not isinstance(entries, list) or len(entries) > 16:
        return None
    out: list[str] = []
    for rel in entries:
        if not isinstance(rel, str) or CACHE_ENTRY_RE.fullmatch(rel) is None or ".." in rel.split("/"):
            return None
        path = os.path.join(cache_real, rel)
        real = os.path.realpath(path)
        if os.path.commonpath([real, cache_real]) != cache_real:
            return None
        if os.path.exists(real) and path not in out:
            out.append(path)
    return out


def venv_homes(cache_real: str, binds: list[str] | None = None) -> list[str]:
    """Interpreter dirs the bound tool venvs link to (uv puts them under ~/.local), read-only."""
    out: list[str] = []
    cfgs = []
    for top in (binds or []):
        if os.path.isdir(top):
            cfgs += sorted(Path(top).glob("venv/pyvenv.cfg")) + sorted(Path(top).glob("*/venv/pyvenv.cfg"))
    for cfg in cfgs:
        try:
            lines = cfg.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            key, _, value = line.partition("=")
            if key.strip() == "home" and value.strip():
                base = os.path.realpath(os.path.dirname(value.strip()))
                if venv_base_ok(base) and base not in out:
                    out.append(base)
    return out


def pasta_path() -> str | None:
    if _sandbox_hidden():
        return None
    for cand in PASTA_PATHS:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def loopback_ports(spec: dict) -> list[int] | None:
    """The registry's declared loopback ports for net "loopback", else None."""
    ports = spec.get("ports")
    if not isinstance(ports, list) or not ports or len(ports) > 8:
        return None
    out = []
    for port in ports:
        if type(port) is not int or not 1 <= port <= 65535:
            return None
        out.append(port)
    return out


def net_wrap(pasta: str, ports: list[int]) -> list[str]:
    """pasta in its own netns with no --config-net: only lo, plus a forward of
    each declared port to the host's 127.0.0.1. No route out, no UDP/ICMP."""
    # -t none: no inbound forward, so a listener inside is not reachable
    # from the host (pasta's default would auto-forward it).
    argv = [pasta, "-q", "--no-udp", "--no-icmp", "-t", "none", "-u", "none"]
    for port in ports:
        argv += ["-T", str(port)]
    return argv + ["--"]


_PROC_MOUNT: dict[str, tuple[str, ...]] = {}


def _locked_proc_refusal(stderr: object) -> bool:
    """True only for bwrap's locked-/proc refusal: "Can't mount proc on /proc:
    Operation not permitted" (case-insensitive). Anything else is not that."""
    if isinstance(stderr, bytes):
        text = stderr.decode("utf-8", "replace")
    elif isinstance(stderr, str):
        text = stderr
    else:
        return False
    text = text.lower()
    return "can't mount proc" in text and "operation not permitted" in text


def _stop_probe(proc: subprocess.Popen) -> None:
    """Kill a timed-out probe and its whole process group, then reap it."""
    pid = getattr(proc, "pid", 0)
    if isinstance(pid, int) and pid > 0:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        proc.kill()
    except (ProcessLookupError, PermissionError, OSError, AttributeError):
        pass
    try:
        proc.communicate()
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError, TypeError):
        pass


def proc_mount_args(bwrap: str) -> list[str]:
    """How the sandbox gets /proc.

    Normally a fresh procfs for the sandbox's own PID namespace ("--proc").
    Inside the lane cage the container runtime masks paths under /proc with
    locked mounts, and the kernel then refuses a fresh procfs in a nested PID
    namespace ("Can't mount proc on /proc: Operation not permitted"). Only on
    that refusal, bind the cage's own /proc read-only instead: it keeps the
    runtime's masks, and the PID namespace is still unshared. Any other probe
    failure (crash, invalid flag, userns error, empty stderr, timeout, or a
    probe that cannot start) keeps the normal fresh procfs, so the sandbox
    fails closed rather than exposing the caller's /proc.

    Deterministic probe outcomes are cached once per bwrap path. A timeout or
    a probe that cannot start is not cached, so the next call probes again."""
    cached = _PROC_MOUNT.get(bwrap)
    if cached is not None:
        return list(cached)
    fresh = ("--proc", "/proc")
    # Popen + communicate, the same shape run_check uses, so tests that stand
    # in a fake Popen keep working.
    try:
        proc = subprocess.Popen([bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
                                 "--dev", "/dev", "--proc", "/proc", "/bin/true"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, env=dict(SAFE_ENV),
                                start_new_session=True)
    except (OSError, AttributeError, TypeError):
        # The probe could not start (or a test double stood in for Popen):
        # keep the normal fresh procfs and do not cache.
        return list(fresh)
    try:
        _out, err = proc.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        _stop_probe(proc)
        return list(fresh)
    except (OSError, AttributeError, TypeError, ValueError):
        _stop_probe(proc)
        return list(fresh)
    if proc.returncode == 0:
        choice = fresh
    elif proc.returncode is not None and _locked_proc_refusal(err):
        choice = ("--ro-bind", "/proc", "/proc")
    else:
        choice = fresh
    _PROC_MOUNT[bwrap] = choice
    return list(choice)


def sandbox_argv(bwrap: str, root: Path, cache: str, net: str, binds: list[str] | None = None) -> list[str]:
    argv = [bwrap, "--unshare-all"]
    if net == "loopback":
        # The netns is pasta's (see net_wrap); bwrap must not replace it.
        argv.append("--share-net")
    argv += ["--die-with-parent", "--new-session", "--clearenv",
             "--dev", "/dev", *proc_mount_args(bwrap), "--tmpfs", "/tmp",
             # Empty runtime and spool dirs: no host unix socket (docker.sock,
             # /run/user, /var/tmp) is reachable even if a bind below held one.
             "--tmpfs", "/run", "--tmpfs", "/var/tmp", "--symlink", "../run", "/var/run"]
    # Not the whole /: only the system dirs a python check needs, a few /etc
    # files, then the repo, the tool cache and the venv interpreter below.
    # $HOME (wherever it is), /root, /var, /opt, /srv and /run are absent.
    for top in SYSTEM_DIRS:
        if os.path.islink(top):
            argv += ["--symlink", os.readlink(top), top]
        elif os.path.isdir(top):
            argv += ["--ro-bind", top, top]
    for item in ETC_FILES:
        if os.path.lexists(item):
            argv += ["--ro-bind", item, item]
    argv += ["--ro-bind", str(root), str(root)]
    cache_real = os.path.realpath(cache)
    if os.path.isdir(cache_real):
        # Only the registry's listed cache paths (FU1), read-only at their
        # own paths so the venvs' absolute links still resolve. The rest of
        # the cache (other tools, locks, sockets) is absent.
        for path in binds or []:
            argv += ["--ro-bind", os.path.realpath(path), path]
        for base in venv_homes(cache_real, binds):
            argv += ["--ro-bind", base, base]
    argv += ["--dir", "/tmp/home", "--chdir", "/tmp"]
    env = dict(SAFE_ENV, HOME="/tmp/home", TMPDIR="/tmp", DOLIOS_TOOL_CACHE=cache_real)
    for key, value in env.items():
        argv += ["--setenv", key, value]
    return argv


def sandbox_ok(bwrap: str | None = None) -> bool:
    bwrap = bwrap or bwrap_path()
    if bwrap is None:
        return False
    try:
        proc = subprocess.run([bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
                               "--tmpfs", "/tmp", "/bin/sh", "-c", "touch /tmp/ok && ! touch /etc/.dolios-rw 2>/dev/null"],
                              capture_output=True, timeout=20, stdin=subprocess.DEVNULL, env=dict(SAFE_ENV))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def pasta_ok(pasta: str | None = None) -> bool:
    """True only when pasta can exec a command. The AppArmor pasta profile
    execs unconfined; under no_new_privs that exec is denied and pasta exits 1."""
    pasta = pasta or pasta_path()
    if pasta is None:
        return False
    try:
        proc = subprocess.run([pasta, "-q", "--no-udp", "--no-icmp", "-t", "none", "-u", "none",
                               "--", "/usr/bin/true"],
                              capture_output=True, timeout=20, stdin=subprocess.DEVNULL, env=dict(SAFE_ENV))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def passes(doc, want) -> bool:
    if not isinstance(doc, dict):
        return False
    if isinstance(want, dict) and want:
        for key, value in want.items():
            if key not in doc:
                return False
            got = doc[key]
            if type(got) is not type(value) or got != value:
                return False
        return True
    return doc.get("outcome") == "pass"


def run_check(root: Path, slug: str, spec: dict, bwrap: str | None = None) -> tuple[int, str]:
    script = trusted_script(root, slug, spec.get("script"))
    if script is None:
        return 2, "check-script-refused"
    pin = spec.get("sha256")
    if not isinstance(pin, str) or re.fullmatch(r"[0-9a-f]{64}", pin) is None:
        return 2, "check-script-unpinned"
    body = read_script_once(script)
    if body is None:
        return 2, "check-script-refused"
    if hashlib.sha256(body).hexdigest() != pin:
        return 2, "check-script-hash-mismatch"
    # The net spec is refused on its own, before any sandbox probe.
    prefix: list[str] = []
    net = "none"
    if spec.get("net") is not None:
        ports = loopback_ports(spec)
        pasta = pasta_path()
        if spec.get("net") != "loopback" or ports is None:
            return 2, "check-net-spec-refused"
        if pasta is None:
            return 2, "sandbox-unavailable"
        if not pasta_ok(pasta):
            return 2, "sandbox-unavailable"
        prefix, net = net_wrap(pasta, ports), "loopback"
    bwrap = bwrap or bwrap_path()
    if bwrap is None or not sandbox_ok(bwrap):
        return 2, "sandbox-unavailable"
    try:
        timeout = max(1, min(int(spec.get("timeout", 60)), 300))
    except (TypeError, ValueError):
        timeout = 60
    binds = cache_binds(os.path.realpath(_cache()), spec.get("cache"))
    if binds is None:
        return 2, "check-cache-spec-refused"
    argv = prefix + sandbox_argv(bwrap, Path(os.path.realpath(root)), _cache(), net, binds) + ["/usr/bin/python3", "-B", "-c", STDIN_RUNNER, str(script)]
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.PIPE, env=dict(SAFE_ENV), start_new_session=True,
                                cwd="/")
    except OSError:
        return 127, "check-not-runnable"
    try:
        out, _ = proc.communicate(input=body, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        return 124, "check-timeout"
    if proc.returncode != 0:
        return proc.returncode, f"check-exit-{proc.returncode}"
    try:
        doc = json.loads((out or b"").decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return 1, "check-output-not-json"
    if not passes(doc, spec.get("pass")):
        return 1, "check-outcome-not-pass"
    return 0, "check-pass"


def write_receipt(dest: Path, doc: dict) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".receipt.", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(doc, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def drop_receipt(dest: Path) -> None:
    try:
        if dest.is_symlink() or dest.exists():
            dest.unlink()
    except OSError:
        pass


def bind_existing(receipt: Path, slug: str, head: str, nonce: str) -> int:
    try:
        if receipt.is_symlink() or not stat.S_ISREG(os.lstat(receipt).st_mode):
            raise ValueError
        doc = json.loads(receipt.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        doc = None
    if (not isinstance(doc, dict) or doc.get("main_sha") != head or doc.get("slug") != slug
            or doc.get("run_kind") not in ("pipeline", "gate")):
        drop_receipt(receipt)
        sys.stderr.write("main-check-failed: run-on-main-receipt-not-this-land\n")
        return 1
    doc["land_nonce"] = nonce
    write_receipt(receipt, doc)
    sys.stdout.write(f"main-check-pass {head}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--expect-sha", required=True)
    ap.add_argument("--nonce", required=True)
    ap.add_argument("--pre-main", default=None,
                    help="Main before the lane: its copies of lane-editable paths replace the lane's in the export.")
    ap.add_argument("--export-prefix", default=None,
                    help="Temp dir name prefix for the export (the lane sweeps a killed run's leftovers by it).")
    ap.add_argument("--print-tree", action="store_true",
                    help="Print the check tree (landed SHA plus PRE_MAIN's lane-editable paths) and exit.")
    ap.add_argument("--bind-existing", action="store_true",
                    help="Do not run a check: bind the receipt an unchanged run-on-main.sh wrote "
                         "(its main_sha must be the landed SHA) to --nonce.")
    args = ap.parse_args(argv)
    root = Path(os.path.realpath(args.root))
    slug = args.slug
    receipt = Path(args.receipt)
    if SLUG.fullmatch(slug) is None or NONCE.fullmatch(args.nonce) is None:
        sys.stderr.write("main-check-failed: bad-slug-or-nonce\n")
        return 1
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    if SHA.fullmatch(head) is None or head != args.expect_sha:
        drop_receipt(receipt)
        sys.stderr.write("main-check-failed: head-is-not-the-landed-sha\n")
        return 1
    if _git(root, "merge-base", "--is-ancestor", head, "origin/main").returncode != 0:
        drop_receipt(receipt)
        sys.stderr.write("main-check-failed: head-not-on-origin-main\n")
        return 1
    if args.bind_existing:
        return bind_existing(receipt, slug, head, args.nonce)
    if args.pre_main is not None and SHA.fullmatch(args.pre_main) is None:
        drop_receipt(receipt)
        sys.stderr.write("main-check-failed: bad-pre-main\n")
        return 1
    tree = check_tree(root, head, args.pre_main, slug, exclude_editable=not args.print_tree)
    if tree is None:
        drop_receipt(receipt)
        sys.stderr.write("main-check-failed: check-tree-failed\n")
        return 1
    if args.print_tree:
        sys.stdout.write(tree + "\n")
        return 0
    prefix = args.export_prefix
    if prefix is not None and re.fullmatch(r"dolios-mc-[A-Za-z0-9._-]{1,120}", prefix) is None:
        prefix = None
    export = export_tree(root, tree, slug, prefix)
    if export is None:
        drop_receipt(receipt)
        sys.stderr.write("main-check-failed: export-failed\n")
        return 1
    try:
        spec = lookup(export, slug)
        if spec is None:
            drop_receipt(receipt)
            sys.stdout.write("needs-main-check\n")
            return 3
        started = _stamp()
        code, why = run_check(export, slug, spec)
    finally:
        shutil.rmtree(export, ignore_errors=True)
    if code != 0:
        drop_receipt(receipt)
        sys.stderr.write(f"main-check-failed: {why}\n")
        return 1
    finished = _stamp()
    write_receipt(receipt, {
        "slug": slug,
        "run_kind": "pipeline",
        "main_sha": head,
        "land_nonce": args.nonce,
        "run_id": f"{slug}-main-check-{head[:12]}-{args.nonce[:12]}",
        "started": started,
        "finished": finished,
        "outcome": "ok",
        "tool_version": "main-check-v2",
        "did": f"integrate_main_check.py ran the pinned sandboxed check for {slug} at main {head[:12]}; it passed.",
    })
    sys.stdout.write(f"main-check-pass {head}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
