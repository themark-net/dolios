"""Offline checks for the Agent Cockpit keyless trial artifacts.

No upstream checkout or npm install is needed. The artifact tests read the
committed results, verdict, probe, and stage card. The probe exit tests run
eval/evals/agent-cockpit/probe.py as a subprocess against a missing checkout,
a throwaway git checkout, a pinned-looking checkout without node_modules, and
a pinned-looking checkout whose node and npm are stubs on PATH, so a failing
check can be produced without the real tool.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "agent-cockpit"
PROBE = EVAL / "probe.py"
CARD = ROOT / "data" / "stages" / "agent-cockpit.json"
PIN = "a968c6bc2568a5036981f896939234aaac29c1cd"

SECRET_PATTERNS = [
    re.compile(r"/home/"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(sk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
]
HOST_PATTERNS = [
    re.compile(r"\bnimo\b", re.I),
]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class AgentCockpitTrialArtifacts(unittest.TestCase):
    def setUp(self):
        self.results = load(EVAL / "results.json")
        self.verdict = load(EVAL / "VERDICT.json")
        self.card = load(CARD)

    def test_pin_matches_card_and_artifacts(self):
        self.assertEqual(self.card["pin"], PIN)
        self.assertEqual(self.results["pin"], PIN)
        self.assertEqual(self.results["upstream_head"], PIN)
        self.assertEqual(self.verdict["pin"], PIN)
        self.assertEqual(self.verdict["upstream_head"], PIN)
        self.assertIn(PIN, PROBE.read_text(encoding="utf-8"))
        self.assertEqual(self.results["package_version"], "0.1.0")
        self.assertEqual(self.results["package"], "@tingyen/agent-cockpit")
        self.assertEqual(self.results["license"], "AGPL-3.0-or-later")
        self.assertEqual(self.verdict["license_expression"], "AGPL-3.0-or-later")
        self.assertEqual(self.results["direct_dependencies"], ["@modelcontextprotocol/sdk", "zod"])

    def test_card_promoted_to_i1_by_rules(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["by"], "rules")
        self.assertEqual(moves[0]["verdict"], "eval/evals/agent-cockpit/VERDICT.json")
        self.assertEqual(self.card.get("tier_ceiling"), "I3")
        raises = [h for h in self.card.get("ceiling_history", []) if h.get("to") == "I3"]
        self.assertEqual(len(raises), 1)
        self.assertIn("eval/evals/agent-cockpit/VERDICT.json", raises[0]["evidence"])
        self.assertIn("probe:eval/evals/agent-cockpit/results.json", self.card["evidence"])
        self.assertTrue(self.card["next_gate"].startswith("I1 staged evaluation recorded."))

    def test_verdict_required_fields_and_exact_gates(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertEqual(self.verdict["value_gate"], "pass")
        self.assertEqual(self.verdict["modularity_gate"], "pass")
        self.assertEqual(self.verdict["modularity_legs"]["bounded_surface"], "pass")
        self.assertEqual(self.verdict["modularity_legs"]["local_code_needed"], "pass")
        self.assertEqual(self.verdict["modularity_legs"]["isolatable"], "pass")
        self.assertEqual(self.verdict["modularity_legs"]["reversible"], "pass")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "evidence_chain_trial_checks")
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])
        legs = self.verdict["value_criteria"]
        met = [legs[k]["met"] for k in ("gap_fill", "operator_leverage", "evidence", "blast_radius")]
        self.assertEqual(met, [True, False, True, True])
        self.assertEqual(sum(1 for m in met if m), self.verdict["value_legs_passed"])
        self.assertEqual(self.verdict["value_legs_passed"], 3)

    def test_check_counts_agree(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], 26)
        self.assertEqual(self.results["checks_total"], 26)
        self.assertEqual(self.verdict["measured"]["checks"], checks)

    def test_evidence_chain_behavior_recorded(self):
        demo = self.results["demo"]
        self.assertEqual((demo["baseline"]["valid"], demo["baseline"]["total"]), (6, 6))
        self.assertEqual((demo["after_break"]["valid"], demo["after_break"]["total"]), (2, 6))
        self.assertEqual(demo["after_break"]["recheck"], ["C1", "C2", "C3", "C4"])
        self.assertEqual(demo["after_break"]["changed_files"], ["eval/judge.py"])
        self.assertEqual(demo["after_break"]["check_exit"], 1)
        self.assertEqual((demo["after_restore"]["valid"], demo["after_restore"]["total"]), (6, 6))
        self.assertEqual(demo["after_restore"]["check_exit"], 0)
        mcp = self.results["mcp_two_arm"]
        self.assertEqual(mcp["server"]["name"], "agent-cockpit")
        self.assertEqual(len(mcp["tools"]), 19)
        self.assertEqual(mcp["claim_evidence_values"], {"C1": [0.8], "C2": [0.6]})
        self.assertTrue(mcp["rejected_claim"]["is_error"])
        self.assertEqual(mcp["gate_rejected_events"], 1)
        self.assertEqual((mcp["baseline"]["valid"], mcp["baseline"]["total"]), (2, 2))
        self.assertEqual((mcp["after_edit"]["valid"], mcp["after_edit"]["total"]), (0, 2))
        self.assertEqual(mcp["after_edit"]["recheck"], ["C1", "C2"])
        self.assertEqual((mcp["after_revert"]["valid"], mcp["after_revert"]["total"]), (2, 2))
        self.assertEqual(self.results["board"]["root_status"], 200)
        self.assertEqual(self.results["board"]["api_state_claims"], 6)
        self.assertEqual(self.results["upstream_suite"], {"exit_code": 0, "tests": 34, "pass": 34, "fail": 0})
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        runtime = fp["package_files_bytes"] + fp["node_modules_bytes"]
        self.assertEqual(fp["runtime_package_plus_node_modules_bytes"], runtime)
        self.assertEqual(runtime, 18578609)
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["runtime_over_50mb_bar"], runtime > fp["i2_copy_bar_bytes"])
        self.assertFalse(fp["runtime_over_50mb_bar"])
        self.assertEqual(fp["installed_packages"], 95)
        self.assertEqual(self.verdict["measured"]["install_footprint"], fp)

    def test_probe_kills_process_groups_on_timeout(self):
        # Fail: stop_group skips the group kill once the leader has exited, so a
        # grandchild the leader forked keeps running.
        # Recover: the leader forks a sleeping grandchild and exits; stop_group
        # still kills the group and the grandchild is gone.
        mod = load_probe()
        leader_src = (
            "import os, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "    time.sleep(120)\n"
            "    os._exit(0)\n"
            "while not os.path.exists(sys.argv[1]) or os.path.getsize(sys.argv[1]) == 0:\n"
            "    time.sleep(0.01)\n"
            "os._exit(0)\n"
        )
        with tempfile.TemporaryDirectory(prefix="ac-stop-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            leader = subprocess.Popen([sys.executable, "-c", leader_src, str(pidfile)],
                                      start_new_session=True)
            gpid = None
            try:
                leader.wait(timeout=15)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
                    time.sleep(0.02)
                gpid = int(pidfile.read_text().strip())
                self.assertIsNotNone(leader.poll(), "leader should have exited before stop_group")
                self.assertTrue(_alive(gpid), "grandchild should be running before stop_group")
                mod.stop_group(leader)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and _alive(gpid):
                    time.sleep(0.05)
                self.assertFalse(_alive(gpid), "grandchild survived stop_group after the leader exited")
            finally:
                if gpid is not None and _alive(gpid):
                    try:
                        os.kill(gpid, 9)
                    except OSError:
                        pass
                if leader.poll() is None:
                    leader.kill()
                leader.wait()

    def test_parse_test_counts_reads_tap_and_spec_formats(self):
        mod = load_probe()
        tap = "1..34\n# tests 34\n# suites 0\n# pass 34\n# fail 0\n# cancelled 0\n"
        self.assertEqual(mod.parse_test_counts(tap), {"tests": 34, "pass": 34, "fail": 0})
        info = "\u2139"
        spec_out = "%s tests 34\n%s suites 2\n%s pass 33\n%s fail 1\n%s cancelled 0\n" % ((info,) * 5)
        self.assertEqual(mod.parse_test_counts(spec_out), {"tests": 34, "pass": 33, "fail": 1})
        colored = "\x1b[34m%s\x1b[39m pass 5\n" % info
        self.assertEqual(mod.parse_test_counts(colored)["pass"], 5)
        self.assertEqual(mod.parse_test_counts("no summary here"), {"tests": None, "pass": None, "fail": None})

    def test_zero_test_upstream_suite_does_not_pass(self):
        # Fail: a summary reporting 0 tests with 0 passes counts as all-pass (0 == 0).
        # Recover: the suite passes only when it ran at least one test and all of them passed.
        mod = load_probe()
        zero_tap = mod.parse_test_counts("# tests 0\n# pass 0\n# fail 0\n")
        self.assertEqual(zero_tap, {"tests": 0, "pass": 0, "fail": 0})
        self.assertFalse(mod.upstream_suite_passed(0, zero_tap))
        zero_spec = mod.parse_test_counts("\u2139 tests 0\n\u2139 pass 0\n\u2139 fail 0\n")
        self.assertFalse(mod.upstream_suite_passed(0, zero_spec))
        self.assertTrue(mod.upstream_suite_passed(0, {"tests": 34, "pass": 34, "fail": 0}))
        self.assertFalse(mod.upstream_suite_passed(1, {"tests": 34, "pass": 34, "fail": 0}))
        self.assertFalse(mod.upstream_suite_passed(0, {"tests": 34, "pass": 33, "fail": 1}))
        self.assertFalse(mod.upstream_suite_passed(0, {"tests": None, "pass": None, "fail": None}))

    def test_no_private_paths_hosts_secrets_or_binary_files(self):
        paths = sorted(EVAL.rglob("*")) + [CARD]
        scanned = 0
        for path in paths:
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            data = path.read_bytes()
            self.assertNotIn(b"\x00", data, "%s looks binary" % path.name)
            text = data.decode("utf-8")
            scanned += 1
            if path != CARD:
                self.assertNotIn(path.suffix.lower(), ("." + "hex", ".b64", ".base64"),
                                 "%s is a binary or encoded file" % path.name)
                encoded_lines = [
                    line.strip() for line in text.splitlines()
                    if re.fullmatch(r"[0-9A-Fa-f]{64,}", line.strip())
                    or re.fullmatch(r"[A-Za-z0-9+/]{80,}={0,2}", line.strip())
                ]
                self.assertLess(sum(len(line) for line in encoded_lines), 256,
                                "%s looks like an encoded blob" % path.name)
                self.assertIsNone(re.search(r"[A-Za-z0-9+/]{256,}", text),
                                  "%s contains a long encoded blob" % path.name)
            for pat in SECRET_PATTERNS + HOST_PATTERNS:
                self.assertIsNone(pat.search(text), "%s matches %s" % (path.name, pat.pattern))
        self.assertGreaterEqual(scanned, 4)


def load_probe():
    spec = importlib.util.spec_from_file_location("agent_cockpit_probe", PROBE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _alive(pid: int) -> bool:
    try:
        state = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


GIT_STUB = """#!/bin/sh
for a in "$@"; do
  if [ "$a" = "rev-parse" ]; then echo "%s"; exit 0; fi
  if [ "$a" = "status" ]; then exit 0; fi
done
exit 0
""" % PIN

NODE_STUB = """#!/bin/sh
if [ "$1" = "--version" ]; then echo v22.23.0; exit 0; fi
exit 1
"""

NPM_STUB = """#!/bin/sh
if [ -n "$NPM_CACHE_LOG" ]; then printf '%s\n' "$npm_config_cache" > "$NPM_CACHE_LOG"; fi
exit 1
"""


def write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class AgentCockpitProbeExits(unittest.TestCase):
    def run_probe(self, root: Path, *args: str, env_extra: dict | None = None):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", HOME=str(root / "h"), TMPDIR=str(root))
        (root / "h").mkdir(exist_ok=True)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(PROBE), *args, "--out", str(root / "out.json")],
                              capture_output=True, text=True, env=env, timeout=180, cwd=str(root))

    def fake_upstream(self, root: Path, with_modules: bool) -> Path:
        up = root / "up"
        (up / "bin").mkdir(parents=True)
        (up / "package.json").write_text(json.dumps({
            "name": "@tingyen/agent-cockpit", "version": "0.1.0", "license": "AGPL-3.0-or-later",
            "engines": {"node": ">=22.13"},
            "dependencies": {"@modelcontextprotocol/sdk": "^1.32.2", "zod": "^4.6.7"},
        }), encoding="utf-8")
        (up / "bin" / "cockpit.mjs").write_text("// stub\n", encoding="utf-8")
        (up / "LICENSE").write_text("GNU AFFERO GENERAL PUBLIC LICENSE\nVersion 3, 19 November 2007\n", encoding="utf-8")
        if with_modules:
            sdk = up / "node_modules" / "@modelcontextprotocol" / "sdk"
            sdk.mkdir(parents=True)
            (sdk / "package.json").write_text('{"name":"@modelcontextprotocol/sdk"}\n', encoding="utf-8")
        return up

    def stub_path(self, root: Path, git_pin: bool) -> dict:
        bindir = root / "bin"
        bindir.mkdir()
        if git_pin:
            write_exec(bindir / "git", GIT_STUB)
        write_exec(bindir / "node", NODE_STUB)
        write_exec(bindir / "npm", NPM_STUB)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ac-") as tmp:
            root = Path(tmp)
            proc = self.run_probe(root, "--upstream", str(root / "missing"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream checkout missing", proc.stderr)
            self.assertFalse((root / "out.json").exists())

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ac-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_modules=True)
            genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
            subprocess.run(["git", "init", "-q", str(up)], check=True, env=genv)
            subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=genv)
            subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=genv)
            head = subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True, env=genv).stdout.strip()
            self.assertNotEqual(head, PIN)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def test_missing_node_modules_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ac-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_modules=False)
            env = self.stub_path(root, git_pin=True)
            proc = self.run_probe(root, "--upstream", str(up), env_extra=env)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream dependencies missing", proc.stderr)
            self.assertFalse((root / "out.json").exists())

    def test_stub_tools_failed_check_exits_1(self):
        with tempfile.TemporaryDirectory(prefix="ac-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_modules=True)
            env = self.stub_path(root, git_pin=True)
            proc = self.run_probe(root, "--upstream", str(up), env_extra=env)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            failed = json.loads(proc.stdout)["failed"]
            self.assertIn("demo_builds", failed)
            self.assertIn("upstream_suite_all_pass", failed)
            self.assertTrue((root / "out.json").is_file())
            written = load(root / "out.json")
            self.assertLess(written["checks_passed"], written["checks_total"])


    def test_npm_test_cache_is_isolated_under_probe_temp_dir(self):
        # Fail: npm test uses the default $HOME/.npm cache, so watched_paths_unchanged trips.
        # Recover: the npm stub records npm_config_cache, which sits under the probe TMPDIR
        # and outside the stub HOME.
        with tempfile.TemporaryDirectory(prefix="ac-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_modules=True)
            env = self.stub_path(root, git_pin=True)
            log = root / "npm-cache.log"
            env["NPM_CACHE_LOG"] = str(log)
            proc = self.run_probe(root, "--upstream", str(up), env_extra=env)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertTrue(log.is_file(), "npm stub was not invoked\n" + proc.stdout + proc.stderr)
            cache = Path(log.read_text(encoding="utf-8").strip()).resolve()
            self.assertTrue(cache.is_relative_to(root.resolve()), str(cache))
            self.assertFalse(cache.is_relative_to((root / "h").resolve()), str(cache))
            self.assertEqual(cache.name, "npm-cache")


def _load_probe_for_snapshot_test():
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_cockpit_probe_snapshot_test", PROBE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rss_kb_snapshot_test() -> int:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


class AgentCockpitSnapshotIsShallow(unittest.TestCase):
    """The watched-path snapshot must not recurse into or read the real HOME."""

    def snap(self, mod, base):
        return mod.snapshot([base], skip=[])

    def test_snapshot_is_shallow_and_never_reads_contents(self):
        # Fail: the snapshot recurses through the real HOME and reads whole files
        # into memory, which exhausted host memory on a HOME with a very large file.
        # Recover: only top-level entries are listed and only metadata is recorded.
        import time
        mod = _load_probe_for_snapshot_test()
        with tempfile.TemporaryDirectory(prefix="snap-") as tmp:
            base = Path(tmp) / "watched"
            (base / "deep" / "deeper").mkdir(parents=True)
            (base / "deep" / "deeper" / "nested.txt").write_text("x", encoding="utf-8")
            big = base / "big.bin"
            with open(big, "wb") as fh:
                fh.truncate(8 * 1024 ** 3)  # sparse: costs no disk, but 8 GiB if read
            (base / "top.txt").write_text("a", encoding="utf-8")
            (base / "real").mkdir()
            (base / "to_dir").symlink_to(base / "real")
            (base / "broken").symlink_to(base / "missing")
            before_rss = _rss_kb_snapshot_test()
            t0 = time.monotonic()
            snap = self.snap(mod, base)
            elapsed = time.monotonic() - t0
            after_rss = _rss_kb_snapshot_test()
            self.assertLess(elapsed, 5, "snapshot took %.2f s next to an 8 GiB sparse file" % elapsed)
            self.assertLess(after_rss - before_rss, 512 * 1024, "snapshot memory grew like a content read")
            keys = sorted(Path(k).name for k in snap)
            self.assertEqual(keys, ["big.bin", "broken", "deep", "real", "to_dir", "top.txt"])
            self.assertEqual(snap[str(base / "deep")], "dir")
            self.assertTrue(snap[str(base / "big.bin")].startswith("file:%d:" % (8 * 1024 ** 3)))
            self.assertTrue(snap[str(base / "to_dir")].startswith("link:"))
            self.assertTrue(snap[str(base / "broken")].startswith("link:"))
            (base / "deep" / "deeper" / "another.txt").write_text("y", encoding="utf-8")
            self.assertEqual(self.snap(mod, base), snap, "nested change altered a shallow snapshot")
            (base / "new.txt").write_text("z", encoding="utf-8")
            self.assertNotEqual(self.snap(mod, base), snap, "new top-level file was not detected")
        src = PROBE.read_text(encoding="utf-8")
        snap_src = src[src.index("def _entry_kind("):src.index("\ndef ", src.index("def snapshot(") + 1)]
        self.assertNotIn("read_bytes", snap_src)
        self.assertNotIn("rglob", snap_src)


class AgentCockpitGitTimeout(unittest.TestCase):
    def test_git_timeout_kills_git_process_group(self):
        # Fail: git() runs git via subprocess.run, so on timeout only git itself is
        # killed and a helper it spawned (holding the output pipe) survives.
        # Recover: git runs in its own session and the timeout kills the whole group.
        import signal
        import time
        mod = load_probe()

        def alive(pid):
            try:
                state = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
            except (OSError, IndexError):
                return False
            return state != "Z"

        with tempfile.TemporaryDirectory(prefix="git-timeout-") as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            pidfile = root / "git-grandchild.pid"
            write_exec(bindir / "git", '#!/bin/sh\nsleep 300 &\necho $! > "%s"\nwait\n' % pidfile)
            old_path = os.environ.get("PATH", "")
            old_timeout = mod.GIT_TIMEOUT_S
            gpid = None
            try:
                os.environ["PATH"] = str(bindir) + os.pathsep + old_path
                mod.GIT_TIMEOUT_S = 2
                t0 = time.monotonic()
                res = mod.git(root, "rev-parse", "HEAD")
                elapsed = time.monotonic() - t0
                self.assertEqual(res.returncode, 124)
                self.assertIn("git timed out after 2s", res.stderr)
                self.assertLess(elapsed, 30, "git() waited %.1f s after its timeout" % elapsed)
                gpid = int(pidfile.read_text().strip())
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and alive(gpid):
                    time.sleep(0.05)
                self.assertFalse(alive(gpid), "grandchild of a hanging git survived the git timeout")
            finally:
                os.environ["PATH"] = old_path
                mod.GIT_TIMEOUT_S = old_timeout
                if gpid is not None and alive(gpid):
                    try:
                        os.kill(gpid, signal.SIGKILL)
                    except OSError:
                        pass


if __name__ == "__main__":
    unittest.main()
