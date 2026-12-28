"""Offline checks for the tameru-compaction-system extract trial artifacts.

No upstream checkout, network, or model is needed. The test reads the
committed results, verdict, fixtures, and stage card.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "tameru-compaction-system"
PIN = "ae1a20820d14cdd7bef044172297d91ad36492f0"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class TameruTrialArtifacts(unittest.TestCase):
    def setUp(self):
        self.results = load(EVAL / "results.json")
        self.verdict = load(EVAL / "VERDICT.json")

    def test_pin_matches_card_and_artifacts(self):
        card = load(ROOT / "data" / "stages" / "tameru-compaction-system.json")
        self.assertEqual(card["pin"], PIN)
        self.assertEqual(self.results["pin"], PIN)
        self.assertEqual(self.results["upstream_head"], PIN)
        self.assertEqual(self.verdict["pin"], PIN)

    def test_verdict_required_fields(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertIn(self.verdict["value_gate"], ("pass", "fail"))
        self.assertIn(self.verdict["modularity_gate"], ("pass", "fail"))
        self.assertIn(self.verdict["proposed_stage"], ("I0", "I1", "I2", "I3", "I4"))
        self.assertEqual(self.verdict["metric"], "extract_trial_checks")
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])

    def test_fixture_hashes_match_results(self):
        for case in self.results["cases"]:
            path = ROOT / case["fixture"]
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(digest, case["fixture_sha256"], case["name"])

    def test_call_kept_recovery_storage_off(self):
        call = self.results["call"]
        self.assertEqual(call["strategy"], "extract")
        self.assertIs(call["ccr"], False)
        self.assertIs(call["citations"], False)
        self.assertIsNone(call["summary_endpoint"])
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_check_counts_agree(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))

    def test_outputs_not_longer_than_inputs(self):
        for case in self.results["cases"]:
            self.assertLessEqual(case["output"]["chars"], case["input"]["chars"], case["name"])
            self.assertGreaterEqual(case["evidence_kept"], 0)
            self.assertLessEqual(case["evidence_kept"], case["evidence_total"])



    def test_card_is_promoted_to_i1_with_ceiling_i3(self):
        card = load(ROOT / "data" / "stages" / "tameru-compaction-system.json")
        self.assertEqual(card["integration_stage"], "I1")
        self.assertEqual(card["tier_ceiling"], "I3")


PROBE = EVAL / "probe.py"


@unittest.skipUnless(shutil.which("git"), "git is required")
class TameruProbeRefusesWrongPin(unittest.TestCase):
    def run_probe(self, upstream: Path, out: Path):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [sys.executable, str(PROBE), "--upstream", str(upstream), "--out", str(out)],
            capture_output=True, text=True, env=env, timeout=120,
        )

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            proc = self.run_probe(Path(tmp) / "missing", out)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream checkout missing", proc.stderr)
            self.assertFalse(out.exists())

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            up = Path(tmp) / "src"
            (up / "src" / "tameru").mkdir(parents=True)
            (up / "src" / "tameru" / "compress_context.py").write_text("# not the pin\n", encoding="utf-8")
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
            subprocess.run(["git", "init", "-q", str(up)], check=True, env=env)
            subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=env)
            subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=env)
            head = subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True, env=env).stdout.strip()
            self.assertNotEqual(head, PIN)
            out = Path(tmp) / "results.json"
            out.write_text("sentinel\n", encoding="utf-8")
            proc = self.run_probe(up, out)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")


# Driver that runs probe.py in this interpreter with the pin check answered
# by a stubbed "git rev-parse" and a stub tameru that makes every output
# longer than its input, so checks fail without an upstream checkout.
TAMERU_FAILING_DRIVER = r"""
import importlib.util, subprocess, sys, types
probe_path, up, out, pin = sys.argv[1:5]
real_run = subprocess.run
def fake_run(cmd, *a, **kw):
    if isinstance(cmd, list) and cmd[:1] == ["git"] and "rev-parse" in cmd:
        return subprocess.CompletedProcess(cmd, 0, pin + "\n", "")
    return real_run(cmd, *a, **kw)
subprocess.run = fake_run
pkg = types.ModuleType("tameru")
mod = types.ModuleType("tameru.compress_context")
class Result:
    def __init__(self, text):
        self.compressed_text = (text if isinstance(text, str) else "") + " PADDING" * 3
        self.original_tokens = 10
        self.kept_tokens = 10
        self.tokens_saved_pct = 0.0
        self.fail_open = False
        self.reasons = []
        self.stable_key = "k"
mod.compress_context = lambda text, query, **kw: Result(text)
sys.modules["tameru"] = pkg
sys.modules["tameru.compress_context"] = mod
spec = importlib.util.spec_from_file_location("tameru_probe_under_test", probe_path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
sys.argv = [probe_path, "--upstream", up, "--out", out]
raise SystemExit(probe.main())
"""


class TameruProbeFailsClosedOnFailedCheck(unittest.TestCase):
    """probe.py exits 1 (not 0) when the pin matches but a check fails.

    Fail: a failed check is reported with exit 0, so an automated rerun
    treats a failed trial as a pass.
    """

    def test_failed_check_exits_1_and_writes_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            up = root / "src"
            (up / "src" / "tameru").mkdir(parents=True)
            (up / "src" / "tameru" / "compress_context.py").write_text("# stub\n", encoding="utf-8")
            (up / "pyproject.toml").write_text("dependencies = []\n", encoding="utf-8")
            (up / "LICENSE").write_text("Apache License\n", encoding="utf-8")
            home = root / "home"
            home.mkdir()
            driver = root / "driver.py"
            driver.write_text(TAMERU_FAILING_DRIVER, encoding="utf-8")
            out = root / "results.json"
            env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.run(
                [sys.executable, str(driver), str(PROBE), str(up), str(out), PIN],
                capture_output=True, text=True, env=env, timeout=120, cwd=str(root),
            )
            self.assertTrue(out.is_file(), proc.stderr)
            results = load(out)
            failed = sorted(k for k, v in results["checks"].items() if not v)
            self.assertIn("all_cases_not_longer", failed)
            self.assertTrue(results["checks"]["pin_matches"])
            self.assertEqual(proc.returncode, 1, (proc.stdout, proc.stderr, failed))


if __name__ == "__main__":
    unittest.main()
