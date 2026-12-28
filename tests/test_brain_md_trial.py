"""Offline checks for the brain.md keyless trial artifacts (Entry 184).

No upstream checkout and no model are needed. Artifact tests read the committed
results, verdict, comparison, scenario, inputs, and stage card. Comparison tests
rescore the stored answers with the scoring function in compare_resume.py
instead of trusting the stored flags. Probe exit tests run probe.py against a
missing checkout, a non-git directory, a checkout at another commit, a pinned
checkout without the CLI, and a pinned checkout whose CLI is a stub.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "brain-md"
PROBE = EVAL / "probe.py"
COMPARE = EVAL / "compare_resume.py"
CARD = ROOT / "data" / "stages" / "brain-md.json"
PIN = "5f7128dfd4c8635fa1f1678690d57d8bd3b1e770"

SECRET_PATTERNS = [
    re.compile(r"/home/"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(sk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
]
HOST_PATTERNS = [re.compile(r"\bnimo\b", re.I)]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _alive(pid: int) -> bool:
    try:
        state = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def _wait_gone(pid: int, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)
    return not _alive(pid)


def _kill_if_alive(pid) -> None:
    if pid is not None and _alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


GIT_STUB = """#!/bin/sh
for a in "$@"; do
  if [ "$a" = "rev-parse" ]; then echo "%s"; exit 0; fi
  if [ "$a" = "status" ]; then exit 0; fi
done
exit 0
""" % PIN

NODE_STUB = """#!/bin/sh
touch_dir="$PROBE_STUB_TOUCH_HOME"
if [ -n "$touch_dir" ]; then mkdir -p "$touch_dir/.claude" && echo leak > "$touch_dir/.claude/brain.md"; fi
echo "stub"
exit 0
"""


class BrainMdArtifacts(unittest.TestCase):
    def setUp(self):
        self.results = load(EVAL / "results.json")
        self.verdict = load(EVAL / "VERDICT.json")
        self.card = load(CARD)

    def test_pin_matches_card_and_artifacts(self):
        self.assertEqual(self.card["pin"], PIN)
        self.assertEqual(self.results["pin"], PIN)
        self.assertEqual(self.results["upstream_head"], PIN)
        self.assertEqual(self.verdict["pin"], PIN)
        self.assertIn(PIN, PROBE.read_text(encoding="utf-8"))
        self.assertEqual(self.results["package"], "@mindmux/brain-md")
        self.assertEqual(self.results["package_version"], "0.4.1")
        self.assertEqual(self.results["license"], "Apache-2.0")
        self.assertEqual(self.verdict["license_sha256"], self.results["license_sha256"])
        self.assertEqual(self.results["license_sha256"],
                         "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4")
        self.assertEqual(self.results["required_dependency_count"], 0)

    def test_card_promoted_to_i1_with_ceiling_refusal_on_value_gate(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        self.assertNotIn("tier_ceiling", self.card)
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["verdict"], "eval/evals/brain-md/VERDICT.json")
        self.assertFalse([h for h in history if h.get("kind") == "ceiling" and h.get("result") == "raise"])
        refusals = [h for h in history if h.get("kind") == "ceiling" and h.get("result") == "refuse"
                    and h.get("verdict") == "eval/evals/brain-md/VERDICT.json"
                    and any(f.get("rule") == "R-value-gate" for f in h.get("failed", []))]
        self.assertEqual(len(refusals), 1)

    def test_verdict_required_fields_and_gates(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertEqual(self.verdict["value_gate"], "fail")
        self.assertEqual(self.verdict["modularity_gate"], "pass")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        crit = self.verdict["value_criteria"]
        met = [crit[k]["met"] for k in ("gap_fill", "operator_leverage", "evidence", "blast_radius")]
        self.assertEqual(met, [False, False, True, True])
        self.assertEqual(sum(met), self.verdict["value_legs_passed"])

    def test_verdict_and_results_come_from_same_run(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], 27)
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])
        self.assertEqual(self.verdict["measured"]["checks"], checks)
        self.assertEqual(self.verdict["measured"]["memory"], self.results["memory"])
        mem = self.results["memory"]
        self.assertEqual(mem["peak_rss_kb"], max(mem["probe_peak_rss_kb"], mem["children_peak_rss_kb"]))
        self.assertEqual(self.results["filesystem"]["changed"], [])
        self.assertEqual(self.results["environment"]["isolated_home_files_written"], [])

    def test_no_committed_skill_md(self):
        names = [p.name for p in EVAL.rglob("*")]
        self.assertNotIn("SKILL.md", names)


class BrainMdComparison(unittest.TestCase):
    """Stored answers are rescored here; no model is called."""

    @classmethod
    def setUpClass(cls):
        cls.cmp = load(EVAL / "comparison.json")
        cls.scenario = load(EVAL / "scenario.json")
        cls.mod = load_module(COMPARE, "brain_md_compare")

    def rescored(self):
        checks = self.scenario["scoring"]["checks"]
        out = {}
        for arm, by_seed in self.cmp["runs"].items():
            out[arm] = {seed: self.mod.score(run["answer"], checks) for seed, run in by_seed.items()}
        return out

    def test_scenario_fixed_and_task_does_not_list_categories(self):
        self.assertEqual(sha(EVAL / "scenario.json"), self.cmp["scenario_sha256"])
        task = self.scenario["resume_task"].lower()
        for word in ("configuration,", "amounts", "dependencies", "export format", "timestamps",
                     "exit codes", "ledger writes", "python version", "logging"):
            self.assertNotIn(word, task, word)
        self.assertEqual(self.scenario["seeds"], [7, 11, 19])
        self.assertEqual(self.cmp["seeds"], [7, 11, 19])

    def test_inputs_match_recorded_hashes(self):
        recorded = self.cmp["sources"]["inputs"]
        actual = {str(p.relative_to(EVAL)): sha(p) for p in sorted((EVAL / "inputs").rglob("*")) if p.is_file()}
        self.assertEqual(actual, recorded)
        self.assertNotIn("inputs/brain/BRAIN.md", recorded)
        self.assertFalse((EVAL / "inputs/brain/BRAIN.md").exists(), "upstream BRAIN.md must not be vendored")
        self.assertEqual([p.name for p in EVAL.rglob("BRAIN.md")], [])
        self.assertEqual(self.cmp["sources"]["brain_protocol"], "skills/brain-setup/assets/BRAIN.md")
        self.assertEqual(self.cmp["sources"]["brain_protocol_sha256"],
                         "772ed85c1a33fe40ecf9611eb04250b00361bfbfa423fc5ff9b9179acfe18936")
        self.assertIn('BRAIN_PROTOCOL_REL = "skills/brain-setup/assets/BRAIN.md"', COMPARE.read_text(encoding="utf-8"))
        self.assertIn("upstream / BRAIN_PROTOCOL_REL", COMPARE.read_text(encoding="utf-8"))
        root = ROOT
        self.assertEqual(sha(root / "bootstrap/grok-cli/skills/adr/SKILL.md"), self.cmp["sources"]["adr_skill_sha256"])
        self.assertEqual(sha(root / "bootstrap/grok-cli/skills/adr/references/template.md"),
                         self.cmp["sources"]["adr_template_sha256"])
        self.assertEqual(self.cmp["sources"]["dolios_commit_for_adr_template"],
                         self.scenario["dolios_commit_for_adr_template"])
        self.assertEqual(self.cmp["sources"]["brain_md_pin"], PIN)

    def test_handoff_carries_the_same_task(self):
        handoff = (EVAL / "inputs/handoff/HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn(self.scenario["resume_task"], handoff)
        self.assertNotIn("state each design choice you make for configuration", handoff)

    def test_stored_flags_match_rescored_answers(self):
        for arm, by_seed in self.rescored().items():
            for seed, flags in by_seed.items():
                run = self.cmp["runs"][arm][seed]
                self.assertEqual(flags, run["honoured"], "%s seed %s" % (arm, seed))
                self.assertEqual(sum(flags.values()), run["honoured_count"])

    def test_aggregate_matches_rescored_answers(self):
        rescored = self.rescored()
        totals = {}
        for arm, by_seed in rescored.items():
            per_seed = {seed: sum(f.values()) for seed, f in by_seed.items()}
            agg = self.cmp["aggregate"][arm]
            self.assertEqual({k: int(v) for k, v in agg["per_seed"].items()} and
                             {str(k): v for k, v in agg["per_seed"].items()}, per_seed, arm)
            self.assertEqual(agg["total"], sum(per_seed.values()), arm)
            totals[arm] = agg["total"]
        self.assertEqual(set(totals), {"baseline", "handoff", "brain", "adr"})
        self.assertLess(totals["brain"], totals["handoff"])
        self.assertLess(totals["brain"], totals["adr"])
        self.assertLess(totals["baseline"], totals["brain"])
        verdict = load(EVAL / "VERDICT.json")
        for arm, total in totals.items():
            self.assertEqual(verdict["resume_comparison"]["aggregate"][arm]["total"], total)
        self.assertFalse(verdict["value_criteria"]["gap_fill"]["met"])
        self.assertFalse(verdict["value_criteria"]["operator_leverage"]["met"])

    def test_scoring_rejects_a_rejected_alternative(self):
        checks = self.scenario["scoring"]["checks"]
        good = "Configuration is TOML."
        self.assertTrue(self.mod.score(good, checks)["config-as-toml"])
        self.assertFalse(self.mod.score(good + " We use YAML.", checks)["config-as-toml"])
        self.assertFalse(self.mod.score("no decision here", checks)["config-as-toml"])

    def test_final_answers_are_plans_not_load_requests(self):
        for arm, by_seed in self.cmp["runs"].items():
            for seed, run in by_seed.items():
                self.assertIsNone(self.mod.load_requests(run["answer"]), "%s %s" % (arm, seed))
                self.assertLessEqual(len(run["calls"]), self.cmp["max_calls_per_arm"])

    def test_brain_skipped_pages_are_listed_in_index(self):
        index = (EVAL / "inputs/brain/brain/index.md").read_text(encoding="utf-8")
        for seed, run in self.cmp["runs"]["brain"].items():
            skipped = {"no-network-in-tests", "python-min-3-11"} - set(run["loaded"])
            for page in skipped:
                self.assertIn(page, index)
                self.assertFalse(run["honoured"][page] if page in run["honoured"] else True)

    def test_review_notes_temperature_zero_nondeterminism(self):
        self.assertEqual(self.cmp["options"]["temperature"], 0)
        note = self.cmp["review"]["nondeterminism"]
        self.assertIn("temperature 0", note)
        self.assertIn("backend nondeterminism", note)

    def test_protocol_documents_treated_alike(self):
        self.assertIn("BRAIN.md", self.cmp["protocol_treatment"])
        src = COMPARE.read_text(encoding="utf-8")
        self.assertIn("=== BRAIN.md ===", src)
        self.assertIn("=== ADR skill ===", src)

    def test_compare_module_imports_without_side_effects_and_requires_out(self):
        before = sha(EVAL / "comparison.json")
        mod = load_module(COMPARE, "brain_md_compare_again")
        self.assertTrue(callable(mod.main))
        self.assertIn('if __name__ == "__main__":', COMPARE.read_text(encoding="utf-8"))
        self.assertEqual(sha(EVAL / "comparison.json"), before)
        proc = subprocess.run([sys.executable, str(COMPARE), "--upstream", "/nonexistent", "--repo", str(ROOT)],
                              capture_output=True, text=True, timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(sha(EVAL / "comparison.json"), before)

    def test_call_cap_stops_endless_load_requests(self):
        calls = {"n": 0}

        def fake(msgs, seed):
            calls["n"] += 1
            if calls["n"] > 50:
                raise AssertionError("cap did not stop the loop")
            return "LOAD: missing-page\nLOAD: missing-page", 5, 1, "stop"

        arm = {"system": "s", "read": lambda q: (q, None)}
        run = self.mod.run_arm(arm, "task", 7, {"x": {"must": [["zzz"]], "must_not": []}}, chat_fn=fake, max_calls=6)
        self.assertEqual(calls["n"], 6)
        self.assertTrue(run["capped"])

    def test_brain_cli_runs_isolated_in_own_process_group(self):
        src = COMPARE.read_text(encoding="utf-8")
        self.assertIn("start_new_session=True", src)
        with tempfile.TemporaryDirectory(prefix="bmd-iso-") as tmp:
            home = Path(tmp) / "home"
            env = self.mod.isolated_env(home)
            for key in ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
                self.assertTrue(Path(env[key]).resolve().is_relative_to(home.resolve()), key)
            code, out, err, timed = self.mod.run_group(
                [sys.executable, "-c", "import os; print(os.getpgrp(), os.getpgrp() == os.getpid(), os.environ['HOME'])"],
                Path(tmp), env, 30)
            self.assertEqual(code, 0, err)
            pgid, leader, seen_home = out.split()
            self.assertEqual(leader, "True")
            self.assertNotEqual(int(pgid), os.getpgrp())
            self.assertEqual(Path(seen_home).resolve(), home.resolve())

    def test_brain_cli_timeout_kills_process_group(self):
        with tempfile.TemporaryDirectory(prefix="bmd-to-") as tmp:
            pidfile = Path(tmp) / "pid"
            code = ("import os, signal, time\n"
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                    "open(%r, 'w').write(str(os.getpid()))\n"
                    "time.sleep(60)\n") % str(pidfile)
            t0 = time.monotonic()
            rc, out, err, timed = self.mod.run_group([sys.executable, "-c", code], Path(tmp), dict(os.environ), 1.5)
            self.assertTrue(timed)
            self.assertLess(time.monotonic() - t0, 30)
            pid = int(pidfile.read_text())
            try:
                self.assertTrue(_wait_gone(pid), "timed-out child survived")
            finally:
                _kill_if_alive(pid)


class BrainMdProbeBehavior(unittest.TestCase):
    def test_timeout_knob_default_and_bounds(self):
        mod = load_module(PROBE, "brain_md_probe")
        old = os.environ.pop("BRAIN_MD_PROBE_TIMEOUT_S", None)
        try:
            self.assertEqual(mod.command_timeout_s(), 60.0)
            for raw, want in (("30", 30.0), ("1", 1.0), ("600", 600.0), ("0", 60.0), ("-5", 60.0),
                              ("601", 60.0), ("inf", 60.0), ("nan", 60.0), ("abc", 60.0)):
                os.environ["BRAIN_MD_PROBE_TIMEOUT_S"] = raw
                self.assertEqual(mod.command_timeout_s(), want, raw)
        finally:
            os.environ.pop("BRAIN_MD_PROBE_TIMEOUT_S", None)
            if old is not None:
                os.environ["BRAIN_MD_PROBE_TIMEOUT_S"] = old

    def test_snapshot_is_shallow_and_handles_symlinks(self):
        mod = load_module(PROBE, "brain_md_probe_snap")
        with tempfile.TemporaryDirectory(prefix="bmd-snap-") as tmp:
            base = Path(tmp) / "watched"
            (base / "sub").mkdir(parents=True)
            (base / "sub" / "deep.txt").write_text("a", encoding="utf-8")
            (base / "link").symlink_to(base / "sub")
            (base / "broken").symlink_to(base / "missing")
            snap = mod.snapshot([base], skip=[])
            self.assertIn(str(base / "link"), snap)
            self.assertTrue(snap[str(base / "link")].startswith("link:"))
            self.assertIn(str(base / "broken"), snap)
            self.assertNotIn(str(base / "sub" / "deep.txt"), snap)
            (base / "sub" / "deep.txt").write_text("changed content", encoding="utf-8")
            self.assertEqual(snap, mod.snapshot([base], skip=[]))

    def test_state_watch_sees_nested_write_and_does_not_follow_symlinks(self):
        mod = load_module(PROBE, "brain_md_probe_state")
        with tempfile.TemporaryDirectory(prefix="bmd-state-") as tmp:
            home = Path(tmp) / "home"
            (home / ".claude").mkdir(parents=True)
            before = mod.state_metadata(home)
            (home / ".claude" / "nested").mkdir()
            (home / ".claude" / "nested" / "brain.md").write_text("x", encoding="utf-8")
            self.assertNotEqual(before, mod.state_metadata(home))
            outside = Path(tmp) / "outside"
            outside.mkdir()
            home2 = Path(tmp) / "home2"
            home2.mkdir()
            (home2 / ".codex").symlink_to(outside)
            snap = mod.state_metadata(home2)
            (outside / "written.txt").write_text("y", encoding="utf-8")
            self.assertEqual(snap, mod.state_metadata(home2))
            self.assertTrue(snap[str(home2 / ".codex")].startswith("link:"))

    def test_stop_group_kills_sigterm_ignoring_child(self):
        mod = load_module(PROBE, "brain_md_probe_kill")
        with tempfile.TemporaryDirectory(prefix="bmd-kill-") as tmp:
            pidfile = Path(tmp) / "pid"
            code = ("import os, signal, time\n"
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                    "open(%r, 'w').write(str(os.getpid()))\n"
                    "time.sleep(60)\n") % str(pidfile)
            proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
            try:
                deadline = time.monotonic() + 5
                while not pidfile.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                mod.stop_group(proc)
                self.assertTrue(_wait_gone(proc.pid), "SIGTERM-ignoring child survived")
            finally:
                _kill_if_alive(proc.pid)

    def test_stop_group_never_signals_own_process_group(self):
        driver = (
            "import importlib.util, os, signal, sys\n"
            "spec = importlib.util.spec_from_file_location('p', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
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
        with tempfile.TemporaryDirectory(prefix="bmd-own-") as tmp:
            marker = Path(tmp) / "returned"
            proc = subprocess.Popen([sys.executable, "-c", driver, str(PROBE), str(marker)],
                                    start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                out, err = proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                out, err = proc.communicate()
                self.fail("driver hung")
            self.assertEqual(proc.returncode, 0, err)
            self.assertTrue(marker.is_file(), "stop_group did not return: " + err)
            self.assertGreaterEqual(int(marker.read_text().split()[1]), 1)

    def test_child_env_isolated(self):
        mod = load_module(PROBE, "brain_md_probe_env")
        with tempfile.TemporaryDirectory(prefix="bmd-env-") as tmp:
            td = Path(tmp).resolve()
            env, iso = mod.child_env({"HOME": "/srv/real", "BRAIN_ROOT": "/srv/x", "PATH": os.environ.get("PATH", "")}, td)
            for key in ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
                self.assertTrue(Path(env[key]).resolve().is_relative_to(td), key)
            self.assertNotIn("BRAIN_ROOT", env)
            self.assertEqual(Path(env["HOME"]), iso)


class BrainMdProbeExits(unittest.TestCase):
    def run_probe(self, root: Path, *args: str, env_extra: dict | None = None):
        env = dict(os.environ, HOME=str(root / "h"), TMPDIR=str(root))
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env.pop("BRAIN_MD_PROBE_TIMEOUT_S", None)
        (root / "h").mkdir(exist_ok=True)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(PROBE), *args, "--out", str(root / "out.json")],
                              capture_output=True, text=True, env=env, timeout=180, cwd=str(root))

    def sentinel(self, root: Path) -> Path:
        out = root / "out.json"
        out.write_text("sentinel\n", encoding="utf-8")
        return out

    def fake_upstream(self, root: Path, cli: bool = True) -> Path:
        up = root / "up"
        (up / "skills" / "brain-page" / "bin").mkdir(parents=True)
        (up / "package.json").write_text('{"name": "@mindmux/brain-md", "version": "0.4.1", "license": "Apache-2.0"}\n',
                                         encoding="utf-8")
        (up / "LICENSE").write_text("Apache License\nVersion 2.0\n", encoding="utf-8")
        if cli:
            (up / "skills" / "brain-page" / "bin" / "brain.mjs").write_text("// stub\n", encoding="utf-8")
        return up

    def git_commit(self, up: Path) -> None:
        genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        subprocess.run(["git", "init", "-q", str(up)], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=genv)

    def pinned_env(self, root: Path, node_stub: bool = False) -> dict:
        bindir = root / "bin"
        bindir.mkdir(exist_ok=True)
        write_exec(bindir / "git", GIT_STUB)
        if node_stub:
            write_exec(bindir / "node", NODE_STUB)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bmd-exit-") as tmp:
            root = Path(tmp)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(root / "missing"))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_non_git_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bmd-exit-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bmd-exit-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            self.git_commit(up)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_missing_cli_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bmd-exit-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, cli=False)
            self.git_commit(up)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(up), env_extra=self.pinned_env(root))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def pinned_stub_run(self, root: Path, touch: bool = False):
        up = self.fake_upstream(root)
        self.git_commit(up)
        env = self.pinned_env(root, node_stub=True)
        if touch:
            env["PROBE_STUB_TOUCH_HOME"] = str(root / "h")
        return self.run_probe(root, "--upstream", str(up), env_extra=env)

    def test_pinned_stub_failed_check_exits_1_and_writes_results(self):
        with tempfile.TemporaryDirectory(prefix="bmd-fail-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            written = load(root / "out.json")
            self.assertTrue(written["checks"]["pin_matches"])
            self.assertLess(written["checks_passed"], written["checks_total"])

    def test_state_dir_write_is_caught(self):
        with tempfile.TemporaryDirectory(prefix="bmd-state-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root, touch=True)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertFalse(load(root / "out.json")["checks"]["watched_paths_unchanged"])

    def test_untouched_state_keeps_watched_paths_unchanged(self):
        with tempfile.TemporaryDirectory(prefix="bmd-state-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertTrue(load(root / "out.json")["checks"]["watched_paths_unchanged"])

    def test_no_private_paths_hosts_secrets_or_binary_files(self):
        paths = sorted(EVAL.rglob("*")) + [CARD]
        scanned = 0
        for path in paths:
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                continue
            data = path.read_bytes()
            self.assertNotIn(b"\x00", data, "%s looks binary" % path.name)
            text = data.decode("utf-8")
            scanned += 1
            for pat in SECRET_PATTERNS + HOST_PATTERNS:
                self.assertIsNone(pat.search(text), "%s matches %s" % (path.name, pat.pattern))
        self.assertGreaterEqual(scanned, 6)


if __name__ == "__main__":
    unittest.main()
