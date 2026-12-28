"""Offline checks for the agent-custody keyless trial artifacts (Entry 204).

No upstream checkout, bun install, or build is needed. The artifact tests read
the committed results, verdict, probe, and stage card. The probe exit tests run
eval/evals/agent-custody/probe.py as a subprocess against a missing checkout, a
directory that is not a git checkout, a throwaway git checkout at another
commit, a pinned-looking checkout without dependencies, a pinned-looking
checkout without the build, and a pinned-looking checkout whose node is a stub,
so a failing check can be produced without the real tool.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "agent-custody"
PROBE = EVAL / "probe.py"
CARD = ROOT / "data" / "stages" / "agent-custody.json"
PIN = "065a02fcc455f4217cd4d10792caf744c7a7b8e7"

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


def load_probe():
    spec = importlib.util.spec_from_file_location("agent_custody_probe", PROBE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _alive(pid: int) -> bool:
    try:
        state = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


class AgentCustodyTrialArtifacts(unittest.TestCase):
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
        self.assertEqual(self.results["package_version"], "0.16.8")
        self.assertEqual(self.results["package"], "@agent-custody/receipts")
        self.assertEqual(self.results["license"], "Apache-2.0")
        self.assertEqual(self.verdict["license_expression"], "Apache-2.0")
        self.assertEqual(self.results["license_sha256"], self.results["package_license_sha256"])
        self.assertEqual(self.verdict["license_sha256"], self.results["license_sha256"])
        self.assertEqual(self.results["direct_dependencies"],
                         ["@cedar-policy/cedar-wasm", "@modelcontextprotocol/sdk",
                          "@open-policy-agent/opa-wasm", "zod"])
        self.assertEqual(self.verdict["direct_dependency_count"], 4)

    def test_card_promoted_to_i1_by_rules(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["by"], "rules")
        self.assertEqual(moves[0]["verdict"], "eval/evals/agent-custody/VERDICT.json")
        self.assertEqual(self.card.get("tier_ceiling"), "I3")
        raises = [h for h in self.card.get("ceiling_history", []) if h.get("to") == "I3"]
        self.assertEqual(len(raises), 1)
        self.assertIn("eval/evals/agent-custody/VERDICT.json", raises[0]["evidence"])
        self.assertIn("probe:eval/evals/agent-custody/results.json", self.card["evidence"])
        self.assertIn("probe:eval/evals/agent-custody/probe.py", self.card["evidence"])
        self.assertTrue(self.card["next_gate"].startswith("I1 staged evaluation recorded."))
        self.assertEqual(self.card["next_gate"], self.verdict["next_gate"])

    def test_verdict_required_fields_and_exact_gates(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertEqual(self.verdict["value_gate"], "pass")
        self.assertEqual(self.verdict["modularity_gate"], "pass")
        for leg in ("bounded_surface", "local_code_needed", "isolatable", "reversible"):
            self.assertEqual(self.verdict["modularity_legs"][leg], "pass")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "custody_gateway_trial_checks")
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
        self.assertTrue(all(checks.values()))
        self.assertEqual(self.verdict["measured"]["checks"], checks)

    def test_gateway_behavior_recorded(self):
        demo = self.results["demo"]
        self.assertEqual(demo["exit_code"], 0)
        self.assertEqual(demo["tools_visible"], ["customer.lookup", "stripe.refund"])
        self.assertEqual(len(demo["executed"]), 2)
        self.assertEqual(len(demo["denied"]), 4)
        self.assertEqual(demo["verify_results"],
                         ["VERIFIED", "VERIFIED", "VERIFIED", "VERIFIED", "NOT VERIFIED", "VERIFIED", "VERIFIED"])
        self.assertEqual(demo["gateway_receipts"], 4)
        self.assertEqual(demo["sdk_receipts"], 2)
        self.assertEqual(demo["log_leaves"], 4)

        gw = self.results["gateway_receipts_decoded"]
        self.assertEqual(len(gw), 4)
        for r in gw:
            self.assertEqual(r["issuer_kind"], "gateway")
            self.assertEqual(r["decision_provenance"], "observed")
            self.assertTrue(r["has_delegation"])
        summary = sorted((r["tool"], json.dumps(r["args"], sort_keys=True), r["policy_decision"], r["execution_status"])
                         for r in gw)
        self.assertEqual(summary, sorted([
            ("stripe.refund", json.dumps({"amount": 50000, "customer_id": "cust_123"}, sort_keys=True), "allow", "executed"),
            ("stripe.refund", json.dumps({"amount": 500000, "customer_id": "cust_123"}, sort_keys=True), "deny", "denied"),
            ("stripe.refund", json.dumps({"amount": 50000, "customer_id": "cust_999"}, sort_keys=True), "deny", "denied"),
            ("stripe.payout", json.dumps({"amount": 100}, sort_keys=True), "deny", "denied"),
        ]))
        sdk = self.results["sdk_receipts_decoded"]
        self.assertEqual(len(sdk), 2)
        self.assertTrue(all(r["issuer_kind"] == "sdk" and r["decision_provenance"] == "claimed" for r in sdk))

        cli = self.results["cli_verify"]
        self.assertEqual(len(cli["gateway_receipts"]), 4)
        self.assertTrue(all(v["exit_code"] == 0 and v["result"] == "VERIFIED" for v in cli["gateway_receipts"]))
        self.assertTrue(all(v["exit_code"] == 0 and v["result"] == "VERIFIED" for v in cli["sdk_receipts"]))
        self.assertEqual(len(cli["sdk_receipts"]), 2)
        for key in ("upstream_tampered_receipt", "probe_edited_allowed_receipt", "allowed_receipt_with_wrong_issuer_key"):
            self.assertEqual(cli[key]["exit_code"], 1, key)
            self.assertEqual(cli[key]["result"], "NOT VERIFIED", key)
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_upstream_suite_recorded_honestly(self):
        suite = self.results["upstream_suite"]
        self.assertTrue(suite["ran"])
        self.assertEqual((suite["tests"], suite["passed"], suite["failed"], suite["skipped"]), (1236, 1212, 13, 11))
        self.assertEqual(suite["passed"] + suite["failed"] + suite["skipped"], suite["tests"])
        self.assertFalse(suite["all_passed"])
        self.assertFalse(suite["opa_binary_on_path"])
        self.assertIn("test/door.test.ts", suite["failed_files"])
        self.assertIn("test/policy-rego.test.ts", suite["failed_files"])

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        runtime = fp["receipts_dist_bytes"] + fp["production_dependency_closure_bytes"]
        self.assertEqual(fp["runtime_dist_plus_production_dependencies_bytes"], runtime)
        self.assertEqual(fp["receipts_dist_bytes"], 1406725)
        self.assertEqual(fp["production_dependency_closure_bytes"], 31126495)
        self.assertEqual(runtime, 32533220)
        self.assertEqual(fp["production_dependency_closure_missing"], [])
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["runtime_over_50mb_bar"], runtime > fp["i2_copy_bar_bytes"])
        self.assertFalse(fp["runtime_over_50mb_bar"])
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
        with tempfile.TemporaryDirectory(prefix="acu-stop-") as tmp:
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

    def test_run_timeout_kills_grandchild_and_reports_timeout(self):
        # Fail: a timed-out command leaves a forked grandchild running, or run()
        # does not mark the timeout.
        # Recover: run() stops the whole group on timeout and returns timed_out.
        mod = load_probe()
        src = (
            "import os, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory(prefix="acu-run-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            gpid = None
            try:
                res = mod.run([sys.executable, "-c", src, str(pidfile)], Path(tmp), dict(os.environ), timeout=2)
                self.assertTrue(res["timed_out"])
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
                    time.sleep(0.02)
                gpid = int(pidfile.read_text().strip())
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and _alive(gpid):
                    time.sleep(0.05)
                self.assertFalse(_alive(gpid), "grandchild survived a run() timeout")
            finally:
                if gpid is not None and _alive(gpid):
                    try:
                        os.kill(gpid, 9)
                    except OSError:
                        pass

    def test_stop_group_never_signals_own_process_group(self):
        # Fail: stop_group calls os.killpg on the caller's own process group and
        # kills the caller.
        # Recover: when the target pid equals the caller's process group, only
        # the target process itself is signalled.
        driver = (
            "import importlib.util, os, signal, sys\n"
            "spec = importlib.util.spec_from_file_location('p', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
            "class Fake:\n"
            "    pid = os.getpgrp()\n"
            "    sent = []\n"
            "    def poll(self): return None\n"
            "    def send_signal(self, sig): self.sent.append(sig)\n"
            "    def wait(self, timeout=None): return 0\n"
            "fake = Fake()\n"
            "mod.stop_group(fake)\n"
            "open(sys.argv[2], 'w').write('returned %d' % len(fake.sent))\n"
        )
        with tempfile.TemporaryDirectory(prefix="acu-own-") as tmp:
            marker = Path(tmp) / "returned"
            proc = subprocess.Popen([sys.executable, "-c", driver, str(PROBE), str(marker)],
                                    start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True)
            try:
                out, err = proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                out, err = proc.communicate()
                self.fail("driver hung\n" + out + err)
            self.assertEqual(proc.returncode, 0, "driver died (status %s): %s" % (proc.returncode, err))
            self.assertTrue(marker.is_file(), "stop_group did not return: " + err)
            self.assertGreaterEqual(int(marker.read_text().split()[1]), 1, "target process was not signalled")

    def test_upstream_suite_parser_and_zero_test_rule(self):
        mod = load_probe()
        text = (" Test Files  5 failed | 77 passed (82)\n"
                "      Tests  13 failed | 1212 passed | 11 skipped (1236)\n")
        parsed = mod.parse_vitest(text)
        self.assertEqual(parsed, {"test_files": 82, "tests": 1236, "passed": 1212, "failed": 13, "skipped": 11})
        self.assertFalse(mod.upstream_suite_passed(1, parsed))
        zero = mod.parse_vitest("      Tests  0 passed (0)\n")
        self.assertEqual(zero["tests"], 0)
        self.assertFalse(mod.upstream_suite_passed(0, zero))
        self.assertTrue(mod.upstream_suite_passed(0, {"tests": 10, "passed": 10, "failed": 0}))
        self.assertFalse(mod.upstream_suite_passed(0, {"tests": None, "passed": None, "failed": None}))
        demo = mod.parse_demo("  EXECUTED {\"amount\":50000}\n  DENIED   x\nRESULT: VERIFIED\nRESULT: NOT VERIFIED\n")
        self.assertEqual(demo["executed"], ['{"amount":50000}'])
        self.assertEqual(demo["denied"], ["x"])
        self.assertEqual(demo["verify_results"], ["VERIFIED", "NOT VERIFIED"])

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


def write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class AgentCustodyProbeExits(unittest.TestCase):
    def run_probe(self, root: Path, *args: str, env_extra: dict | None = None):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", HOME=str(root / "h"), TMPDIR=str(root))
        (root / "h").mkdir(exist_ok=True)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(PROBE), *args, "--out", str(root / "out.json")],
                              capture_output=True, text=True, env=env, timeout=300, cwd=str(root))

    def fake_upstream(self, root: Path, with_modules: bool = True, with_build: bool = True) -> Path:
        up = root / "up"
        pkg = up / "packages" / "receipts"
        (pkg / "scripts").mkdir(parents=True)
        (up / "package.json").write_text(json.dumps({"name": "agent-custody", "license": "Apache-2.0"}),
                                         encoding="utf-8")
        (pkg / "package.json").write_text(json.dumps({
            "name": "@agent-custody/receipts", "version": "0.16.8", "license": "Apache-2.0",
            "engines": {"node": ">=22"},
            "dependencies": {"@cedar-policy/cedar-wasm": "4.12.0", "@modelcontextprotocol/sdk": "1.30.0",
                             "@open-policy-agent/opa-wasm": "1.10.0", "zod": "4.5.4"},
        }), encoding="utf-8")
        (pkg / "scripts" / "demo.ts").write_text("// stub\n", encoding="utf-8")
        lic = "                                 Apache License\n                           Version 2.0, January 2004\n"
        (up / "LICENSE").write_text(lic, encoding="utf-8")
        (pkg / "LICENSE").write_text(lic, encoding="utf-8")
        if with_modules:
            bindir = pkg / "node_modules" / ".bin"
            bindir.mkdir(parents=True)
            write_exec(bindir / "tsx", "#!/bin/sh\nexit 1\n")
            cedar = pkg / "node_modules" / "@cedar-policy" / "cedar-wasm"
            cedar.mkdir(parents=True)
            (cedar / "package.json").write_text('{"name":"@cedar-policy/cedar-wasm"}\n', encoding="utf-8")
        if with_build:
            (pkg / "dist").mkdir()
            (pkg / "dist" / "cli.js").write_text("// stub\n", encoding="utf-8")
        return up

    def git_commit(self, up: Path) -> str:
        genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        subprocess.run(["git", "init", "-q", str(up)], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=genv)
        return subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True, env=genv).stdout.strip()

    def stub_path(self, root: Path, git_pin: bool) -> dict:
        bindir = root / "bin"
        bindir.mkdir()
        if git_pin:
            write_exec(bindir / "git", GIT_STUB)
        write_exec(bindir / "node", NODE_STUB)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def assert_sentinel_kept(self, root: Path):
        self.assertEqual((root / "out.json").read_text(encoding="utf-8"), "sentinel\n")

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="acu-") as tmp:
            root = Path(tmp)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(root / "missing"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream checkout missing", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_non_git_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="acu-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            self.assertFalse((up / ".git").exists())
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream is not a git checkout", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="acu-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            head = self.git_commit(up)
            self.assertNotEqual(head, PIN)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assert_sentinel_kept(root)

    def test_missing_dependencies_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="acu-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_modules=False)
            self.git_commit(up)
            env = self.stub_path(root, git_pin=True)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up), env_extra=env)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream dependencies missing", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_missing_build_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="acu-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, with_build=False)
            self.git_commit(up)
            env = self.stub_path(root, git_pin=True)
            (root / "out.json").write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(root, "--upstream", str(up), env_extra=env)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream build missing", proc.stderr)
            self.assert_sentinel_kept(root)

    def test_stub_tools_failed_check_exits_1(self):
        with tempfile.TemporaryDirectory(prefix="acu-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            self.git_commit(up)
            env = self.stub_path(root, git_pin=True)
            proc = self.run_probe(root, "--upstream", str(up), env_extra=env)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            failed = json.loads(proc.stdout)["failed"]
            self.assertIn("demo_exit_0", failed)
            self.assertIn("cli_verifies_all_gateway_receipts", failed)
            self.assertTrue((root / "out.json").is_file())
            written = load(root / "out.json")
            self.assertLess(written["checks_passed"], written["checks_total"])
            text = (root / "out.json").read_text(encoding="utf-8")
            self.assertNotIn("/home/", text)
            self.assertNotIn(str(root.resolve()), text)


def _load_probe_for_snapshot_test():
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_custody_probe_snapshot_test", PROBE)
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


class AgentCustodySnapshotIsShallow(unittest.TestCase):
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


class AgentCustodyGitTimeout(unittest.TestCase):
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
