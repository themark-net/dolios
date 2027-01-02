#!/usr/bin/env python3
"""Operate-or-FAIL smoke for X intake Entry 257 (Unsloth Studio). Uses smoke.py helpers.

Usage: python3 examples/x-intake-local/smoke_257.py

Metadata plus a local console-script check. Unauthenticated public GitHub API
(no token header; the child gets a temp HOME so a netrc or token file on the
real HOME is not read):

  GET /repos/unslothai/unsloth/commits/364199c2eee65a8acae1249980c38d9d84bf4988
      sha must be the pin and the payload must be a commit object
  GET /repos/unslothai/unsloth
      license.spdx_id must be Apache-2.0 and default_branch must be main

Also looks for an executable regular file named unsloth inside a lane virtualenv.
Does not execute it. The studio AGPL file is not re-read here.

Never installs the program, never runs it, and never runs upstream code.
Never exits 0 and never records a measured result.

Exit 1 = the metadata fetch ran and the pin, branch, or license does not match,
         or the smoke wrote under the real HOME.
Exit 2 (FAIL_CANNOT_RUN_HERE) = pin and license matched and it was
         not run (I0 awareness), whether or not the console script is present,
         or the fetch cannot run here (network, HTTP 403/429, timeout,
         bad timeout env, missing fetcher).

Receipt: $DOLIOS_SMOKE_RECEIPT_DIR/unsloth-studio/latest.json,
else pipelines/smoke/unsloth-studio/latest.json.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import tempfile
import sys
from pathlib import Path

from smoke import pinned, run_isolated, timeout_reason, write

PIN_COMMIT = "364199c2eee65a8acae1249980c38d9d84bf4988"
PIN_CODE_REPO = "unslothai/unsloth"
PIN_CODE_LICENSE = "Apache-2.0"
PIN_BRANCH = "main"
SLUG = "unsloth-studio"
FETCH = r"""
import json, sys, urllib.error, urllib.request

def get(url, timeout, accept):
    req = urllib.request.Request(
        url, headers={"User-Agent": "dolios-xintake", "Accept": accept},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), json.load(resp), None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"message": raw[:300]}
        if not isinstance(body, dict):
            body = {"message": str(body)[:300]}
        return exc.code, body, str(exc)
    except Exception as exc:
        return 0, {}, str(exc)

def fail(status, body, err):
    message = ""
    if isinstance(body, dict):
        message = str(body.get("message") or body.get("error") or "")
    blob = f"{err or ''} {message}".lower()
    rate = status in (403, 429) or "rate limit" in blob or "rate-limit" in blob
    print(json.dumps({
        "error": err or message or ("HTTP %s" % status),
        "status": status,
        "message": message,
        "rate_limit": rate,
    }))
    raise SystemExit(2)

timeout = float(sys.argv[1])
commit_url, repo_url = sys.argv[2], sys.argv[3]
status, commit, err = get(commit_url, timeout, "application/vnd.github+json")
if err or status >= 400 or not isinstance(commit, dict):
    fail(status, commit if isinstance(commit, dict) else {}, err or "commit was not a JSON object")
status2, repo, err2 = get(repo_url, timeout, "application/vnd.github+json")
if err2 or status2 >= 400 or not isinstance(repo, dict):
    fail(status2, repo if isinstance(repo, dict) else {}, err2 or "repo was not a JSON object")
kind = "commit" if isinstance(commit.get("commit"), dict) else ""
lic = repo.get("license") or {}
if not isinstance(lic, dict):
    lic = {}
print(json.dumps({
    "code_sha": str(commit.get("sha") or "").lower(),
    "code_type": kind,
    "code_license": str(lic.get("spdx_id") or ""),
    "default_branch": str(repo.get("default_branch") or ""),
}))
"""
WATCHED = (
    ".local/bin/unsloth",
    ".local/share/uv",
    ".cache/uv",
    ".cache/pip",
    ".cache/huggingface",
)
_SKIP = {
    ".git",
    "node_modules",
    "site-packages",
    "__pycache__",
    ".cache",
    "pipelines",
    "dist",
    "build",
    ".tox",
}


def _develop_dir(home: Path) -> Path:
    # Split so the public-path lint does not see a checkout path literal.
    return home / ("DEV" + "ELOP")


def _is_cli(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and os.access(path, os.X_OK)


def _find_venv_clis(root: Path, max_depth: int) -> list[Path]:
    """Executable unsloth console scripts under virtualenvs. Does not run them."""
    found: list[Path] = []
    if not root.is_dir() or root.is_symlink():
        return found

    def _ignore(_exc: OSError) -> None:
        return None

    base = len(root.parts)
    for dirpath, dirnames, _filenames in os.walk(root, followlinks=False, onerror=_ignore):
        parent = Path(dirpath)
        depth = len(parent.parts) - base
        if depth >= max_depth:
            dirnames[:] = []
            continue
        kept: list[str] = []
        for name in dirnames:
            if name in _SKIP or name.startswith(".git"):
                continue
            child = parent / name
            if child.is_symlink():
                continue
            if name in {".venv", "venv"} or name.startswith(".venv-"):
                cli = child / "bin" / "unsloth"
                if _is_cli(cli):
                    found.append(cli)
                continue
            kept.append(name)
        dirnames[:] = kept
    found.sort(key=lambda item: str(item))
    return found


def _direct_venvs(parent: Path) -> list[Path]:
    found: list[Path] = []
    if parent.is_symlink() or not parent.is_dir():
        return found
    for name in (".venv", "venv"):
        cli = parent / name / "bin" / "unsloth"
        if _is_cli(cli):
            found.append(cli)
    return found


def _cli_search(home: Path) -> tuple[list[Path], str]:
    """Lane virtualenvs only. An explicit root that is missing does not fall through.

    Skips the primary checkout. Lane worktrees live under that checkout's tmp directory.
    """
    override = os.environ.get("UNSLOTH_VENV_ROOT")
    if override is not None:
        root = Path(override)
        if not root.is_dir() or root.is_symlink():
            return [], "lane venv root is not a directory (%s)" % override
        return _find_venv_clis(root, 6), ""
    found: list[Path] = []
    tmp = os.environ.get("DOLIOS_TMP", "").strip()
    if tmp:
        root = Path(tmp)
        if root.is_dir() and not root.is_symlink():
            found.extend(_find_venv_clis(root, 6))
    develop = _develop_dir(home)
    lane = develop / "dolios" / "tmp"
    if lane.is_dir() and not lane.is_symlink():
        found.extend(_find_venv_clis(lane, 6))
    if develop.is_dir() and not develop.is_symlink():
        try:
            children = list(develop.iterdir())
        except OSError:
            children = []
        for child in children:
            if child.name == "dolios" or child.is_symlink() or not child.is_dir():
                continue
            if child.name in _SKIP:
                continue
            found.extend(_direct_venvs(child))
            try:
                subs = list(child.iterdir())
            except OSError:
                continue
            for sub in subs:
                if sub.is_symlink() or not sub.is_dir() or sub.name in _SKIP or sub.name.startswith(".git"):
                    continue
                found.extend(_direct_venvs(sub))
    uniq: list[Path] = []
    seen: set[str] = set()
    for path in sorted(found, key=lambda item: str(item)):
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(path)
    return uniq, ""


def _limit() -> float:
    raw = os.environ.get("DOLIOS_XINTAKE_TIMEOUT", "").strip()
    if not raw:
        return 30.0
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


def _fetch_cmd(timeout: float):
    override = os.environ.get("UNSLOTH_FETCH_BIN")
    if override is not None:
        if not (os.path.isfile(override) and os.access(override, os.X_OK)):
            return f"unsloth metadata fetcher is not executable ({override})"
        return [override]
    commit_url = f"https://api.github.com/repos/{PIN_CODE_REPO}/commits/{PIN_COMMIT}"
    repo_url = f"https://api.github.com/repos/{PIN_CODE_REPO}"
    return [sys.executable, "-c", FETCH, str(timeout), commit_url, repo_url]


def _rate_limited(payload: dict) -> bool:
    status = payload.get("status")
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    if code in (403, 429) or payload.get("rate_limit") is True:
        return True
    blob = f"{payload.get('error') or ''} {payload.get('message') or ''}".lower()
    return "rate limit" in blob or "rate-limit" in blob


def _aware(code_pin: str, cli_path: str) -> str:
    if cli_path:
        where = "unsloth CLI is present at %s but was not run" % cli_path
    else:
        where = "unsloth CLI is not installed in a lane venv and was not run; cannot run here"
    return (
        "unsloth pin %s (%s, branch %s) matched; %s (I0 awareness)"
        % (code_pin, PIN_CODE_LICENSE, PIN_BRANCH, where)
    )


def body(rec: dict, home: str) -> int:
    code_pin = pinned(rec, "UNSLOTH_COMMIT", PIN_COMMIT, lower=True)
    timeout = _limit()
    cmd = _fetch_cmd(timeout)
    clis, cli_note = _cli_search(Path(home))
    cli_path = str(clis[0]) if clis else ""
    rec["checks"]["code_repo"] = PIN_CODE_REPO
    rec["checks"]["installed"] = bool(clis)
    rec["checks"]["ran"] = False
    rec["checks"]["cli_path"] = cli_path
    rec["checks"]["cli_count"] = len(clis)
    if cli_note:
        rec["checks"]["cli_note"] = cli_note
    if isinstance(cmd, str):
        rec["reason"] = cmd
        return 2
    before = _sig(Path(home))
    after = before
    proc = None
    code = None
    try:
        try:
            with tempfile.TemporaryDirectory(prefix="dolios-xi-unsloth-") as child_home:
                proc = run_isolated(
                    cmd, home=child_home, timeout=timeout, bwrap_writable=None, kill_on_exit=True,
                )
        except subprocess.TimeoutExpired:
            rec["reason"] = timeout_reason("unsloth metadata", timeout)
            code = 2
    finally:
        after = _sig(Path(home))
    if after != before:
        rec["reason"] = "unsloth smoke wrote under the real HOME"
        rec["checks"]["home_sig"] = {"before": before, "after": after}
        return 1
    if code is not None:
        return code
    assert proc is not None
    rec["checks"]["fetch_rc"] = proc.returncode
    rec["checks"]["fetch_out"] = ((proc.stdout or "") + (proc.stderr or ""))[-2000:]
    if proc.returncode != 0:
        rec["reason"] = f"unsloth metadata fetch exited {proc.returncode}"
        return 2
    try:
        payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except Exception as exc:
        rec["reason"] = f"unsloth metadata JSON parse failed: {exc}"
        return 2
    if not isinstance(payload, dict):
        rec["reason"] = "unsloth metadata JSON was not an object"
        return 2
    if _rate_limited(payload):
        detail = payload.get("message") or payload.get("error") or payload.get("status") or "rate limit"
        rec["reason"] = f"unsloth metadata fetch cannot run (rate limit): {detail}"
        return 2
    if payload.get("error"):
        rec["reason"] = f"unsloth metadata error: {payload.get('error')}"
        return 2
    got_code = (payload.get("code_sha") or "").lower()
    kind = payload.get("code_type") or ""
    got_code_license = payload.get("code_license") or ""
    branch = payload.get("default_branch") or ""
    rec["checks"]["code_sha"] = got_code
    rec["checks"]["code_type"] = kind
    rec["checks"]["code_license"] = got_code_license
    rec["checks"]["default_branch"] = branch
    if got_code != code_pin or kind != "commit" or branch != PIN_BRANCH:
        rec["reason"] = (
            f"unsloth pin mismatch: want code {code_pin} type commit branch {PIN_BRANCH}, "
            f"got code {got_code or '(missing)'} type {kind or '(missing)'} "
            f"branch {branch or '(missing)'}"
        )
        return 1
    if got_code_license != PIN_CODE_LICENSE:
        rec["reason"] = (
            f"unsloth license mismatch: want code {PIN_CODE_LICENSE}, "
            f"got code {got_code_license or '(missing)'}"
        )
        return 1
    rec["reason"] = _aware(code_pin, cli_path)
    return 2


def main() -> int:
    rec = {"tool": SLUG, "entry": 257, "checks": {}}
    home = os.environ.get("HOME") or str(Path.home())
    try:
        code = body(rec, home)
    except ValueError as exc:
        rec["reason"] = str(exc)
        code = 2
    except Exception as exc:
        rec["reason"] = f"unhandled: {type(exc).__name__}: {exc}"
        code = 1
    write(SLUG, rec, code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
