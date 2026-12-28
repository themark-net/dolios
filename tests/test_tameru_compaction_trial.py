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


if __name__ == "__main__":
    unittest.main()
