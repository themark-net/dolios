#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 231 (auto-hillclimb). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_231.py

Runs the upstream offline replay of the recorded hermes climb 3 at the pinned commit:
`auto-hillclimb replay examples/hermes_preflight_1/run` recomputes every keep decision from
the recorded scores with no inference, no key and no spend. A live climb is never started.

Clone: $AUTO_HILLCLIMB_DIR (used as is, never modified; must already be at the pin), else
$DOLIOS_TMP/auto-hillclimb (cloned from GitHub and checked out at the pin when missing).
Tools: $UV_BIN / $DOLIOS_TMP/uv/uv / `uv` on PATH, $PYTHON312_BIN / `python3.12` on PATH
(uv's own Python downloads are turned off), $GIT_BIN / `git` on PATH.
Steps: `uv sync --frozen --no-dev` (network, temp HOME, cache under $DOLIOS_TMP/uv-cache), then
`uv run --frozen --no-sync --offline auto-hillclimb replay ...` under bwrap --unshare-net when
bubblewrap works. Every child gets a temp HOME and a fresh env (no API keys are passed).

Exit 0 = the replay exits 0 and prints "the recorded rule reproduces the record: yes".
Exit 1 = the replay ran and failed (non-zero, timeout, "no"), it changed tracked files in the
         clone, or the auto-hillclimb paths under the real HOME changed.
Exit 2 = uv, python3.12 or git missing, clone/sync failed (e.g. no network), clone has local
         changes, or the clone HEAD is not the pin.

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/auto-hillclimb/latest.json, else pipelines/smoke/auto-hillclimb/latest.json.
"""
from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import smoke
from smoke import TMP, find_bin, pinned, run_isolated, timeout_reason, write

PIN_COMMIT = "1da494de0621c10528195fbbfa1a4795b098dad3"
PIN_REPO = "interstellarninja/auto-hillclimb"
CLONE_URL = f"https://github.com/{PIN_REPO}"
RUN_DIR = "examples/hermes_preflight_1/run"
PASS_LINE = "the recorded rule reproduces the record: yes"
WATCHED = (".cache/auto-hillclimb", ".config/auto-hillclimb", ".auto-hillclimb")


def _limit() -> float:
    raw = os.environ.get("DOLIOS_XINTAKE_TIMEOUT", "").strip()
    if not raw:
        return 600.0
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("DOLIOS_XINTAKE_TIMEOUT is not a positive number") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError("DOLIOS_XINTAKE_TIMEOUT is not a positive number")
    return value


def _tree_sig(path: Path) -> str | None:
    """Content hash of a file or directory tree (None when absent). Big files hash size+mtime."""
    if not path.exists() and not path.is_symlink():
        return None
    h = hashlib.sha256()
    if path.is_file() or path.is_symlink():
        items = [path]
    else:
        items = sorted(p for p in path.rglob("*") if p.is_file() or p.is_symlink())
    for count, p in enumerate(items):
        if count >= 20000:
            h.update(b"truncated")
            break
        h.update(str(p.relative_to(path) if p != path else p.name).encode())
        try:
            st = p.lstat()
            if p.is_symlink():
                h.update(os.readlink(p).encode())
            elif st.st_size <= 1 << 20:
                h.update(p.read_bytes())
            else:
                h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
        except OSError as exc:
            h.update(f"err:{exc.errno}".encode())
    return h.hexdigest()


def _sig(home: Path) -> dict:
    return {rel: _tree_sig(home / rel) for rel in WATCHED}


def _tail(proc: subprocess.CompletedProcess) -> str:
    return ((proc.stdout or "") + (proc.stderr or ""))[-2000:]


class Stop(Exception):
    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _git(git: str, args: list[str], home: str, timeout: float) -> subprocess.CompletedProcess:
    try:
        return run_isolated([git, *args], home=home, timeout=timeout, bwrap_writable=None, kill_on_exit=True)
    except subprocess.TimeoutExpired:
        raise Stop(2, timeout_reason("git", timeout))


def _head(git: str, repo: Path, home: str, timeout: float) -> str:
    proc = _git(git, ["-C", str(repo), "rev-parse", "HEAD"], home, timeout)
    return (proc.stdout or "").strip().lower() if proc.returncode == 0 else ""


def _status(git: str, repo: Path, home: str, timeout: float) -> str:
    proc = _git(git, ["-C", str(repo), "status", "--porcelain", "--untracked-files=no"], home, timeout)
    if proc.returncode != 0:
        raise Stop(2, f"git status failed in {repo}: {_tail(proc)[-300:]}")
    return proc.stdout or ""


def _stage_clone(rec: dict, git: str, commit: str, home: str, timeout: float) -> Path:
    override = os.environ.get("AUTO_HILLCLIMB_DIR")
    if override:
        repo = Path(override)
        rec["clone"] = {"path": str(repo), "source": "env"}
        if not repo.is_dir():
            raise Stop(2, f"auto-hillclimb clone not found at {repo}")
    else:
        repo = TMP / "auto-hillclimb"
        rec["clone"] = {"path": str(repo), "source": "dolios_tmp"}
        fresh = not repo.exists()
        if fresh:
            repo.parent.mkdir(parents=True, exist_ok=True)
            proc = _git(git, ["clone", "--quiet", "--no-checkout", CLONE_URL, str(repo)], home, timeout)
            rec["checks"]["clone_rc"] = proc.returncode
            if proc.returncode != 0:
                shutil.rmtree(repo, ignore_errors=True)
                raise Stop(2, f"git clone of {PIN_REPO} failed (network?): {_tail(proc)[-300:]}")
        # A fresh --no-checkout clone has no work tree yet, so it is always checked out at the pin.
        if fresh or (_head(git, repo, home, timeout) != commit and not _status(git, repo, home, timeout)):
            proc = _git(git, ["-C", str(repo), "-c", "advice.detachedHead=false", "checkout", "--quiet", commit],
                        home, timeout)
            if proc.returncode != 0:
                _git(git, ["-C", str(repo), "fetch", "--quiet", "origin", commit], home, timeout)
                _git(git, ["-C", str(repo), "-c", "advice.detachedHead=false", "checkout", "--quiet", commit],
                     home, timeout)
    head = _head(git, repo, home, timeout)
    rec["checks"]["head"] = head
    if head != commit:
        raise Stop(2, f"auto-hillclimb clone HEAD {head or '?'} is not the pinned commit {commit}")
    return repo


def body(rec: dict, real_home: str) -> int:
    commit = pinned(rec, "AUTO_HILLCLIMB_COMMIT", PIN_COMMIT, lower=True)
    timeout = _limit()
    uv = find_bin("UV_BIN", "uv/uv", "uv")
    py = find_bin("PYTHON312_BIN", "python3.12/bin/python3.12", "python3.12")
    git = find_bin("GIT_BIN", "git/bin/git", "git")
    rec["checks"].update({"uv": uv, "python312": py, "git": git})
    if not uv:
        return _stop(rec, 2, "uv not found (set UV_BIN)")
    if not py:
        return _stop(rec, 2, "python3.12 not found (set PYTHON312_BIN); uv Python downloads are off")
    if not git:
        return _stop(rec, 2, "git not found (set GIT_BIN)")
    cache = TMP / "uv-cache"
    before = _sig(Path(real_home))
    try:
        with tempfile.TemporaryDirectory(prefix="dolios-xi-auto-hillclimb-") as child_home:
            tmpdir = Path(child_home) / "tmp"
            tmpdir.mkdir()
            try:
                repo = _stage_clone(rec, git, commit, child_home, timeout)
                dirty = _status(git, repo, child_home, timeout)
                if dirty:
                    raise Stop(2, f"auto-hillclimb clone has local changes to tracked files: {dirty[:300]}")
                cache.mkdir(parents=True, exist_ok=True)
                uv_env = {"UV_CACHE_DIR": str(cache), "UV_PYTHON_DOWNLOADS": "never", "UV_NO_CONFIG": "1",
                          "TMPDIR": str(tmpdir)}
                try:
                    sync = run_isolated([uv, "sync", "--frozen", "--no-dev", "--python", py], home=child_home,
                                        cwd=str(repo), timeout=timeout, extra=uv_env, bwrap_writable=None,
                                        kill_on_exit=True)
                except subprocess.TimeoutExpired:
                    raise Stop(2, timeout_reason("uv sync", timeout))
                rec["checks"]["sync_rc"] = sync.returncode
                if sync.returncode != 0:
                    rec["checks"]["sync_out"] = _tail(sync)
                    raise Stop(2, f"uv sync exited {sync.returncode} (network or python3.12?)")
                try:
                    replay = run_isolated(
                        [uv, "run", "--frozen", "--no-sync", "--offline", "auto-hillclimb", "replay", RUN_DIR],
                        home=child_home, cwd=str(repo), timeout=timeout, extra={**uv_env, "UV_OFFLINE": "1"},
                        bwrap_writable=[str(repo), str(cache), child_home], kill_on_exit=True,
                    )
                except subprocess.TimeoutExpired:
                    raise Stop(1, timeout_reason("auto-hillclimb replay", timeout))
                rec["checks"]["sandbox"] = "bwrap --unshare-net" if smoke._BWRAP_FLAGS else "none (bwrap unusable)"
                rec["checks"]["replay_rc"] = replay.returncode
                rec["checks"]["replay_out"] = _tail(replay)
                after_status = _status(git, repo, child_home, timeout)
                if after_status:
                    raise Stop(1, f"replay changed tracked files in the clone: {after_status[:300]}")
                if replay.returncode != 0:
                    raise Stop(1, f"auto-hillclimb replay exited {replay.returncode}")
                if PASS_LINE not in (replay.stdout or ""):
                    raise Stop(1, "replay did not print 'reproduces the record: yes'")
                rec["reason"] = "auto-hillclimb offline replay reproduces the recorded hermes climb 3"
                code = 0
            except Stop as stop:
                rec["reason"] = stop.reason
                code = stop.code
    finally:
        after = _sig(Path(real_home))
    if after != before:
        rec["reason"] = "auto-hillclimb smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    return code


def _stop(rec: dict, code: int, reason: str) -> int:
    rec["reason"] = reason
    return code


def main() -> int:
    rec = {"tool": "auto-hillclimb", "entry": 231, "checks": {}}
    home = os.environ.get("HOME") or str(Path.home())
    try:
        code = body(rec, home)
    except ValueError as exc:
        rec["reason"] = str(exc)
        code = 2
    except Exception as exc:
        rec["reason"] = f"unhandled: {type(exc).__name__}: {exc}"
        code = 1
    write("auto-hillclimb", rec, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
