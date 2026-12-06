#!/usr/bin/env python3
"""Run a slug's integration check at the landed main commit and write a receipt.

  integrate_main_check.py --root WT --slug SLUG --receipt PATH [--expect-sha SHA]

Runs after an integrate land, in the lane worktree whose HEAD is the commit
that was just pushed to origin/main. The check comes from a registry, never
from lane-written files:

  1. data/main-checks.json "checks"[slug] -> {"script", "timeout", "pass"}. The script
     runs with this python, a scrubbed env and a temp HOME (the I3 recheck
     probe rules). A path under eval/integrate/ is refused: lanes write there.
     It must exit 0 and print one JSON object whose "pass" fields all match
     exactly (default: "outcome" is pass or ok).
  2. scripts/i3_probes.py PROBES[slug] (the weekly I3 recheck probes).

eval/integrate/<slug>/run-on-main.sh is the lane's own, older path; the lane
runs that in the cage before calling this.

Exit 0: the check passed and PATH holds a pipeline receipt with main_sha =
HEAD. Exit 3: needs-main-check (no runnable check). Exit 1: the check failed
or HEAD is not on origin/main; no receipt is written and any receipt that is
not a passing pipeline receipt for this SHA is left as is (apply refuses it).
Never prints raw check output: one coded line on stdout or stderr.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,80}")
REGISTRY = "data/main-checks.json"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _cache() -> str:
    raw = os.environ.get("PFY_TOOL_CACHE", "").strip()
    return raw or str(Path.home() / ".cache" / "pfy")


def lookup(root: Path, slug: str):
    """(kind, spec) for slug, or None. kind is 'script' or 'i3'."""
    try:
        data = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        data = {}
    checks = data.get("checks") if isinstance(data, dict) else None
    entry = checks.get(slug) if isinstance(checks, dict) else None
    if isinstance(entry, dict) and isinstance(entry.get("script"), str):
        return "script", entry
    i3 = root / "scripts" / "i3_probes.py"
    if i3.is_file():
        try:
            text = i3.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if re.search(r'^\s*"' + re.escape(slug) + r'"\s*:', text, re.M):
            return "i3", {"probe": slug}
    return None


def _script_path(root: Path, rel: str) -> Path | None:
    rel = rel.strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None
    if rel.startswith("eval/integrate/"):
        return None
    path = root / rel
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    if path.is_symlink() or not resolved.is_file():
        return None
    return resolved


def run_check(root: Path, kind: str, spec: dict) -> tuple[int, str]:
    home = tempfile.mkdtemp(prefix="pfy-main-check-")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": home,
        "LANG": "C.UTF-8",
        "TMPDIR": home,
        "PFY_TOOL_CACHE": _cache(),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        if kind == "i3":
            argv = [sys.executable, str(root / "scripts" / "i3_probes.py"), spec["probe"]]
            timeout = 60
        else:
            script = _script_path(root, spec["script"])
            if script is None:
                return 2, "check-script-refused"
            argv = [sys.executable, str(script)]
            try:
                timeout = max(1, min(int(spec.get("timeout", 60)), 300))
            except (TypeError, ValueError):
                timeout = 60
        try:
            proc = subprocess.run(argv, cwd=str(root), env=env, capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL, check=False)
        except subprocess.TimeoutExpired:
            return 124, "check-timeout"
        except OSError:
            return 127, "check-not-runnable"
        if proc.returncode != 0:
            return proc.returncode, f"check-exit-{proc.returncode}"
        if kind == "script":
            # A probe script must also say it passed: one JSON object with
            # outcome pass/ok. Exit 0 alone is not enough.
            try:
                doc = json.loads(proc.stdout or "")
            except json.JSONDecodeError:
                return 1, "check-output-not-json"
            if not isinstance(doc, dict):
                return 1, "check-outcome-not-pass"
            want = spec.get("pass")
            if isinstance(want, dict) and want:
                # Registry-named fields must match exactly (bool/int types too).
                for key, value in want.items():
                    got = doc.get(key)
                    if type(got) is not type(value) or got != value:
                        return 1, "check-outcome-not-pass"
            else:
                outcome = doc.get("outcome")
                if not isinstance(outcome, str) or outcome.strip().lower() not in {"pass", "ok"}:
                    return 1, "check-outcome-not-pass"
        return 0, "check-pass"
    finally:
        shutil.rmtree(home, ignore_errors=True)


def write_receipt(dest: Path, doc: dict) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".receipt.{os.getpid()}.{int(time.time() * 1000)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, indent=2)
        handle.write("\n")
    os.replace(tmp, dest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--expect-sha", default="")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    slug = args.slug
    if SLUG.fullmatch(slug) is None:
        sys.stderr.write("main-check-failed: bad-slug\n")
        return 1
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    if SHA.fullmatch(head) is None:
        sys.stderr.write("main-check-failed: no-head\n")
        return 1
    if args.expect_sha and head != args.expect_sha:
        sys.stderr.write("main-check-failed: head-is-not-the-landed-sha\n")
        return 1
    if _git(root, "merge-base", "--is-ancestor", head, "origin/main").returncode != 0:
        sys.stderr.write("main-check-failed: head-not-on-origin-main\n")
        return 1
    found = lookup(root, slug)
    if found is None:
        sys.stdout.write("needs-main-check\n")
        return 3
    kind, spec = found
    started = _stamp()
    code, why = run_check(root, kind, spec)
    if code != 0:
        sys.stderr.write(f"main-check-failed: {why}\n")
        return 1
    finished = _stamp()
    write_receipt(Path(args.receipt), {
        "slug": slug,
        "run_kind": "pipeline",
        "main_sha": head,
        "run_id": f"{slug}-main-check-{head[:12]}-{finished}",
        "started": started,
        "finished": finished,
        "outcome": "ok",
        "tool_version": "main-check-v1",
        "did": f"integrate_main_check.py ran the {kind} check for {slug} at main {head[:12]}; it passed.",
    })
    sys.stdout.write(f"main-check-pass {head}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
