"""Offline checks for the headroom compress trial artifacts.

No network or model is needed. The artifact tests read the committed
results, verdict, shared fixtures, and stage card. The refusal tests run
eval/evals/headroom/probe.py in a subprocess against a missing checkout and
against a git checkout whose HEAD is not the pin, and check that it exits 2
without writing its output file.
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
EVAL = ROOT / "eval" / "evals" / "headroom"
PROBE = EVAL / "probe.py"
PIN = "28b03933cebde35596cd806410e61ea5d577f54a"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class HeadroomTrialArtifacts(unittest.TestCase):
    def setUp(self):
        self.results = load(EVAL / "results.json")
        self.verdict = load(EVAL / "VERDICT.json")
        self.card = load(ROOT / "data" / "stages" / "headroom.json")

    def test_pin_matches_card_and_artifacts(self):
        self.assertEqual(self.card["pin"], PIN)
        self.assertEqual(self.results["pin"], PIN)
        self.assertEqual(self.results["upstream_head"], PIN)
        self.assertEqual(self.verdict["pin"], PIN)
        self.assertEqual(self.verdict["upstream_head"], PIN)

    def test_card_stage_and_ceiling(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        self.assertEqual(self.card["tier_ceiling"], "I3")
        history = self.card.get("promotion_history", [])
        self.assertTrue(any(h.get("from") == "I0" and h.get("to") == "I1" for h in history))
        self.assertNotIn("Catalog-only at I0", self.card["uses"])
        self.assertNotIn("pending", self.card["next_gate"].lower())

    def test_verdict_required_fields(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertIn(self.verdict["value_gate"], ("pass", "fail"))
        self.assertIn(self.verdict["modularity_gate"], ("pass", "fail"))
        self.assertIn(self.verdict["proposed_stage"], ("I0", "I1", "I2", "I3", "I4"))
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "compress_trial_checks")
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])

    def test_fixture_hashes_match_results(self):
        for case in self.results["cases"]:
            self.assertTrue(case["fixture"].startswith("eval/evals/tameru-compaction-system/fixtures/"))
            path = ROOT / case["fixture"]
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(digest, case["fixture_sha256"], case["name"])

    def test_check_counts_agree(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], self.results["checks_total"])

    def test_outputs_not_longer_than_inputs(self):
        for case in self.results["cases"]:
            self.assertLessEqual(case["output"]["chars"], case["input"]["chars"], case["name"])
            self.assertGreaterEqual(case["evidence_kept"], 0)
            self.assertLessEqual(case["evidence_kept"], case["evidence_total"])

    def test_memory_backend_left_no_writes(self):
        self.assertEqual(self.results["environment"]["HEADROOM_CCR_BACKEND"], "memory")
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        self.assertGreater(fp["venv_bytes"], 0)
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["venv_over_i2_copy_bar"], fp["venv_bytes"] > fp["i2_copy_bar_bytes"])
        self.assertEqual(self.verdict["measured"]["install_footprint"]["venv_bytes"], fp["venv_bytes"])

    def test_verdict_cases_match_results(self):
        by_name = {c["name"]: c for c in self.results["cases"]}
        for c in self.verdict["measured"]["cases"]:
            r = by_name[c["name"]]
            for key in ("char_ratio", "evidence_kept", "evidence_total", "output", "input"):
                self.assertEqual(c[key], r[key], (c["name"], key))


@unittest.skipUnless(shutil.which("git"), "git is required")
class HeadroomProbeRefusesWrongPin(unittest.TestCase):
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
            (up / "headroom").mkdir(parents=True)
            (up / "headroom" / "compress.py").write_text("# not the pin\n", encoding="utf-8")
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
            # Assert the pin refusal itself: a missing headroom import also exits 2.
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assertNotIn("headroom import failed", proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")


# Driver that runs probe.py in this interpreter with the pin check answered
# by a stubbed "git rev-parse" and a stub headroom that makes every tool
# result longer than its input, so checks fail without the headroom package.
HEADROOM_FAILING_DRIVER = r"""
import importlib.util, subprocess, sys, types
probe_path, up, out, pin = sys.argv[1:5]
real_run = subprocess.run
def fake_run(cmd, *a, **kw):
    if isinstance(cmd, list) and cmd[:1] == ["git"] and "rev-parse" in cmd:
        return subprocess.CompletedProcess(cmd, 0, pin + "\n", "")
    return real_run(cmd, *a, **kw)
subprocess.run = fake_run
mod = types.ModuleType("headroom")
class Result:
    def __init__(self, msgs):
        self.messages = [dict(m) for m in msgs]
        for m in self.messages:
            if m.get("role") == "tool" and isinstance(m.get("content"), str):
                m["content"] = m["content"] + " PADDING" * 3
        self.tokens_before = 10
        self.tokens_after = 10
        self.tokens_saved = 0
        self.compression_ratio = 0.0
        self.transforms_applied = []
mod.compress = lambda msgs, **kw: Result(msgs)
sys.modules["headroom"] = mod
spec = importlib.util.spec_from_file_location("headroom_probe_under_test", probe_path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
sys.argv = [probe_path, "--upstream", up, "--out", out]
raise SystemExit(probe.main())
"""


class HeadroomProbeFailsClosedOnFailedCheck(unittest.TestCase):
    """probe.py exits 1 (not 0) when the pin matches but a check fails.

    Fail: a failed check is reported with exit 0, so an automated rerun
    treats a failed trial as a pass.
    """

    def test_failed_check_exits_1_and_writes_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            up = root / "src"
            (up / "headroom").mkdir(parents=True)
            (up / "headroom" / "compress.py").write_text("# stub\n", encoding="utf-8")
            (up / "LICENSE").write_text("Apache License\n", encoding="utf-8")
            home = root / "home"
            home.mkdir()
            driver = root / "driver.py"
            driver.write_text(HEADROOM_FAILING_DRIVER, encoding="utf-8")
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
    spec = importlib.util.spec_from_file_location("headroom_probe_snapshot_test", PROBE)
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


class HeadroomSnapshotIsShallow(unittest.TestCase):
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

    def test_home_listing_is_top_level_only(self):
        mod = _load_probe_for_snapshot_test()
        with tempfile.TemporaryDirectory(prefix="snap-") as tmp:
            base = Path(tmp) / "home"
            (base / "deep").mkdir(parents=True)
            (base / "deep" / "nested.txt").write_text("x", encoding="utf-8")
            (base / "top.txt").write_text("a", encoding="utf-8")
            (base / "broken").symlink_to(base / "missing")
            self.assertEqual(mod.listing(base), ["broken", "deep", "top.txt"])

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
