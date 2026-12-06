#!/usr/bin/env python3
"""Run a slug's trusted check at the landed main commit and write a bound receipt.

  integrate_main_check.py --root WT --slug SLUG --receipt PATH --expect-sha SHA --nonce N
  integrate_main_check.py --bind-existing ...   (bind an unchanged run-on-main.sh receipt)

Runs after an integrate land, in the lane worktree whose HEAD is the commit
that was just pushed to origin/main. Only trusted code runs:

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
    Any other "net" value is refused; no pasta = fail closed.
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
SAFE_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _cache() -> str:
    raw = os.environ.get("PFY_TOOL_CACHE", "").strip()
    return raw or str(Path.home() / ".cache" / "pfy")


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


def bwrap_path() -> str | None:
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


def venv_homes(cache_real: str) -> list[str]:
    """Interpreter dirs the tool venvs link to (uv puts them under ~/.local), read-only."""
    out: list[str] = []
    tools = Path(cache_real) / "tools"
    for cfg in sorted(tools.glob("*/venv/pyvenv.cfg")) if tools.is_dir() else []:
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


def sandbox_argv(bwrap: str, root: Path, cache: str, net: str) -> list[str]:
    argv = [bwrap, "--unshare-all"]
    if net == "loopback":
        # The netns is pasta's (see net_wrap); bwrap must not replace it.
        argv.append("--share-net")
    argv += ["--die-with-parent", "--new-session", "--clearenv",
             "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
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
        # Read-only at its own path (under the masked /home it gets a fresh
        # mount point), so the venv's absolute links still resolve.
        argv += ["--ro-bind", cache_real, cache_real]
        for base in venv_homes(cache_real):
            argv += ["--ro-bind", base, base]
    argv += ["--dir", "/tmp/home", "--chdir", "/tmp"]
    env = dict(SAFE_ENV, HOME="/tmp/home", TMPDIR="/tmp", PFY_TOOL_CACHE=cache_real)
    for key, value in env.items():
        argv += ["--setenv", key, value]
    return argv


def sandbox_ok(bwrap: str | None = None) -> bool:
    bwrap = bwrap or bwrap_path()
    if bwrap is None:
        return False
    try:
        proc = subprocess.run([bwrap, "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
                               "--tmpfs", "/tmp", "/bin/sh", "-c", "touch /tmp/ok && ! touch /etc/.pfy-rw 2>/dev/null"],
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
        prefix, net = net_wrap(pasta, ports), "loopback"
    bwrap = bwrap or bwrap_path()
    if bwrap is None or not sandbox_ok(bwrap):
        return 2, "sandbox-unavailable"
    try:
        timeout = max(1, min(int(spec.get("timeout", 60)), 300))
    except (TypeError, ValueError):
        timeout = 60
    argv = prefix + sandbox_argv(bwrap, Path(os.path.realpath(root)), _cache(), net) + ["/usr/bin/python3", "-c", STDIN_RUNNER, str(script)]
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
    spec = lookup(root, slug)
    if spec is None:
        drop_receipt(receipt)
        sys.stdout.write("needs-main-check\n")
        return 3
    started = _stamp()
    code, why = run_check(root, slug, spec)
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
