"""Offline checks for the book-to-skill keyless trial artifacts (Entry 192).

No upstream checkout is needed. The artifact tests read the committed results,
verdict, probe, and stage card. The probe exit tests run
eval/evals/book-to-skill/probe.py as a subprocess against a missing checkout, a
directory that is not a git checkout, a git checkout at another commit, a
pinned-looking checkout without the extractor, and a pinned-looking checkout
whose extractor is a stub, so refusals and a failed check can be produced
without the real tool.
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
EVAL = ROOT / "eval" / "evals" / "book-to-skill"
PROBE = EVAL / "probe.py"
CARD = ROOT / "data" / "stages" / "book-to-skill.json"
PIN = "e7bb659d3261491c8b28793dcb9102fa64a46c22"

SECRET_PATTERNS = [
    re.compile(r"/home/"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(sk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
]
HOST_PATTERNS = [re.compile(r"\bnimo\b", re.I)]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_probe():
    spec = importlib.util.spec_from_file_location("book_to_skill_probe", PROBE)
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


def _rss_kb() -> int:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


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

# A stub extractor: answers --check, rejects missing and .xyz inputs, and
# otherwise writes a fixed text and metadata. PROBE_STUB_TOUCH_TMPDIR, when set,
# makes it create book_skill_work-stub under the caller's TMPDIR.
STUB_MAIN = '''
import json, os, sys
args = sys.argv[1:]
work = os.environ.get("BOOK_SKILL_WORKDIR")
touch = os.environ.get("PROBE_STUB_TOUCH_TMPDIR")
if touch:
    d = os.path.join(touch, "book_skill_work-stub")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "full_text.txt"), "w").write("leak")
if "--check" in args:
    print("dependency check")
    sys.exit(0)
target = args[0]
if not os.path.exists(target):
    print("File not found", file=sys.stderr)
    sys.exit(1)
if target.endswith(".xyz"):
    print("Unsupported format", file=sys.stderr)
    sys.exit(1)
os.makedirs(work, exist_ok=True)
open(os.path.join(work, "full_text.txt"), "w").write("stub output")
json.dump({"chapters_detected": 0, "sources": []}, open(os.path.join(work, "metadata.json"), "w"))
'''


class BookToSkillTrialArtifacts(unittest.TestCase):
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
        self.assertEqual(self.results["package"], "book-to-skill")
        self.assertEqual(self.results["package_version"], "1.4.0")
        self.assertEqual(self.results["license"], "MIT")
        self.assertEqual(self.verdict["license_expression"], "MIT")
        self.assertEqual(self.verdict["license_sha256"], self.results["license_sha256"])
        self.assertEqual(self.results["license_sha256"],
                         "be9b04bccfb4bdab63de13663307c229c0aa5ca69b692e9c351ff7053da9faca")
        self.assertEqual(self.verdict["pyproject_sha256"], self.results["pyproject_sha256"])
        self.assertEqual(self.results["required_dependency_count"], 0)
        self.assertEqual(self.results["required_dependencies"], [])

    def test_card_promoted_to_i1_with_ceiling_refusal_on_value_gate(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        self.assertNotIn("tier_ceiling", self.card)
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["by"], "rules")
        self.assertEqual(moves[0]["verdict"], "eval/evals/book-to-skill/VERDICT.json")
        self.assertFalse([h for h in history if h.get("kind") == "ceiling" and h.get("result") == "raise"])
        refusals = [h for h in history if h.get("kind") == "ceiling" and h.get("result") == "refuse"
                    and h.get("verdict") == "eval/evals/book-to-skill/VERDICT.json"
                    and any(f.get("rule") == "R-value-gate" and f.get("detail") == "value_gate fail"
                            for f in h.get("failed", []))]
        self.assertEqual(len(refusals), 1, "card lacks the R-value-gate ceiling refusal for this verdict")
        self.assertEqual(refusals[0]["by"], "rules")
        self.assertIn("probe:eval/evals/book-to-skill/results.json", self.card["evidence"])
        self.assertIn("probe:eval/evals/book-to-skill/probe.py", self.card["evidence"])

    def test_verdict_required_fields_and_gates(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertEqual(self.verdict["value_gate"], "fail")
        self.assertEqual(self.verdict["modularity_gate"], "pass")
        for leg in ("local_code_needed", "bounded_surface", "isolatable", "reversible"):
            self.assertEqual(self.verdict["modularity_legs"][leg], "pass")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "book_to_skill_extractor_trial_checks")
        crit = self.verdict["value_criteria"]
        met = [crit[k]["met"] for k in ("gap_fill", "operator_leverage", "evidence", "blast_radius")]
        self.assertEqual(met, [False, False, True, True])
        self.assertEqual(sum(1 for m in met if m), self.verdict["value_legs_passed"])
        self.assertEqual(self.verdict["value_legs_passed"], 2)

    def test_verdict_and_results_come_from_same_run(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], 20)
        self.assertTrue(all(checks.values()))
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])
        measured = self.verdict["measured"]
        self.assertEqual(measured["checks"], checks)
        self.assertEqual(measured["runs"], self.results["runs"])
        self.assertEqual(measured["memory"], self.results["memory"])
        self.assertEqual(measured["install_footprint"], self.results["install_footprint"])
        mem = self.results["memory"]
        self.assertEqual(mem["peak_rss_kb"], max(mem["probe_peak_rss_kb"], mem["children_peak_rss_kb"]))
        self.assertGreater(mem["peak_rss_kb"], 0)
        self.assertEqual(self.results["filesystem"]["changed"], [])
        self.assertEqual(self.results["environment"]["isolated_home_files_written"], [])

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["runtime_over_50mb_bar"], fp["extractor_package_bytes"] > fp["i2_copy_bar_bytes"])
        self.assertFalse(fp["runtime_over_50mb_bar"])

    def test_extraction_behavior_recorded(self):
        runs = self.results["runs"]
        self.assertEqual(runs["markdown"]["chapters_detected"], 3)
        self.assertEqual(runs["text"]["chapters_detected"], 2)
        self.assertEqual(runs["html"]["chapters_detected"], 2)
        self.assertEqual(runs["rtf"]["chapters_detected"], 1)
        self.assertEqual(runs["pdf"]["chapters_detected"], 2)
        self.assertEqual(runs["pdf"]["sources"][0]["extraction_method"], "pdftotext")
        self.assertEqual(sorted(s["filename"] for s in runs["folder"]["sources"]), ["a.txt", "b.html", "c.rtf"])
        self.assertEqual(self.results["errors"]["missing_input_exit"], 1)
        self.assertEqual(self.results["errors"]["unsupported_format_exit"], 1)

class BookToSkillComparison(unittest.TestCase):
    """Recorded local-model comparison. These tests only read files; no model is called."""

    def setUp(self):
        self.cmp = load(EVAL / "comparison.json")
        self.results = load(EVAL / "results.json")
        self.verdict = load(EVAL / "VERDICT.json")

    def test_questions_fixed_and_hashed(self):
        import hashlib
        q = self.cmp["questions"]
        self.assertEqual(len(q["questions"]), 10)
        self.assertEqual(len({x["id"] for x in q["questions"]}), 10)
        self.assertTrue(self.cmp["questions_fixed_before_runs"])
        raw = (EVAL / "questions.json").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), self.cmp["questions_sha256"])
        self.assertEqual(json.loads(raw), q)

    def test_model_is_local_default_with_fixed_options(self):
        self.assertEqual(self.cmp["model"], "qwen3.6:35b-32k")
        opts = self.cmp["model_options"]
        self.assertIs(opts["think"], False)
        self.assertEqual(opts["temperature"], 0)
        self.assertEqual(opts["seed"], 7)
        self.assertEqual(self.cmp["hosted_models"], "none")
        self.assertEqual(self.cmp["verdict_basis"], "reference")
        for depth in ("reference", "study_secondary"):
            d = self.cmp[depth]["distillation"]
            self.assertTrue(d["completed"], depth)
            self.assertTrue(d["skill_matches_compared_skill"], depth)
        self.assertIn("DEPTH=reference", self.cmp["reference"]["distillation"]["instructions"])
        self.assertIn("DEPTH=study", self.cmp["study_secondary"]["distillation"]["instructions"])

    def check_depth(self, depth):
        import statistics
        block = self.cmp[depth]
        for arm in ("paste", "skill"):
            rows = block["arms"][arm]["rows"]
            summ = block["arms"][arm]["summary"]
            self.assertEqual(len(rows), 10)
            self.assertEqual(summ["correct_auto"], sum(1 for r in rows if r["correct"]))
            self.assertEqual(summ["prompt_tokens_summed_total"], sum(r["prompt_tokens_summed"] for r in rows))
            self.assertEqual(summ["final_call_prompt_tokens_total"], sum(r["final_call_prompt_tokens"] for r in rows))
            self.assertEqual(summ["prompt_tokens_summed_median"],
                             statistics.median(r["prompt_tokens_summed"] for r in rows))
            self.assertEqual(summ["final_call_prompt_tokens_median"],
                             statistics.median(r["final_call_prompt_tokens"] for r in rows))
            for r in rows:
                self.assertLessEqual(r["final_call_prompt_tokens"], r["prompt_tokens_summed"])
        return block["arms"]["paste"]["summary"], block["arms"]["skill"]["summary"]

    def test_reference_depth_scores_and_tokens(self):
        p, s = self.check_depth("reference")
        self.assertEqual(p["correct_auto"], 10)
        self.assertEqual(s["correct_auto"], 6)
        self.assertEqual(s["correct_reviewed"], 7)
        self.assertLess(s["correct_reviewed"], p["correct_auto"])
        self.assertEqual(s["prompt_tokens_summed_total"], 57074)
        self.assertEqual(s["final_call_prompt_tokens_total"], 32609)
        self.assertEqual(p["prompt_tokens_summed_total"], 49012)

    def test_study_depth_kept_as_secondary(self):
        p, s = self.check_depth("study_secondary")
        self.assertEqual(s["correct_auto"], 6)
        self.assertEqual(s["correct_reviewed"], 8)
        self.assertEqual(s["prompt_tokens_summed_total"], 45132)
        self.assertEqual(s["prompt_tokens_summed_median"], 5999.0)

    def test_results_and_verdict_match_reference_comparison(self):
        ref = self.cmp["reference"]["arms"]
        for rec in (self.results["skill_comparison"], self.verdict["skill_comparison"]):
            self.assertEqual(rec["verdict_basis"], "reference")
            self.assertEqual(rec["median_definition"], self.cmp["median_definition"])
            for arm in ("paste", "skill"):
                for key, value in rec["reference"][arm].items():
                    self.assertEqual(value, ref[arm]["summary"][key], (arm, key))
        for blob in (self.verdict, self.results, self.cmp):
            self.assertNotIn("6,009", json.dumps(blob, ensure_ascii=False))

    def test_scope_note_recorded(self):
        self.assertIn("3018", self.cmp["scope_note"])
        self.assertIn("does not test the upstream claim", self.cmp["scope_note"])
        self.assertEqual(self.verdict["scope_note"], self.cmp["scope_note"])
        self.assertIn("does not test the upstream claim", self.verdict["value_criteria"]["gap_fill"]["note"])

    def test_routing_misses_recorded(self):
        misses = {m["id"]: m for m in self.cmp["reference"]["miss_analysis"]}
        rows = {r["id"]: r for r in self.cmp["reference"]["arms"]["skill"]["rows"]}
        for qid in ("q02", "q03", "q05"):
            self.assertEqual(misses[qid]["chapters_loaded"], ["ch01"])
            self.assertTrue(misses[qid]["classification"].startswith("routing miss"), qid)
            self.assertEqual(rows[qid]["chapters_loaded"], ["ch01"])
            self.assertFalse(rows[qid]["correct"])

    def test_skill_arm_loads_chapters_on_demand(self):
        for depth in ("reference", "study_secondary"):
            rows = self.cmp[depth]["arms"]["skill"]["rows"]
            self.assertTrue(any(r["chapters_loaded"] for r in rows))
            for r in rows:
                self.assertLessEqual(len(r["chapters_loaded"]), 2)
                self.assertEqual(r["model_calls"], len(r["calls"]))
                self.assertEqual(r["prompt_tokens_summed"], sum(c["prompt_tokens"] for c in r["calls"]))
                self.assertEqual(r["final_call_prompt_tokens"], r["calls"][-1]["prompt_tokens"])

    def test_recorded_skill_files_match_hashes(self):
        import hashlib
        for depth, base in (("reference", EVAL / "skill"), ("study_secondary", EVAL / "skill-study")):
            files = self.cmp[depth]["distillation"]["skill_files"]
            self.assertIn("SKILL.md", files)
            self.assertEqual(len([k for k in files if k.startswith("chapters/")]), 3)
            for rel, info in files.items():
                data = (base / rel).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), info["sha256"], (depth, rel))
                self.assertEqual(len(data), info["bytes"], (depth, rel))

    def test_gap_fill_false_when_skill_arm_does_not_beat_paste(self):
        crit = self.verdict["value_criteria"]
        s = self.cmp["reference"]["arms"]["skill"]["summary"]
        p = self.cmp["reference"]["arms"]["paste"]["summary"]
        if s["correct_reviewed"] < p["correct_auto"]:
            self.assertFalse(crit["gap_fill"]["met"])
            self.assertFalse(crit["operator_leverage"]["met"])
            self.assertEqual(self.verdict["value_gate"], "fail")

    def test_scripts_refuse_changed_sources_without_calling_model(self):
        recorded = load(EVAL / "recorded-sources.json")["sources"]
        self.assertEqual({s_["filename"]: s_["sha256"] for s_ in recorded},
                         {s_["filename"]: s_["sha256"] for s_ in self.cmp["sources"]})
        self.assertTrue(all(s_["matches_recorded"] for s_ in self.cmp["sources"]))
        with tempfile.TemporaryDirectory(prefix="bts-src-") as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            for s_ in recorded:
                (root / "docs" / s_["filename"]).write_text("changed\n", encoding="utf-8")
            (root / "questions.json").write_bytes((EVAL / "questions.json").read_bytes())
            for script in ("compare_arms.py", "distill_skill.py"):
                proc = subprocess.run([sys.executable, str(EVAL / script), str(root), "--depth", "reference"],
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 2, script + proc.stdout + proc.stderr)
                self.assertIn("do not match the recorded sha256", proc.stderr)
            self.assertFalse((root / "compare-reference.json").exists())
            self.assertFalse((root / "skills-reference").exists())

    def test_reproduction_scripts_are_committed_and_inert_on_import(self):
        for name in ("distill_skill.py", "compare_arms.py"):
            path = EVAL / name
            self.assertTrue(path.is_file(), name)
            src = path.read_text(encoding="utf-8")
            self.assertIn('if __name__ == "__main__":', src)
            self.assertIn("qwen3.6:35b-32k", src)
            spec = importlib.util.spec_from_file_location(name[:-3], path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # must not call the model or need arguments
            self.assertTrue(callable(mod.main))


class BookToSkillProbeBehavior(unittest.TestCase):
    def test_timeout_knob_default_and_bounds(self):
        mod = load_probe()
        old = os.environ.pop("BOOK_TO_SKILL_PROBE_TIMEOUT_S", None)
        try:
            self.assertEqual(mod.extract_timeout_s(), 120.0)
            self.assertEqual(mod.TIMEOUT_S, 120)
            for raw, want in (("30", 30.0), ("1", 1.0), ("600", 600.0), ("0", 120.0), ("-5", 120.0),
                              ("601", 120.0), ("inf", 120.0), ("-inf", 120.0), ("nan", 120.0),
                              ("1e9", 120.0), ("abc", 120.0), ("", 120.0)):
                os.environ["BOOK_TO_SKILL_PROBE_TIMEOUT_S"] = raw
                self.assertEqual(mod.extract_timeout_s(), want, raw)
        finally:
            os.environ.pop("BOOK_TO_SKILL_PROBE_TIMEOUT_S", None)
            if old is not None:
                os.environ["BOOK_TO_SKILL_PROBE_TIMEOUT_S"] = old
        src = PROBE.read_text(encoding="utf-8")
        self.assertIn("timeout=timeout", src)

    def test_child_cache_isolation_env(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="bts-env-") as tmp:
            td = Path(tmp).resolve() / "probe-tmp"
            td.mkdir()
            base = {"HOME": "/srv/real-home", "TMPDIR": "/srv/real-tmp", "BOOK_SKILL_WORKDIR": "/srv/real-work",
                    "BOOK_SKILL_OTHER": "x", "PATH": os.environ.get("PATH", "")}
            env, iso_home = mod.child_env(base, td, td / "work")
            for key in ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "BOOK_SKILL_WORKDIR"):
                self.assertTrue(Path(env[key]).resolve().is_relative_to(td), "%s=%s not inside temp" % (key, env[key]))
                self.assertTrue(Path(env[key]).is_dir(), "%s dir not created" % key)
            self.assertEqual(Path(env["HOME"]), iso_home)
            self.assertNotIn("BOOK_SKILL_OTHER", env)
            res = mod.run([sys.executable, "-c",
                           "import json, os; print(json.dumps({k: os.environ.get(k) for k in "
                           "('HOME', 'TMPDIR', 'BOOK_SKILL_WORKDIR')}))"], td, env, timeout=30)
            self.assertEqual(res["exit_code"], 0, res["stderr"])
            for key, value in json.loads(res["stdout"]).items():
                self.assertTrue(Path(value).resolve().is_relative_to(td), "%s=%s leaked" % (key, value))

    def test_snapshot_is_shallow_and_never_reads_contents(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="bts-snap-") as tmp:
            base = Path(tmp) / "watched"
            (base / "deep" / "deeper").mkdir(parents=True)
            big = base / "big.bin"
            with open(big, "wb") as fh:
                fh.truncate(8 * 1024 ** 3)
            (base / "top.txt").write_text("a", encoding="utf-8")
            before_rss = _rss_kb()
            snap = mod.snapshot([base], skip=[])
            after_rss = _rss_kb()
            self.assertEqual(sorted(Path(k).name for k in snap), ["big.bin", "deep", "top.txt"])
            self.assertLess(after_rss - before_rss, 512 * 1024, "snapshot memory grew like a content read")
            (base / "deep" / "deeper" / "another.txt").write_text("y", encoding="utf-8")
            self.assertEqual(mod.snapshot([base], skip=[]), snap)
            (base / "new.txt").write_text("z", encoding="utf-8")
            self.assertNotEqual(mod.snapshot([base], skip=[]), snap)
        src = PROBE.read_text(encoding="utf-8")
        snap_src = src[src.index("def snapshot("):src.index("def state_metadata(")]
        self.assertNotIn("read_bytes", snap_src)
        self.assertNotIn("rglob", snap_src)

    def test_snapshot_handles_symlinks_and_broken_symlinks(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="bts-link-") as tmp:
            base = Path(tmp) / "watched"
            base.mkdir()
            (base / "real").mkdir()
            (base / "to_dir").symlink_to(base / "real")
            (base / "broken").symlink_to(base / "missing")
            snap = mod.snapshot([base], skip=[])
            self.assertEqual(snap[str(base / "real")], "dir")
            self.assertTrue(snap[str(base / "to_dir")].startswith("link:"))
            self.assertTrue(snap[str(base / "broken")].startswith("link:"))

    def test_state_watch_sees_nested_write(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="bts-state-") as tmp:
            parent = Path(tmp)
            state = parent / "book_skill_work-1"
            (state / "nested").mkdir(parents=True)
            (state / "nested" / "a.txt").write_text("a", encoding="utf-8")
            (parent / "unrelated").mkdir()
            before = mod.state_metadata(parent)
            self.assertIn(str(state / "nested" / "a.txt"), before)
            self.assertNotIn(str(parent / "unrelated"), before)
            self.assertEqual(mod.state_metadata(parent), before)
            (state / "nested" / "b.txt").write_text("b", encoding="utf-8")
            self.assertNotEqual(mod.state_metadata(parent), before)
            before2 = mod.state_metadata(parent)
            (state / "nested" / "a.txt").write_text("changed content", encoding="utf-8")
            self.assertNotEqual(mod.state_metadata(parent), before2)
        src = PROBE.read_text(encoding="utf-8")
        watch_src = src[src.index("def state_metadata("):src.index("def watched_label(")]
        self.assertNotIn("read_bytes", watch_src)
        self.assertNotIn("read_text", watch_src)
        self.assertIn("followlinks=False", watch_src)

    def test_state_watch_does_not_follow_symlinks(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="bts-state-link-") as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("x", encoding="utf-8")
            parent = root / "tmp"
            parent.mkdir()
            # A state dir that is itself a symlink is recorded as a link, not walked.
            (parent / "book_skill_work-link").symlink_to(outside)
            snap = mod.state_metadata(parent)
            self.assertTrue(snap[str(parent / "book_skill_work-link")].startswith("link:"))
            self.assertFalse([k for k in snap if k.endswith("secret.txt")])
            # A symlink inside a real state dir is recorded as a link, not descended.
            real = parent / "book_skill_work-real"
            real.mkdir()
            (real / "to_outside").symlink_to(outside)
            snap = mod.state_metadata(parent)
            self.assertTrue(snap[str(real / "to_outside")].startswith("link:"))
            self.assertFalse([k for k in snap if k.endswith("secret.txt")])
            (outside / "new.txt").write_text("y", encoding="utf-8")
            self.assertEqual(mod.state_metadata(parent), snap, "watch followed a symlink")
            (real / "to_outside").unlink()
            (real / "to_outside").symlink_to(root / "elsewhere")
            self.assertNotEqual(mod.state_metadata(parent), snap)

    def test_stop_group_kills_sigterm_ignoring_child(self):
        mod = load_probe()
        src = (
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory(prefix="bts-term-") as tmp:
            pidfile = Path(tmp) / "child.pid"
            leader = subprocess.Popen([sys.executable, "-c", src, str(pidfile)], start_new_session=True)
            child = None
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (pidfile.exists() and pidfile.read_text().strip()):
                    time.sleep(0.02)
                child = int(pidfile.read_text().strip())
                t0 = time.monotonic()
                mod.stop_group(leader)
                self.assertLess(time.monotonic() - t0, 30)
                self.assertIsNotNone(leader.poll())
                self.assertTrue(_wait_gone(child), "SIGTERM-ignoring child survived stop_group")
            finally:
                _kill_if_alive(child)
                if leader.poll() is None:
                    os.killpg(leader.pid, signal.SIGKILL)
                leader.wait()

    def test_stop_group_kills_group_after_leader_exits(self):
        mod = load_probe()
        src = (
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
        with tempfile.TemporaryDirectory(prefix="bts-stop-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            leader = subprocess.Popen([sys.executable, "-c", src, str(pidfile)], start_new_session=True)
            gpid = None
            try:
                leader.wait(timeout=15)
                gpid = int(pidfile.read_text().strip())
                self.assertTrue(_alive(gpid))
                mod.stop_group(leader)
                self.assertTrue(_wait_gone(gpid), "grandchild survived stop_group after the leader exited")
            finally:
                _kill_if_alive(gpid)
                leader.wait()

    def test_run_timeout_kills_pipe_holding_grandchild(self):
        mod = load_probe()
        src = (
            "import os, signal, sys, time\n"
            "pid = os.fork()\n"
            "if pid == 0:\n"
            "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory(prefix="bts-run-") as tmp:
            pidfile = Path(tmp) / "grandchild.pid"
            gpid = None
            try:
                t0 = time.monotonic()
                res = mod.run([sys.executable, "-c", src, str(pidfile)], Path(tmp), dict(os.environ), timeout=2)
                self.assertTrue(res["timed_out"])
                self.assertLess(time.monotonic() - t0, 30)
                gpid = int(pidfile.read_text().strip())
                self.assertTrue(_wait_gone(gpid), "SIGTERM-ignoring grandchild survived a run() timeout")
            finally:
                _kill_if_alive(gpid)

    def test_stop_group_never_signals_own_process_group(self):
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
        with tempfile.TemporaryDirectory(prefix="bts-own-") as tmp:
            marker = Path(tmp) / "returned"
            proc = subprocess.Popen([sys.executable, "-c", driver, str(PROBE), str(marker)],
                                    start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                out, err = proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                out, err = proc.communicate()
                self.fail("driver hung\n" + out + err)
            self.assertEqual(proc.returncode, 0, "driver died (status %s): %s" % (proc.returncode, err))
            self.assertTrue(marker.is_file(), "stop_group did not return: " + err)
            self.assertGreaterEqual(int(marker.read_text().split()[1]), 1)

    def test_git_runs_in_own_session_and_timeout_kills_group(self):
        mod = load_probe()
        with tempfile.TemporaryDirectory(prefix="bts-git-") as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            pidfile = root / "git-grandchild.pid"
            pgfile = root / "git-pgid"
            write_exec(bindir / "git", '#!/bin/sh\nps -o pgid= -p $$ > "%s"\nsleep 300 &\necho $! > "%s"\nwait\n'
                       % (pgfile, pidfile))
            old_path = os.environ.get("PATH", "")
            old_timeout = mod.GIT_TIMEOUT_S
            gpid = None
            try:
                os.environ["PATH"] = str(bindir) + os.pathsep + old_path
                mod.GIT_TIMEOUT_S = 2
                t0 = time.monotonic()
                res = mod.git(root, "rev-parse", "HEAD")
                self.assertEqual(res.returncode, 124)
                self.assertIn("git timed out after 2s", res.stderr)
                self.assertLess(time.monotonic() - t0, 30)
                self.assertNotEqual(int(pgfile.read_text().strip()), os.getpgrp(), "git ran in the probe's group")
                gpid = int(pidfile.read_text().strip())
                self.assertTrue(_wait_gone(gpid), "grandchild of a hanging git survived the git timeout")
            finally:
                os.environ["PATH"] = old_path
                mod.GIT_TIMEOUT_S = old_timeout
                _kill_if_alive(gpid)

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
        self.assertGreaterEqual(scanned, 4)


class BookToSkillProbeExits(unittest.TestCase):
    def run_probe(self, root: Path, *args: str, env_extra: dict | None = None):
        env = dict(os.environ, HOME=str(root / "h"), TMPDIR=str(root))
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env.pop("BOOK_TO_SKILL_PROBE_TIMEOUT_S", None)
        (root / "h").mkdir(exist_ok=True)
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(PROBE), *args, "--out", str(root / "out.json")],
                              capture_output=True, text=True, env=env, timeout=120, cwd=str(root))

    def sentinel(self, root: Path) -> Path:
        out = root / "out.json"
        out.write_text("sentinel\n", encoding="utf-8")
        return out

    def fake_upstream(self, root: Path, extractor: bool = True, stub: bool = False) -> Path:
        up = root / "up"
        (up / "book_to_skill").mkdir(parents=True)
        (up / "pyproject.toml").write_text('[project]\nname = "book-to-skill"\nversion = "1.4.0"\n'
                                           'license = { text = "MIT" }\n', encoding="utf-8")
        (up / "LICENSE.md").write_text("MIT License\n", encoding="utf-8")
        if extractor:
            (up / "book_to_skill" / "__init__.py").write_text("", encoding="utf-8")
            (up / "book_to_skill" / "cli.py").write_text("# stub\n", encoding="utf-8")
            (up / "book_to_skill" / "__main__.py").write_text(STUB_MAIN if stub else "raise SystemExit(3)\n",
                                                              encoding="utf-8")
        return up

    def git_commit(self, up: Path) -> None:
        genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        subprocess.run(["git", "init", "-q", str(up)], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=genv)
        subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=genv)

    def pinned_stub_env(self, root: Path) -> dict:
        bindir = root / "bin"
        bindir.mkdir(exist_ok=True)
        write_exec(bindir / "git", GIT_STUB)
        return {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

    def pinned_stub_run(self, root: Path, env_extra: dict | None = None):
        up = self.fake_upstream(root, stub=True)
        self.git_commit(up)
        env = self.pinned_stub_env(root)
        env.update(env_extra or {})
        return self.run_probe(root, "--upstream", str(up), env_extra=env)

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bts-exit-") as tmp:
            root = Path(tmp)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(root / "missing"))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_non_git_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bts-exit-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("not a git checkout", proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bts-exit-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root)
            self.git_commit(up)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(up))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("is not the pin", proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_missing_extractor_exits_2_without_output(self):
        with tempfile.TemporaryDirectory(prefix="bts-exit-") as tmp:
            root = Path(tmp)
            up = self.fake_upstream(root, extractor=False)
            self.git_commit(up)
            out = self.sentinel(root)
            proc = self.run_probe(root, "--upstream", str(up), env_extra=self.pinned_stub_env(root))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")

    def test_pinned_stub_failed_check_exits_1_and_writes_results(self):
        with tempfile.TemporaryDirectory(prefix="bts-fail-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            written = load(root / "out.json")
            self.assertFalse(written["checks"]["markdown_three_chapters_extracted"])
            self.assertLess(written["checks_passed"], written["checks_total"])
            self.assertTrue(written["checks"]["pin_matches"])

    def test_default_state_dir_write_is_caught(self):
        with tempfile.TemporaryDirectory(prefix="bts-state-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root, {"PROBE_STUB_TOUCH_TMPDIR": str(root)})
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertTrue((root / "book_skill_work-stub" / "full_text.txt").is_file(), "stub did not write state")
            self.assertFalse(load(root / "out.json")["checks"]["watched_paths_unchanged"],
                             "write into a default book_skill_work dir was not detected")

    def test_untouched_state_keeps_watched_paths_unchanged(self):
        with tempfile.TemporaryDirectory(prefix="bts-state-") as tmp:
            root = Path(tmp)
            proc = self.pinned_stub_run(root)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertTrue(load(root / "out.json")["checks"]["watched_paths_unchanged"])


if __name__ == "__main__":
    unittest.main()
