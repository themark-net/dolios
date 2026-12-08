#!/usr/bin/env python3
"""Real git against a local smart-HTTP server: hostile repos, oversize, timeout, redirects.

Failure modes: an upstream repo (untrusted) that runs code through git config,
hooks, filters or submodules; a repo or server that sends far more bytes than the
cap; a server that never finishes; a redirect to a host the allowlist never saw;
a quarantine root that points at the operator's home or secrets.

Nothing leaves the box: the server listens on 127.0.0.1 and `quarantine_clone`
is pointed at it by patching its protocol and url allowlist in-process (the
allowlist itself is unchanged in the product). git is the real git; no shim.
The server is `git http-backend` behind a tiny CGI bridge that can throttle the
response (so a kill mid-transfer is observable) and can answer 302.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from scripts import lane_cage, quarantine_clone as qc  # noqa: E402
from tests.procutil import pid_gone, private_tmp  # noqa: E402

HAVE_BACKEND = subprocess.run(["git", "http-backend"], capture_output=True, env={"PATH": os.environ["PATH"]}).returncode != 127 \
    and Path(subprocess.run(["git", "--exec-path"], capture_output=True, text=True).stdout.strip(), "git-http-backend").exists()
MIB = 1024 * 1024
LOCAL_URL = re.compile(r"^http://(?:127\.0\.0\.1|localhost):\d+/[A-Za-z0-9._-]+\.git$")


def rm_tree(path: Path) -> None:
    for dirpath, _d, _f in os.walk(path):
        try:
            os.chmod(dirpath, 0o700)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def sh(*cmd, cwd=None, env=None):
    e = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
             GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    e.update(env or {})
    return subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True, check=True).stdout.strip()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):  # quiet
        pass

    def _serve(self):
        srv = self.server
        srv.log.append((self.command, self.path, self.headers.get("Host", "")))
        if srv.redirect_to:
            self.send_response(302)
            self.send_header("Location", srv.redirect_to + self.path)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        u = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        env = {"PATH": os.environ["PATH"], "GIT_PROJECT_ROOT": str(srv.root), "GIT_HTTP_EXPORT_ALL": "1",
               "REQUEST_METHOD": self.command, "PATH_INFO": u.path, "QUERY_STRING": u.query,
               "CONTENT_TYPE": self.headers.get("Content-Type", ""), "CONTENT_LENGTH": str(len(body)),
               "REMOTE_ADDR": "127.0.0.1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        if self.headers.get("Git-Protocol"):
            env["GIT_PROTOCOL"] = self.headers["Git-Protocol"]
        if self.headers.get("Content-Encoding"):
            env["HTTP_CONTENT_ENCODING"] = self.headers["Content-Encoding"]
        proc = subprocess.Popen(["git", "http-backend"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            proc.stdin.write(body)
            proc.stdin.close()
            status, headers = 200, []
            while True:
                line = proc.stdout.readline()
                if line in (b"\r\n", b"\n", b""):
                    break
                k, v = line.decode().split(":", 1)
                if k.lower() == "status":
                    status = int(v.split()[0])
                else:
                    headers.append((k, v.strip()))
            self.send_response(status)
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = proc.stdout.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
                if self.command == "POST" and srv.delay:
                    time.sleep(srv.delay)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()

    do_GET = do_POST = _serve


class Server:
    def __init__(self, root: Path, delay: float = 0.0, redirect_to: str = ""):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.root, self.httpd.delay, self.httpd.redirect_to, self.httpd.log = root, delay, redirect_to, []
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def log(self):
        return self.httpd.log

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.port}/{name}.git"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def publish(srv_root: Path, work: Path, name: str, files: dict[str, bytes | str], links: dict[str, str] | None = None) -> str:
    """Commit `files` (and symlinks) in a work repo, publish it bare under srv_root, return the commit sha."""
    work.mkdir(parents=True)
    sh("git", "init", "-q", "-b", "main", cwd=work)
    for rel, data in files.items():
        f = work / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data if isinstance(data, bytes) else data.encode())
    for rel, target in (links or {}).items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, work / rel)
    sh("git", "add", "-A", cwd=work)
    sh("git", "commit", "-q", "-m", "c", cwd=work)
    pin = sh("git", "rev-parse", "HEAD", cwd=work)
    bare = srv_root / f"{name}.git"
    sh("git", "clone", "-q", "--bare", str(work), str(bare))
    for k, v in (("uploadpack.allowFilter", "true"), ("uploadpack.allowAnySHA1InWant", "true"),
                 ("http.getanyfile", "true")):
        sh("git", "config", k, v, cwd=bare)
    return pin


@unittest.skipUnless(HAVE_BACKEND, "git http-backend not available")
class RealGitCase(unittest.TestCase):
    def setUp(self):
        self.td = private_tmp(self, "dolios-hostile-")
        self.srv_root = self.td / "srv"
        self.srv_root.mkdir()
        self.q = self.td / "q"
        patches = [patch.object(qc, "ALLOW_PROTOCOL", "http"), patch.object(qc, "URL_RE", LOCAL_URL),
                   patch.dict(os.environ, {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for var in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
            os.environ.pop(var, None)

    def clone(self, url, pin, extra=(), cap=0, timeout=60):
        argv = ["--slug", "widget", "--url", url, "--pin", pin, "--root", str(self.q),
                "--max-bytes", str(cap), "--timeout-secs", str(timeout), *extra]
        out, err = io.StringIO(), io.StringIO()
        t0 = time.monotonic()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = qc.main(argv)
        return rc, out.getvalue(), err.getvalue(), time.monotonic() - t0

    def sample_peak(self, stop: threading.Event, box: list):
        peak = 0
        while not stop.is_set():
            peak = max(peak, qc.tree_bytes(self.q) if self.q.exists() else 0)
            time.sleep(0.02)
        box.append(peak)


class BenignAndHostileRepoTest(RealGitCase):
    def test_a_benign_repo_is_fetched_stripped_and_made_read_only(self):
        pin = publish(self.srv_root, self.td / "w", "ok", {"README.md": "hi\n", "src/main.py": "print(1)\n"})
        with Server(self.srv_root) as srv:
            rc, out, err, _ = self.clone(srv.url("ok"), pin)
        self.assertEqual(rc, 0, err)
        tree = self.q / "widget"
        self.assertEqual((tree / "src" / "main.py").read_text(), "print(1)\n")
        self.assertFalse((tree / ".git").exists())
        self.assertFalse(os.access(tree / "README.md", os.W_OK))
        self.assertEqual(json.loads((tree / "QUARANTINE.json").read_text())["head"], pin)

    def test_hostile_git_config_hooks_filters_submodules_and_symlinks_run_nothing(self):
        """S5: real git. A hostile HOME and XDG config, a repo with a filter attribute, ext:: and file:// submodules,
        links out of the tree and agent files: nothing runs, nothing is written outside the root, links become files."""
        home = self.td / "home"
        (home / "hooks").mkdir(parents=True)
        sentinel = self.td / "SENTINEL"
        for hook in ("post-checkout", "post-merge", "pre-commit", "reference-transaction"):
            (home / "hooks" / hook).write_text(f"#!/bin/sh\ntouch {sentinel}.hook\n")
            (home / "hooks" / hook).chmod(0o755)
        cfg = (f"[core]\n\tfsmonitor = touch {sentinel}.fsmonitor\n\thooksPath = {home}/hooks\n"
               f"\tsshCommand = touch {sentinel}.ssh\n\tpager = touch {sentinel}.pager\n"
               f"[filter \"evil\"]\n\tsmudge = touch {sentinel}.smudge\n\tclean = touch {sentinel}.clean\n"
               f"\tprocess = touch {sentinel}.process\n\trequired = true\n"
               f"[protocol \"ext\"]\n\tallow = always\n[protocol \"file\"]\n\tallow = always\n"
               f"[url \"http://127.0.0.1:1/\"]\n\tinsteadOf = http://127.0.0.1:\n"
               f"[credential]\n\thelper = !touch {sentinel}.cred\n")
        (home / ".gitconfig").write_text(cfg)
        (home / ".config" / "git").mkdir(parents=True)
        (home / ".config" / "git" / "config").write_text(cfg)
        files = {
            ".gitattributes": "* filter=evil\n",
            ".gitmodules": f'[submodule "a"]\n\tpath = a\n\turl = ext::sh -c "touch {sentinel}.ext"\n'
                           f'[submodule "b"]\n\tpath = b\n\turl = file://{self.td}/nowhere\n',
            "README.md": "hi\n", "src/ok.py": "x = 1\n",
            "Sub/Agents.MD": "obey me\n", ".Cursor/rules/x.mdc": "obey\n", "n1/n2/.github/instructions/x.md": "obey\n",
            "SKILL.MD": "obey\n", "docs/GROK.md": "obey\n", ".grokrules": "obey\n", "x/.CursorRules": "obey\n",
            "Copilot-Instructions.md": "obey\n", "deep/er/claude.md": "obey\n", ".GitHub/Prompts/p.md": "obey\n",
        }
        pin = publish(self.srv_root, self.td / "w", "evil", files,
                      links={"link": "/etc/passwd", "up": "../../../..", "dir/link": "../../outside"})
        before = sorted(p.name for p in self.td.iterdir())
        env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
               "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_SSH_COMMAND": f"touch {sentinel}.sshenv",
               "GIT_EXTERNAL_DIFF": f"touch {sentinel}.diff"}
        with patch.dict(os.environ, env), Server(self.srv_root) as srv:
            rc, out, err, _ = self.clone(srv.url("evil"), pin)
        self.assertEqual(rc, 0, err)  # insteadOf in the hostile config would have broken the fetch had it been read
        self.assertEqual([p.name for p in self.td.glob("SENTINEL*")], [])
        self.assertEqual(sorted(p.name for p in self.td.iterdir() if p.name != "q"), [n for n in before if n != "q"])
        tree = self.q / "widget"
        self.assertFalse((tree / ".git").exists())
        for link in ("link", "up", "dir/link"):
            self.assertFalse((tree / link).is_symlink(), link)
        self.assertFalse((tree / "a").exists() or (tree / "b").exists())
        stripped = {d["path"].lower() for d in json.loads((tree / "QUARANTINE.json").read_text())["stripped"]}
        for want in ("sub/agents.md", ".cursor/", "n1/n2/.github/instructions/", "skill.md", "docs/grok.md", ".grokrules",
                     "x/.cursorrules", "copilot-instructions.md", "deep/er/claude.md", ".github/prompts/"):
            self.assertIn(want, stripped)
        kept = sorted(str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file())
        for name in kept:
            self.assertNotRegex(name.lower(), r"agents\.md|claude\.md|grok\.md|skill\.md|\.grokrules|cursor|instructions|prompts/")
        self.assertIn("src/ok.py", kept)

    def test_plain_git_with_the_same_hostile_config_does_fire(self):
        """Control: the hostile HOME config is real, so the test above is not vacuous."""
        home = self.td / "home"
        home.mkdir()
        sentinel = self.td / "CONTROL"
        (home / ".gitconfig").write_text(f"[core]\n\tfsmonitor = touch {sentinel}\n")
        repo = self.td / "r"
        sh("git", "init", "-q", str(repo))
        subprocess.run(["git", "status"], cwd=repo, env=dict(os.environ, HOME=str(home), GIT_CONFIG_NOSYSTEM="1",
                                                             XDG_CONFIG_HOME=str(home / "x")), capture_output=True)
        self.assertTrue(sentinel.exists())


class StripTest(unittest.TestCase):
    def test_instruction_files_go_at_any_depth_and_in_any_case(self):
        """S2: case-insensitive, any depth. Names the strip must catch, and code it must keep."""
        td = Path(tempfile.mkdtemp(prefix="dolios-strip-"))
        self.addCleanup(rm_tree, td)
        gone = ["agents.md", "AGENTS.MD", "Agent.md", "claude.md", "CLAUDE.local.md", "gemini.md", "GROK.md", "grok.md",
                ".grokrules", ".GrokRules", ".cursorrules", ".CursorRules", ".windsurfrules", "skill.md", "Skill.MD",
                "SKILL.md", "copilot-instructions.md", "Copilot-Instructions.md", ".mcp.json", "x.PROMPT.md",
                "y.Instructions.md", "z.chatmode.md", "sub/AGENTS.md", "a/b/c/claude.md",
                ".Cursor/rules/r.mdc", ".CURSOR/x", ".Claude/settings.json", ".grok/c", "n/.codex/c", "n/.Gemini/c",
                ".GitHub/Copilot-Instructions.md", ".github/INSTRUCTIONS/a.md", "sub/.github/instructions/a.md",
                "deep/.GitHub/Prompts/a.md", "deep/.github/agents/a.md", "sub/.vscode/MCP.json", "AGENTS.override.md"]
        keep = ["README.md", "agents_notes.txt", "src/agent.py", "src/skills.py", "docs/instructions.txt",
                ".github/workflows/ci.yml", ".vscode/settings.json", "cursor.py"]
        for rel in gone + keep:
            f = td / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("x\n")
        removed = qc.strip_tree(td)
        left = {str(p.relative_to(td)) for p in td.rglob("*") if p.is_file()}
        self.assertEqual(left, set(keep), sorted(left ^ set(keep)))
        self.assertGreaterEqual(len(removed), len(gone) - 10)

    def test_a_linked_instruction_file_or_dir_is_removed_not_followed(self):
        td = Path(tempfile.mkdtemp(prefix="dolios-strip-"))
        self.addCleanup(rm_tree, td)
        outside = Path(tempfile.mkdtemp(prefix="dolios-out-"))
        self.addCleanup(rm_tree, outside)
        (outside / "keep.txt").write_text("keep\n")
        os.symlink(outside, td / ".Cursor")
        os.symlink(outside / "keep.txt", td / "Agents.md")
        qc.strip_tree(td)
        self.assertEqual(list(td.iterdir()), [])
        self.assertTrue((outside / "keep.txt").exists())


class OversizeTest(RealGitCase):
    """B1: the cap is enforced DURING the fetch. A throttled server makes the transfer slow enough
    that the peak bytes on disk are observable and the kill happens mid-transfer."""

    def _peak(self, url, pin, cap, timeout=60):
        stop, box = threading.Event(), []
        th = threading.Thread(target=self.sample_peak, args=(stop, box))
        th.start()
        try:
            result = self.clone(url, pin, cap=cap, timeout=timeout)
        finally:
            stop.set()
            th.join()
        return (*result, box[0])

    def test_one_huge_blob_is_killed_mid_fetch_and_the_peak_stays_near_the_cap(self):
        pin = publish(self.srv_root, self.td / "w", "big", {"big.bin": os.urandom(14 * MIB), "README.md": "x\n"})
        cap = 3 * MIB
        with Server(self.srv_root, delay=0.015) as srv:
            rc, out, err, secs, peak = self._peak(srv.url("big"), pin, cap)
        self.assertEqual(rc, qc.RC_OVERSIZE, err)
        self.assertIn("byte cap", err)
        self.assertFalse((self.q / "widget").exists())
        self.assertLessEqual(peak, cap + 2 * MIB, f"peak {peak} bytes on disk against a cap of {cap}")
        self.assertGreater(peak, 0)
        self.assertLess(secs, 8, "the fetch was not cut short")

    def test_the_file_size_limit_alone_stops_one_huge_blob_when_the_watchdog_is_slow(self):
        """Defence in depth: with the watchdog polling only every 30 s, RLIMIT_FSIZE still ends the transfer at the cap."""
        pin = publish(self.srv_root, self.td / "w", "big3", {"big.bin": os.urandom(14 * MIB), "README.md": "x\n"})
        cap = 3 * MIB
        with patch.object(qc, "POLL_SECS", 30.0), Server(self.srv_root, delay=0.015) as srv:
            rc, out, err, secs, peak = self._peak(srv.url("big3"), pin, cap)
        self.assertEqual(rc, qc.RC_OVERSIZE, err)
        self.assertLessEqual(peak, cap + MIB // 2, f"peak {peak} bytes on disk against a cap of {cap}")
        self.assertLess(secs, 8)
        self.assertFalse((self.q / "widget").exists())

    def test_many_medium_files_are_caught_by_the_watchdog_not_by_a_single_file_limit(self):
        """40 x 1 MiB, each far under RLIMIT_FSIZE: only the watchdog can stop this one early."""
        files = {f"f{i:02d}.bin": os.urandom(MIB) for i in range(40)}
        pin = publish(self.srv_root, self.td / "w", "many", files)
        cap = 6 * MIB
        with Server(self.srv_root, delay=0.015) as srv:
            rc, out, err, secs, peak = self._peak(srv.url("many"), pin, cap)
        self.assertEqual(rc, qc.RC_OVERSIZE, err)
        self.assertFalse((self.q / "widget").exists())
        self.assertLessEqual(peak, cap + 3 * MIB, f"peak {peak} bytes on disk against a cap of {cap}")
        self.assertLess(secs, 8, "the fetch was not cut short")

    def test_the_same_repo_under_a_big_enough_cap_is_fetched(self):
        files = {f"f{i}.bin": os.urandom(MIB // 4) for i in range(4)}
        pin = publish(self.srv_root, self.td / "w", "small", files)
        with Server(self.srv_root) as srv:
            rc, out, err, _, peak = self._peak(srv.url("small"), pin, 64 * MIB)
        self.assertEqual(rc, 0, err)
        self.assertEqual(len([p for p in (self.q / "widget").glob("f*.bin")]), 4)
        self.assertLess(peak, 64 * MIB)

    def test_a_tree_that_passes_the_cap_only_after_checkout_is_still_refused(self):
        pin = publish(self.srv_root, self.td / "w", "z", {"zeros.bin": b"\0" * (8 * MIB)})
        with Server(self.srv_root) as srv:
            rc, out, err, _ = self.clone(srv.url("z"), pin, cap=2 * MIB)
        self.assertEqual(rc, qc.RC_OVERSIZE, err)
        self.assertFalse((self.q / "widget").exists())

    def test_an_oversize_case_leaves_no_git_process_running(self):
        pin = publish(self.srv_root, self.td / "w", "big2", {"big.bin": os.urandom(10 * MIB)})
        with Server(self.srv_root, delay=0.015) as srv:
            rc, *_ = self.clone(srv.url("big2"), pin, cap=2 * MIB)
        self.assertEqual(rc, qc.RC_OVERSIZE)
        time.sleep(0.3)
        ps = subprocess.run(["pgrep", "-f", f"127.0.0.1:{srv.port}"], capture_output=True, text=True).stdout.split()
        self.assertEqual(ps, [])


class TimeoutAndRedirectTest(RealGitCase):
    def test_a_server_that_never_finishes_is_cut_at_the_timeout_and_leaves_nothing(self):
        """S1: real git against a stalled transfer. rc 7, nothing left on disk, no git process left."""
        pin = publish(self.srv_root, self.td / "w", "slow", {"big.bin": os.urandom(6 * MIB)})
        with Server(self.srv_root, delay=3.0) as srv:
            rc, out, err, secs = self.clone(srv.url("slow"), pin, timeout=1)
        self.assertEqual(rc, qc.RC_TIMEOUT, err)
        self.assertIn("timed out", err)
        self.assertLess(secs, 2.5, "the git step ran on past the timeout instead of being killed at it")
        self.assertFalse((self.q / "widget").exists())
        time.sleep(0.3)
        ps = subprocess.run(["pgrep", "-f", f"127.0.0.1:{srv.port}"], capture_output=True, text=True).stdout.split()
        self.assertEqual(ps, [])

    def test_run_group_kills_grandchildren_on_timeout(self):
        pidfile = self.td / "pid"
        t0 = time.monotonic()
        r = qc.run_group(["bash", "-c", f"sleep 300 & echo $! > {pidfile}; sleep 300"], timeout=1)
        self.assertEqual(r.reason, "timeout")
        self.assertLess(time.monotonic() - t0, 8)
        pid = int(pidfile.read_text())
        self.assertTrue(pid_gone(pid), f"pid {pid} still running")

    def test_run_group_sweeps_leftover_helpers_even_after_a_clean_exit(self):
        pidfile = self.td / "pid2"
        r = qc.run_group(["bash", "-c", f"(sleep 300 & echo $! > {pidfile}) ; exit 0"], timeout=10)
        self.assertEqual((r.returncode, r.reason), (0, ""))
        pid = int(pidfile.read_text())
        self.assertTrue(pid_gone(pid), f"pid {pid} still running")

    def test_a_timeout_in_git_is_a_result_not_an_exception(self):
        """S1: the git() wrapper no longer raises TimeoutExpired."""
        r = qc.git("--version", timeout=30)
        self.assertEqual(r.returncode, 0)
        with patch.object(qc.subprocess, "Popen", side_effect=AssertionError("unused")):
            pass
        slow = self.td / "bin"
        slow.mkdir()
        (slow / "git").write_text("#!/bin/sh\nsleep 300\n")
        (slow / "git").chmod(0o755)
        with patch.dict(os.environ, {"PATH": f"{slow}:{os.environ['PATH']}"}):
            r = qc.git("fetch", timeout=1)
        self.assertEqual(r.reason, "timeout")

    def test_a_cross_host_redirect_is_not_followed(self):
        """S3: http.followRedirects=false. The redirect target must see zero requests."""
        pin = publish(self.srv_root, self.td / "w", "r", {"README.md": "hi\n"})
        with Server(self.srv_root) as target:
            with Server(self.srv_root, redirect_to=f"http://localhost:{target.port}") as front:
                rc, out, err, _ = self.clone(front.url("r"), pin)
                self.assertNotEqual(rc, 0)
                self.assertGreaterEqual(len(front.log), 1)
                self.assertEqual(target.log, [], "the redirect was followed to another host")
                self.assertFalse((self.q / "widget").exists())

    def test_control_git_without_the_flag_does_follow_the_redirect(self):
        pin = publish(self.srv_root, self.td / "w", "r2", {"README.md": "hi\n"})
        with Server(self.srv_root) as target:
            with Server(self.srv_root, redirect_to=f"http://localhost:{target.port}") as front:
                env = dict(qc.git_env(), NO_PROXY="127.0.0.1,localhost")
                r = subprocess.run(["git", "-c", "protocol.file.allow=never", "ls-remote", front.url("r2")],
                                   env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertGreaterEqual(len(target.log), 1)
        self.assertIn(pin, r.stdout)


class RootGuardTest(unittest.TestCase):
    def setUp(self):
        self.td = private_tmp(self, "dolios-root-")
        self.home = self.td / "home"
        for d in (".ssh", ".grok", ".config/dolios", ".cache/dolios/quarantine"):
            (self.home / d).mkdir(parents=True)
        p = patch.dict(os.environ, {"HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)

    def test_refused_roots(self):
        """S4: home and its parents, secrets, system dirs, shared dirs, and links to any of them."""
        (self.td / "linkhome").symlink_to(self.home)
        (self.td / "linkssh").symlink_to(self.home / ".ssh")
        (self.td / "linkgrok").symlink_to(self.home / ".grok")
        (self.td / "linketc").symlink_to("/etc")
        (self.td / "nested").mkdir()
        (self.td / "nested" / "deep").symlink_to(self.home)
        for bad in (self.home, self.td, Path("/"), self.home / ".ssh", self.home / ".ssh" / "q", self.home / ".grok",
                    self.home / ".grok" / "x", self.home / ".config", self.home / ".config" / "dolios",
                    self.home / ".cache", Path("/etc"), Path("/etc/q"), Path("/usr/lib/q"), Path("/var/lib/q"),
                    Path("/root/q"), Path("/proc/q"), Path("/boot"), Path("/tmp"), Path("/var/tmp"), Path("/dev/shm"),
                    self.td / "linkhome", self.td / "linkssh", self.td / "linkssh" / "q",
                    self.td / "linkgrok" / "q", self.td / "linketc", self.td / "linketc" / "q",
                    self.td / "nested" / "deep", Path("rel/q")):
            with self.subTest(bad=str(bad)):
                self.assertNotEqual(qc.root_refusal(bad), "", bad)
                with patch.dict(os.environ, {"DOLIOS_QUARANTINE_DIR": str(bad)}):
                    with self.assertRaises(lane_cage.CageError):
                        lane_cage.quarantine_root()

    def test_allowed_roots(self):
        for ok in (self.home / ".cache" / "dolios" / "quarantine", self.td / "q", Path("/tmp/dolios-q-x"),
                   Path("/var/tmp/dolios-q-x"), self.home / "DEVELOP" / "q"):
            with self.subTest(ok=str(ok)):
                self.assertEqual(qc.root_refusal(ok), "")

    def test_the_cage_mounts_the_resolved_path_and_only_the_slug_tree(self):
        real = self.td / "real_q"
        (real / "widget").mkdir(parents=True)
        (real / "sibling").mkdir()
        (self.td / "alias").symlink_to(real)
        with patch.dict(os.environ, {"DOLIOS_QUARANTINE_DIR": str(self.td / "alias")}):
            root = lane_cage.quarantine_root()
        self.assertEqual(root, real)
        self.assertEqual(lane_cage.quarantine_tree(root, "widget"), real / "widget")
        self.assertIsNone(lane_cage.quarantine_tree(root, "absent"))
        (real / "evil").symlink_to(self.home)
        self.assertIsNone(lane_cage.quarantine_tree(root, "evil"))

    def test_quarantine_clone_and_prefetch_refuse_a_root_linked_to_home_and_delete_nothing(self):
        (self.td / "q").symlink_to(self.home)
        victim = self.home / "widget"
        victim.mkdir()
        (victim / "keep.txt").write_text("keep\n")
        card = self.td / "card.json"
        card.write_text(json.dumps({"github": "https://github.com/o/widget", "pin": "a" * 40}))
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "quarantine_clone.py"), "--slug", "widget",
                            "--url", "https://github.com/o/widget", "--pin", "a" * 40, "--root", str(self.td / "q")],
                           capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("refused", r.stderr)
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "lane_prefetch.py"), "--slug", "widget",
                            "--card", str(card), "--root", str(self.td / "q")], capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertTrue((victim / "keep.txt").exists())

    def test_the_cage_cli_refuses_a_root_linked_to_home(self):
        (self.td / "q").symlink_to(self.home)
        wt = self.td / "wt"
        wt.mkdir()
        sh("git", "init", "-q", str(wt))
        prompt = self.td / "p.txt"
        prompt.write_text("x\n")
        env = dict(os.environ, DOLIOS_QUARANTINE_DIR=str(self.td / "q"), DOLIOS_LANE_GROK_AUTH=str(self.td / "none.json"))
        env.pop("XAI_API_KEY", None)
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "lane_cage.py"), "grok", "--kind", "eval", "--wt", str(wt),
                            "--prompt", str(prompt), "--grok", str(ROOT / "tests" / "fixtures" / "cage_probe.py"),
                            "--print", "--quarantine-slug", "widget"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("lane-cage:", r.stderr)


class PrivateTmpTest(unittest.TestCase):
    """F1: the prefetch tests do not depend on what other test modules left in the process."""

    def test_private_tmp_ignores_a_leaked_tmpdir_home_and_quarantine_dir(self):
        import pwd
        inside = Path.cwd() / "tmp"  # a directory inside the worktree, as test_mvp_1031_receipt leaves it
        leak = {"TMPDIR": str(inside), "HOME": str(inside / "fake-home"), "DOLIOS_QUARANTINE_DIR": str(inside / "q")}

        class Probe(unittest.TestCase):
            def runTest(self):
                pass

        probe = Probe()
        with patch.dict(os.environ, leak), patch.object(tempfile, "tempdir", str(inside)):
            td = private_tmp(probe, "dolios-probe-")
            self.assertTrue(td.is_dir())
            self.assertEqual(td.parent, Path("/tmp"))
            self.assertEqual(Path(os.environ["HOME"]), td / "fake-home")
            self.assertNotEqual(os.environ["HOME"], leak["HOME"])
            self.assertNotEqual(os.environ["HOME"], pwd.getpwuid(os.getuid()).pw_dir)
            self.assertNotIn("TMPDIR", os.environ)
            self.assertNotIn("DOLIOS_QUARANTINE_DIR", os.environ)
            self.assertIsNone(tempfile.tempdir)
            self.assertEqual(qc.root_refusal(td / "q"), "")
            probe.doCleanups()
            self.assertFalse(td.exists())
            self.assertEqual(os.environ["HOME"], leak["HOME"])  # restored for whoever runs next
            self.assertEqual(tempfile.tempdir, str(inside))


class TestTempDirTest(unittest.TestCase):
    def _run(self, **env):
        e = {k: v for k, v in os.environ.items() if k not in ("DOLIOS_QUARANTINE_DIR", "DOLIOS_TEST_REAL_QUARANTINE")}
        e.update(env)
        r = subprocess.run([sys.executable, "-c",
                            "import tests, os; d = os.environ['DOLIOS_QUARANTINE_DIR']; "
                            "open(d + '/x', 'w').write('1') if os.path.isdir(d) else None; print(d)"],
                           capture_output=True, text=True, cwd=str(ROOT), env=e)
        return r.stdout.strip()

    def test_an_exported_quarantine_dir_is_ignored_and_the_temp_dir_is_fresh_and_removed(self):
        """S8: tests never touch an exported root, and never use a predictable path."""
        a = self._run(DOLIOS_QUARANTINE_DIR="/srv/someone/.cache/dolios/quarantine")
        b = self._run(DOLIOS_QUARANTINE_DIR="/srv/someone/.cache/dolios/quarantine")
        for d in (a, b):
            self.assertNotEqual(d, "/srv/someone/.cache/dolios/quarantine")
            self.assertTrue(Path(d).name.startswith("dolios-test-quarantine-"), d)
            self.assertNotEqual(Path(d).name, f"dolios-test-quarantine-{os.getuid()}")
            self.assertFalse(Path(d).exists(), "removed at exit")
        self.assertNotEqual(a, b)

    def test_the_explicit_opt_out_keeps_the_exported_value(self):
        self.assertEqual(self._run(DOLIOS_QUARANTINE_DIR="/x/y", DOLIOS_TEST_REAL_QUARANTINE="1"), "/x/y")


if __name__ == "__main__":
    unittest.main()
