#!/usr/bin/env python3
"""Keyless offline trial of book-to-skill (Entry 192).

book-to-skill extracts text from books and documents (Markdown, text, HTML,
RTF, PDF, and others) into a work directory with per-source metadata
(chapters detected, word and token estimates, sha256). An agent then turns
that text into a skill. This probe runs the pinned checkout's extractor
(python3 -m book_to_skill) on probe-written fixtures:

  1. a Markdown book with three chapter headings and one right-to-left
     override character, which must be removed;
  2. a plain-text document with two "Chapter N." headings;
  3. an HTML document with two chapter headings and a script element, whose
     script text must not appear in the extracted text;
  4. an RTF document with one chapter heading;
  5. a one-page PDF with two chapter headings, extracted through pdftotext;
  6. a folder holding the text, HTML, and RTF fixtures together;
  7. the same Markdown book again, which must give byte-identical text;
  8. --check, a missing input, and an unsupported extension.

Inputs:
  --upstream  git checkout of https://github.com/virgiliojr94/book-to-skill at
              the card pin, containing book_to_skill/__main__.py. The Markdown,
              text, HTML, and RTF paths use only the Python standard library.

Run offline, for example:

  systemd-run --user --scope -p MemoryMax=4G -- \
    unshare -rn env TMPDIR=$DOLIOS_TMP/tmp PYTHONDONTWRITEBYTECODE=1 \
    python3 eval/evals/book-to-skill/probe.py --upstream $DOLIOS_TMP/src

Every subprocess runs in its own session with an explicit timeout; on
timeout, and after it exits, its whole process group is killed (never the
probe's own group). HOME, XDG_*, TMPDIR, and BOOK_SKILL_WORKDIR used by child
processes point inside the probe's temporary directory. The watched real HOME
and cwd are compared by a shallow, metadata-only snapshot of their top-level
entries, and the tool's default work directories under the caller's TMPDIR
and the per-user temp dir are watched separately without following symlinks.

Writes results.json beside this script unless --out is given. Exit 0 when the
pin matches and every check passed. Exit 1 when the pin matches but a check
failed (results are still written). Exit 2 when the upstream checkout is
missing, is not a git checkout, is not at the pin, lacks the extractor
package, or python3 is missing; nothing is written in that case.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "e7bb659d3261491c8b28793dcb9102fa64a46c22"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000
TIMEOUT_S = 120
TIMEOUT_MAX_S = 600
GIT_TIMEOUT_S = 60
BIDI_OVERRIDE = "\u202e"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int:
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_group(proc: subprocess.Popen) -> None:
    """Kill the whole process group, even when the leader has already exited."""
    pgid = proc.pid
    own_group = pgid == os.getpgrp()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if own_group:
                if proc.poll() is None:
                    proc.send_signal(sig)
            else:
                os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            continue
        if sig == signal.SIGTERM:
            if not own_group and not group_alive(pgid):
                break
            time.sleep(0.2)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def run(cmd: list[str], cwd: Path, env: dict, timeout: float = TIMEOUT_S) -> dict:
    t0 = time.perf_counter()
    timed_out = False
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(cwd),
                            env=env, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_group(proc)
            stdout, stderr = proc.communicate()
        code = proc.returncode
    finally:
        stop_group(proc)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"exit_code": code, "stdout": stdout or "", "stderr": stderr or "", "timed_out": timed_out,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "children_peak_rss_kb": usage.ru_maxrss}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run git in its own session; on timeout kill its whole process group."""
    cmd = ["git", "-C", str(repo), *args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=GIT_TIMEOUT_S)
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        stop_group(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        return subprocess.CompletedProcess(cmd, 124, out or "", (err or "") + "\ngit timed out after %ds" % GIT_TIMEOUT_S)


def extract_timeout_s() -> float:
    """Per-extraction timeout in seconds (default 120, bounded to 1..600).

    BOOK_TO_SKILL_PROBE_TIMEOUT_S overrides the default. Invalid, non-finite,
    or out-of-range values fall back to the default.
    """
    raw = os.environ.get("BOOK_TO_SKILL_PROBE_TIMEOUT_S", "")
    if not raw:
        return float(TIMEOUT_S)
    try:
        value = float(raw)
    except ValueError:
        return float(TIMEOUT_S)
    if not math.isfinite(value) or value < 1 or value > TIMEOUT_MAX_S:
        return float(TIMEOUT_S)
    return value


def snapshot(bases: list[Path], skip: list[Path]) -> dict[str, str]:
    """Shallow metadata snapshot of the top-level entries of each watched base.

    Only direct children are listed (os.scandir); type, size, and mtime are
    recorded, never file contents, and subdirectories are not recursed into.
    """
    out: dict[str, str] = {}
    skip_s = [str(p) for p in skip]
    for base in bases:
        if not base.is_dir():
            continue
        try:
            entries = list(os.scandir(base))
        except OSError:
            continue
        for e in entries:
            ps = e.path
            if any(ps == s or ps.startswith(s + "/") for s in skip_s):
                continue
            if e.name == "__pycache__":
                continue
            try:
                st = e.stat(follow_symlinks=False)
                if e.is_symlink():
                    kind = "link:" + os.readlink(ps)
                elif e.is_dir(follow_symlinks=False):
                    kind = "dir"
                else:
                    kind = "file"
                out[ps] = kind if e.is_dir(follow_symlinks=False) else "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
            except OSError:
                out[ps] = "unreadable"
    return out


def state_metadata(parent: Path) -> dict[str, str]:
    """Metadata-only listing of book_skill_work* entries directly under parent.

    The shallow snapshot compares top-level directories by kind only, so a
    default work directory written under the caller's TMPDIR would otherwise go
    unnoticed. Records type, size, and mtime, never reads contents, and never
    follows symlinks.
    """
    out: dict[str, str] = {}
    try:
        entries = sorted(os.scandir(parent), key=lambda e: e.name)
    except OSError:
        return out
    for e in entries:
        if not e.name.startswith("book_skill_work"):
            continue
        p = Path(e.path)
        try:
            st = p.lstat()
        except OSError:
            out[str(p)] = "unreadable"
            continue
        out[str(p)] = "%d:%d" % (st.st_size, st.st_mtime_ns)
        if p.is_symlink() or not p.is_dir():
            if p.is_symlink():
                out[str(p)] = "link:" + os.readlink(p)
            continue
        for dirpath, dirnames, filenames in os.walk(p, followlinks=False):
            dirnames[:] = sorted(dirnames)
            for name in dirnames + sorted(filenames):
                q = Path(dirpath) / name
                try:
                    st = q.lstat()
                    kind = "link:" + os.readlink(q) if q.is_symlink() else ("dir" if q.is_dir() else "file")
                    out[str(q)] = "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
                except OSError:
                    out[str(q)] = "unreadable"
    return out


def watched_label(path: str, home: Path, cwd: Path) -> str:
    for label, base in (("$HOME", home), ("$CWD", cwd)):
        b = str(base)
        if path == b:
            return label
        if path.startswith(b + "/"):
            return label + path[len(b):]
    return "$TMP"


def host_names() -> set[str]:
    names = set()
    for n in (socket.gethostname(), os.uname().nodename):
        if n:
            names.add(n)
            names.add(n.split(".")[0])
    return {n for n in names if len(n) >= 3}


def child_env(base_env, td: Path, workdir: Path) -> tuple[dict, Path]:
    """Environment for every child process, with HOME, caches, and work dir inside td."""
    env = dict(base_env)
    iso_home = td / "home"
    for d in (iso_home, td / "tmp", td / "xdg-config", td / "xdg-data", td / "xdg-cache", workdir):
        d.mkdir(parents=True, exist_ok=True)
    for key in list(env):
        if key.startswith("BOOK_SKILL_") or key.startswith("BOOK_TO_SKILL_"):
            env.pop(key)
    env.update({
        "HOME": str(iso_home),
        "TMPDIR": str(td / "tmp"),
        "XDG_CONFIG_HOME": str(td / "xdg-config"),
        "XDG_DATA_HOME": str(td / "xdg-data"),
        "XDG_CACHE_HOME": str(td / "xdg-cache"),
        "BOOK_SKILL_WORKDIR": str(workdir),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": "",
        "NO_COLOR": "1",
    })
    env.pop("PYTHONPATH")
    return env, iso_home


MD_BOOK = ("# Trial Book\n\nIntro paragraph for the trial.\n\n"
           "# Chapter 1: Alpha\n\nAlpha rule: keep gates small.\n\n"
           "# Chapter 2: Beta\n\nBeta rule: isolate homes." + BIDI_OVERRIDE + " hidden\n\n"
           "## Chapter 3: Gamma\n\nGamma text closes the book.\n")
TXT_DOC = "Doc\n\nChapter 1. Intro\n\ntext one\n\nChapter 2. Next\n\ntext two\n"
HTML_DOC = ("<html><head><title>T</title><script>evil_script_marker()</script></head><body>"
            "<h1>Chapter 1: One</h1><p>Hello <b>world</b></p><h1>Chapter 2: Two</h1><p>Bye</p></body></html>")
RTF_DOC = "{\\rtf1\\ansi Chapter 1: Rtf\\par Hello rtf world.\\par}"


def write_pdf(path: Path) -> None:
    lines = ["Chapter 1: PDF Intro", "PDF text alpha rule.", "Chapter 2: PDF Next", "PDF text beta rule."]
    content = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join("(%s) '" % l for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            "<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = "%PDF-1.4\n"
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += "%d 0 obj\n%s\nendobj\n" % (i, o)
    x = len(out)
    out += "xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += "".join("%010d 00000 n \n" % o for o in offs)
    out += "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
    path.write_text(out, encoding="ascii")


def read_outputs(workdir: Path) -> tuple[str, dict]:
    text = ""
    meta: dict = {}
    try:
        text = (workdir / "full_text.txt").read_text(encoding="utf-8")
    except OSError:
        pass
    try:
        meta = json.loads((workdir / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return text, meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    if not (up / "pyproject.toml").is_file() or not (up / "book_to_skill").is_dir():
        print("upstream checkout missing", file=sys.stderr)
        return 2
    if not (up / ".git").exists():
        print("upstream is not a git checkout", file=sys.stderr)
        return 2
    head_proc = git(up, "rev-parse", "HEAD")
    head = head_proc.stdout.strip()
    if head_proc.returncode != 0 or head != PIN:
        if "timed out" in (head_proc.stderr or ""):
            print("git rev-parse timed out after %ds" % GIT_TIMEOUT_S, file=sys.stderr)
            return 2
        print("upstream HEAD %s is not the pin %s" % (head or "(none)", PIN), file=sys.stderr)
        return 2
    if not (up / "book_to_skill" / "__main__.py").is_file() or not (up / "book_to_skill" / "cli.py").is_file():
        print("upstream extractor missing: book_to_skill/__main__.py or cli.py not found", file=sys.stderr)
        return 2
    python = sys.executable or shutil.which("python3")
    if not python:
        print("python3 missing", file=sys.stderr)
        return 2

    status = git(up, "status", "--porcelain", "--untracked-files=no")
    pyproject = (up / "pyproject.toml").read_text(encoding="utf-8", errors="replace")
    license_path = up / "LICENSE.md"
    license_text = license_path.read_text(encoding="utf-8", errors="replace") if license_path.is_file() else ""

    home = Path(os.environ.get("HOME", tempfile.gettempdir())).resolve()
    cwd = Path.cwd().resolve()
    caller_tmpdir = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    user_tmp = Path("/tmp")
    timeout = extract_timeout_s()
    hosts = host_names()

    checks: dict[str, bool] = {}
    checks["pin_matches"] = head == PIN
    checks["upstream_tracked_clean_before"] = status.returncode == 0 and not status.stdout.strip()
    checks["license_mit"] = license_text.startswith("MIT License") and 'license = { text = "MIT" }' in pyproject
    checks["version_1_4_0"] = 'version = "1.4.0"' in pyproject
    checks["no_required_dependencies"] = "\ndependencies" not in pyproject

    with tempfile.TemporaryDirectory(prefix="bts-", dir=str(caller_tmpdir) if caller_tmpdir.is_dir() else None) as td_s:
        td = Path(td_s).resolve()
        fixtures = td / "fixtures"
        folder = td / "folder"
        fixtures.mkdir()
        folder.mkdir()
        (fixtures / "book.md").write_text(MD_BOOK, encoding="utf-8")
        (fixtures / "a.txt").write_text(TXT_DOC, encoding="utf-8")
        (fixtures / "b.html").write_text(HTML_DOC, encoding="utf-8")
        (fixtures / "c.rtf").write_text(RTF_DOC, encoding="utf-8")
        (fixtures / "e.xyz").write_text("x", encoding="utf-8")
        write_pdf(fixtures / "p.pdf")
        for name in ("a.txt", "b.html", "c.rtf"):
            shutil.copyfile(fixtures / name, folder / name)

        before = snapshot([home, cwd], skip=[td])
        state_before = {str(p): state_metadata(p) for p in {caller_tmpdir, user_tmp}}

        runs: dict[str, dict] = {}
        peak_child_rss = 0

        def extract(label: str, target: Path, *extra: str) -> tuple[dict, str, dict]:
            nonlocal peak_child_rss
            workdir = td / ("work-" + label)
            env, _ = child_env(os.environ, td, workdir)
            res = run([python, "-m", "book_to_skill", str(target), "--install-missing", "no", *extra],
                      up, env, timeout=timeout)
            peak_child_rss = max(peak_child_rss, res["children_peak_rss_kb"])
            text, meta = read_outputs(workdir)
            runs[label] = {
                "exit_code": res["exit_code"],
                "timed_out": res["timed_out"],
                "elapsed_ms": res["elapsed_ms"],
                "text_written": bool(text),
                "chapters_detected": meta.get("chapters_detected"),
                "chapters_method": meta.get("chapters_method"),
                "words": meta.get("words"),
                "estimated_tokens": meta.get("estimated_tokens"),
                "sources": [{"filename": s.get("filename"), "format": s.get("format"),
                             "extraction_method": s.get("extraction_method"),
                             "chapters_detected": s.get("chapters_detected"),
                             "sha256_matches_fixture": s.get("sha256") == (
                                 sha256_file(target / s["filename"]) if target.is_dir() and s.get("filename")
                                 and (target / s["filename"]).is_file()
                                 else (sha256_file(target) if target.is_file() else None))}
                            for s in (meta.get("sources") or [])],
            }
            return res, text, meta

        res, md_text, md_meta = extract("markdown", fixtures / "book.md")
        checks["markdown_three_chapters_extracted"] = (
            res["exit_code"] == 0 and not res["timed_out"] and md_meta.get("chapters_detected") == 3
            and all(h in md_text for h in ("# Chapter 1: Alpha", "# Chapter 2: Beta", "## Chapter 3: Gamma"))
            and "Alpha rule: keep gates small." in md_text)
        checks["markdown_bidi_override_removed"] = bool(md_text) and BIDI_OVERRIDE not in md_text and "hidden" in md_text
        checks["markdown_source_sha256_recorded"] = (
            bool(runs["markdown"]["sources"]) and runs["markdown"]["sources"][0]["sha256_matches_fixture"] is True)

        res, txt_text, txt_meta = extract("text", fixtures / "a.txt")
        checks["text_two_chapters_extracted"] = (res["exit_code"] == 0 and txt_meta.get("chapters_detected") == 2
                                                 and "text two" in txt_text)

        res, html_text, html_meta = extract("html", fixtures / "b.html")
        checks["html_extracted_without_script_text"] = (
            res["exit_code"] == 0 and html_meta.get("chapters_detected") == 2 and "Hello" in html_text
            and "world" in html_text and "evil_script_marker" not in html_text and "<h1>" not in html_text)

        res, rtf_text, rtf_meta = extract("rtf", fixtures / "c.rtf")
        checks["rtf_extracted"] = (res["exit_code"] == 0 and "Hello rtf world." in rtf_text
                                   and "\\rtf1" not in rtf_text)

        res, pdf_text, pdf_meta = extract("pdf", fixtures / "p.pdf")
        runs["pdf"]["pdftotext_on_path"] = shutil.which("pdftotext") is not None
        checks["pdf_extracted_with_two_chapters"] = (
            res["exit_code"] == 0 and pdf_meta.get("chapters_detected") == 2
            and "PDF text alpha rule." in pdf_text and "PDF text beta rule." in pdf_text)

        res, folder_text, folder_meta = extract("folder", folder)
        names = sorted(s.get("filename") for s in (folder_meta.get("sources") or []))
        checks["folder_combines_three_sources"] = (
            res["exit_code"] == 0 and names == ["a.txt", "b.html", "c.rtf"]
            and all(t in folder_text for t in ("text two", "Hello", "Hello rtf world.")))
        checks["folder_source_sha256_recorded"] = (
            len(runs["folder"]["sources"]) == 3
            and all(s["sha256_matches_fixture"] is True for s in runs["folder"]["sources"]))

        res, md2_text, _ = extract("markdown-repeat", fixtures / "book.md")
        checks["repeat_extraction_identical"] = bool(md_text) and md2_text == md_text

        workdir = td / "work-check"
        env, iso_home = child_env(os.environ, td, workdir)
        chk = run([python, "-m", "book_to_skill", "--check"], up, env, timeout=timeout)
        checks["dependency_check_runs"] = chk["exit_code"] == 0 and "dependency check" in (chk["stdout"] + chk["stderr"])

        workdir = td / "work-missing"
        env, _ = child_env(os.environ, td, workdir)
        miss = run([python, "-m", "book_to_skill", str(fixtures / "missing.md"), "--install-missing", "no"],
                   up, env, timeout=timeout)
        checks["missing_input_rejected"] = (miss["exit_code"] != 0 and not miss["timed_out"]
                                            and "File not found" in (miss["stdout"] + miss["stderr"])
                                            and not (workdir / "full_text.txt").exists())

        workdir = td / "work-unsupported"
        env, _ = child_env(os.environ, td, workdir)
        unsup = run([python, "-m", "book_to_skill", str(fixtures / "e.xyz"), "--install-missing", "no"],
                    up, env, timeout=timeout)
        checks["unsupported_format_rejected"] = (unsup["exit_code"] != 0 and not unsup["timed_out"]
                                                 and "Unsupported format" in (unsup["stdout"] + unsup["stderr"]))

        errors = {"missing_input_exit": miss["exit_code"], "unsupported_format_exit": unsup["exit_code"],
                  "dependency_check_exit": chk["exit_code"]}

        after = snapshot([home, cwd], skip=[td])
        changed = sorted(set(before) ^ set(after) | {k for k in set(before) & set(after) if before[k] != after[k]})
        state_after = {str(p): state_metadata(p) for p in {caller_tmpdir, user_tmp}}
        state_changed = sorted(k for k in state_before if state_before[k] != state_after.get(k))
        checks["watched_paths_unchanged"] = not changed and not state_changed
        status_after = git(up, "status", "--porcelain", "--untracked-files=no")
        checks["upstream_tracked_clean_after"] = status_after.returncode == 0 and not status_after.stdout.strip()
        iso_writes = sorted(str(p.relative_to(iso_home)) for p in iso_home.rglob("*") if p.is_file())[:40]

        pkg_bytes = du_bytes(up / "book_to_skill")
        tree_bytes = du_bytes(up)
        footprint = {
            "extractor_package_bytes": pkg_bytes,
            "checkout_without_git_bytes": tree_bytes,
            "runtime_dependencies_bytes": 0,
            "runtime_over_50mb_bar": pkg_bytes > I2_COPY_BAR_BYTES,
            "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
        }
        self_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        child_rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        memory = {"probe_peak_rss_kb": self_rss, "children_peak_rss_kb": max(child_rss, peak_child_rss),
                  "peak_rss_kb": max(self_rss, child_rss, peak_child_rss),
                  "method": "resource.getrusage ru_maxrss for the probe and its children"}

        results = {
            "tool": "book-to-skill",
            "entry": "sources/entries/192-book-to-skill.md",
            "source_url": "https://github.com/virgiliojr94/book-to-skill",
            "pin": PIN,
            "upstream_head": head,
            "package": "book-to-skill",
            "package_version": "1.4.0" if checks["version_1_4_0"] else None,
            "license": "MIT",
            "license_sha256": sha256_file(license_path) if license_path.is_file() else None,
            "pyproject_sha256": sha256_file(up / "pyproject.toml"),
            "required_dependencies": [],
            "required_dependency_count": 0,
            "python_version": sys.version.split()[0],
            "pdftotext_version": None,
            "extract_timeout_s": timeout,
            "environment": {
                "network": "unshare -rn (no network namespace routes) when run as documented",
                "api_keys": "none",
                "home_isolated": True,
                "child_caches_in_probe_temp": ["HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                               "XDG_CACHE_HOME", "BOOK_SKILL_WORKDIR"],
                "isolated_home_files_written": iso_writes,
            },
            "runs": runs,
            "errors": errors,
            "filesystem": {"watched": ["$HOME", "$CWD", "$TMPDIR/book_skill_work*", "/tmp/book_skill_work*"],
                           "changed": [watched_label(c, home, cwd) for c in changed],
                           "state_dirs_changed": len(state_changed)},
            "install_footprint": footprint,
            "memory": memory,
            "checks": checks,
            "checks_passed": sum(1 for v in checks.values() if v),
            "checks_total": len(checks),
        }
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            v = run([pdftotext, "-v"], td, dict(os.environ, HOME=str(iso_home)), timeout=GIT_TIMEOUT_S)
            line = (v["stderr"] or v["stdout"]).strip().splitlines()
            results["pdftotext_version"] = line[0] if line else None
        text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
        low = text.lower()
        if "/" + "home/" in text or td_s in text or str(up) in text or any(h.lower() in low for h in hosts):
            print("refusing to write results containing a private path or hostname", file=sys.stderr)
            return 1
    Path(args.out).write_text(text, encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

