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


def _load_probe_for_snapshot_test():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tameru_probe_snapshot_test", PROBE)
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


class TameruSnapshotIsShallow(unittest.TestCase):
    """The watched HOME/cwd snapshot must not recurse into or read file contents."""

    def test_home_snapshot_is_shallow_and_never_reads_contents(self):
        # Fail: the snapshot recurses through the real HOME and reads files into
        # memory, which can exhaust host memory on a HOME with a very large file.
        # Recover: HOME, repo root, and cwd are listed one level deep, metadata only.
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
            snap = mod.snapshot([base], [base])
            elapsed = time.monotonic() - t0
            after_rss = _rss_kb_snapshot_test()
            self.assertLess(elapsed, 5, "snapshot took %.2f s next to an 8 GiB sparse file" % elapsed)
            self.assertLess(after_rss - before_rss, 512 * 1024, "snapshot memory grew like a content read")
            self.assertEqual(sorted(snap), [str(base)])
            (base / "deep" / "deeper" / "another.txt").write_text("y", encoding="utf-8")
            self.assertEqual(mod.snapshot([base], [base]), snap, "nested change altered a shallow snapshot")
            (base / "new.txt").write_text("z", encoding="utf-8")
            self.assertNotEqual(mod.snapshot([base], [base]), snap, "new top-level file was not detected")
            # Without the shallow list the tool state dir is walked recursively, still metadata only.
            deep_before = mod.snapshot([base])
            (base / "deep" / "deeper" / "third.txt").write_text("w", encoding="utf-8")
            self.assertNotEqual(mod.snapshot([base]), deep_before)
            missing = Path(tmp) / "absent-state"
            self.assertEqual(mod.snapshot([missing], [missing])[str(missing)], "absent")

        src = PROBE.read_text(encoding="utf-8")
        snap_src = src[src.index("def _entry_kind("):src.index("\ndef ", src.index("def snapshot(") + 1)]
        self.assertNotIn("read_bytes", snap_src)
        self.assertNotIn("rglob", snap_src)



    def test_state_dir_walk_does_not_follow_symlinks(self):
        # Fail: the tool state dir walk uses followlinks=True, so a symlink inside
        # the state dir leads the walk into an unrelated tree (possibly huge).
        # Recover: symlinks are recorded by target and never descended into.
        mod = _load_probe_for_snapshot_test()
        with tempfile.TemporaryDirectory(prefix="snap-link-") as tmp:
            root = Path(tmp)
            state = root / "state"
            (state / "sub").mkdir(parents=True)
            outside = root / "outside"
            (outside / "inner").mkdir(parents=True)
            (outside / "inner" / "a.txt").write_text("a", encoding="utf-8")
            (state / "sub" / "link_dir").symlink_to(outside)
            (state / "broken").symlink_to(root / "missing")
            before = mod.snapshot([state])
            (outside / "inner" / "b.txt").write_text("b", encoding="utf-8")
            (outside / "c.txt").write_text("c", encoding="utf-8")
            self.assertEqual(mod.snapshot([state]), before,
                             "state dir walk followed a symlink into another tree")
            (state / "sub" / "own.txt").write_text("own", encoding="utf-8")
            self.assertNotEqual(mod.snapshot([state]), before, "write inside the state dir was not detected")

if __name__ == "__main__":
    unittest.main()
