"""Offline checks for the local-deep-research keyless trial artifacts.

No upstream checkout, network, or model is needed. The artifact tests read
the committed results, verdict, receipt, and stage card. The probe tests run
eval/evals/local-deep-research/probe.py through a driver that answers the
pin check with a stubbed "git rev-parse" and installs stub
local_deep_research and langchain_core modules, so the probe's checks can be
made to pass or fail without the real package.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval" / "evals" / "local-deep-research"
PROBE = EVAL / "probe.py"
CARD = ROOT / "data" / "stages" / "local-deep-research.json"
PIN = "ceec2e8579349f48bb9756eae4c639df900b6bc1"

SECRET_PATTERNS = [
    re.compile(r"/home/"),
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\b(sk|ghp|gho|xox[abp])[-_][A-Za-z0-9]{16,}"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class LocalDeepResearchTrialArtifacts(unittest.TestCase):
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
        self.assertEqual(self.results["package_version"], "2.1.0")
        self.assertEqual(self.results["license"], "MIT")

    def test_card_promoted_to_i1_by_rules(self):
        self.assertEqual(self.card["integration_stage"], "I1")
        history = self.card.get("promotion_history", [])
        moves = [h for h in history if h.get("kind") == "stage" and h.get("from") == "I0" and h.get("to") == "I1"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["result"], "promote")
        self.assertEqual(moves[0]["by"], "rules")
        self.assertEqual(moves[0]["verdict"], "eval/evals/local-deep-research/VERDICT.json")
        self.assertNotIn("tier_ceiling", self.card)
        self.assertNotIn("No install in this intake", self.card["next_gate"])

    def test_verdict_required_fields(self):
        schema = load(ROOT / "docs" / "ops" / "VERDICT.schema.json")
        for key in schema["required"]:
            self.assertIn(key, self.verdict)
        self.assertIn(self.verdict["value_gate"], ("pass", "fail"))
        self.assertEqual(self.verdict["modularity_gate"], "fail")
        self.assertEqual(self.verdict["modularity_legs"]["bounded_surface"], "fail")
        self.assertEqual(self.verdict["proposed_stage"], "I1")
        self.assertEqual(self.verdict["metric"], "research_trial_checks")
        self.assertEqual(self.verdict["value"], self.results["checks_passed"])
        self.assertEqual(self.verdict["threshold"], self.results["checks_total"])

    def test_check_counts_agree(self):
        checks = self.results["checks"]
        self.assertEqual(self.results["checks_total"], len(checks))
        self.assertEqual(self.results["checks_passed"], sum(1 for v in checks.values() if v))
        self.assertEqual(self.results["checks_passed"], self.results["checks_total"])
        self.assertEqual(self.verdict["measured"]["checks"], checks)

    def test_research_run_cited_two_sources(self):
        first = self.results["quick_summary"]["first"]
        self.assertIsNone(first["raised"])
        self.assertIsNone(first["error"])
        self.assertEqual(first["sources_count"], 2)
        self.assertEqual([s["url"] for s in first["sources"]], ["doc://stages", "doc://rules"])
        self.assertEqual(first["citation_markers"], ["1", "2"])
        self.assertEqual(self.results["call"]["search_strategy"], "source-based")

    def test_empty_retriever_did_not_fabricate(self):
        empty = self.results["empty_retriever"]
        self.assertEqual(empty["sources_count"], 0)
        self.assertTrue(empty["says_no_sources"])

    def test_footprint_recorded_against_copy_bar(self):
        fp = self.results["install_footprint"]
        self.assertGreater(fp["venv_bytes"], 0)
        self.assertEqual(fp["i2_copy_bar_bytes"], 50 * 1000 * 1000)
        self.assertEqual(fp["venv_over_i2_copy_bar"], fp["venv_bytes"] > fp["i2_copy_bar_bytes"])
        self.assertEqual(fp["installed_distributions"], len(fp["installed_distribution_names"]))
        self.assertEqual(self.verdict["measured"]["install_footprint"]["venv_bytes"], fp["venv_bytes"])

    def test_api_run_left_watched_paths_unchanged(self):
        self.assertEqual(self.results["filesystem"]["changed"], [])

    def test_prior_static_receipt_kept(self):
        receipt = load(EVAL / "receipt.json")
        self.assertEqual(receipt["pin"], PIN)
        self.assertEqual(receipt["probe"], "static-tree")

    def test_no_private_paths_or_secrets(self):
        paths = sorted(EVAL.rglob("*")) + [CARD]
        scanned = 0
        for path in paths:
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            scanned += 1
            for pat in SECRET_PATTERNS:
                self.assertIsNone(pat.search(text), "%s matches %s" % (path.name, pat.pattern))
        self.assertGreaterEqual(scanned, 5)


DRIVER = r"""
import importlib.util, subprocess, sys, types
probe_path, up, out, pin, mode = sys.argv[1:6]
real_run = subprocess.run
def fake_run(cmd, *a, **kw):
    if isinstance(cmd, list) and cmd[:1] == ["git"] and "rev-parse" in cmd:
        return subprocess.CompletedProcess(cmd, 0, pin + "\n", "")
    if isinstance(cmd, list) and cmd[:1] == ["git"] and "status" in cmd:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    if isinstance(cmd, list) and cmd[:1] == ["du"]:
        return subprocess.CompletedProcess(cmd, 0, "1234\t" + cmd[-1] + "\n", "")
    return real_run(cmd, *a, **kw)
subprocess.run = fake_run

ANSWER = ("Dolios stores stage cards as JSON files under data/stages [1]. "
          "Promotion to I1 requires R-not-excluded, R-evidence and R-tier-ceiling [2].")
if mode == "drop_sources":
    ANSWER = ANSWER + " PADDING"

ldr = types.ModuleType("local_deep_research")
ldr.__version__ = "2.1.0"
api = types.ModuleType("local_deep_research.api")
def quick_summary(query="", retrievers=None, search_strategy=None, **kw):
    retr = next(iter((retrievers or {}).values()))
    docs = retr.invoke(query) if hasattr(retr, "invoke") else retr._get_relevant_documents(query, run_manager=None)
    if search_strategy is None:
        return {"summary": "", "sources": [], "sources_count": 0,
                "error": "Agent error: NotImplementedError: The model may not support tool calling"}
    if not docs:
        return {"summary": "No sources were found for this question.", "sources": [], "sources_count": 0, "error": None}
    sources = [{"index": str(i + 1), "title": d.metadata["title"], "url": d.metadata["source"]} for i, d in enumerate(docs)]
    if mode == "drop_sources":
        sources = sources[:1]
    return {"summary": ANSWER, "sources": sources, "sources_count": len(sources), "error": None}
api.quick_summary = quick_summary
su = types.ModuleType("local_deep_research.api.settings_utils")
su.get_default_settings_snapshot = lambda: {"llm.provider": {"value": "ollama"}}
adv = types.ModuleType("local_deep_research.advanced_search_system")
qs = types.ModuleType("local_deep_research.advanced_search_system.questions")
dq = types.ModuleType("local_deep_research.advanced_search_system.questions.decomposition_question")
class DecompositionQuestionGenerator:
    def __init__(self, model, max_subqueries=5):
        pass
    def generate_questions(self, query, context, **kw):
        return ["Where are Dolios stage cards stored?", "Which rules gate I0 to I1 promotion?", "What is the tier ceiling?"]
dq.DecompositionQuestionGenerator = DecompositionQuestionGenerator
ut = types.ModuleType("local_deep_research.utilities")
cn = types.ModuleType("local_deep_research.utilities.citation_normalizer")
cn.normalize_citation = lambda src: {"source_engine": "arxiv", "arxiv_id": "1706.03762", "year": 2017, "authors": [], "csl_json": {"type": "article"}}
ex = types.ModuleType("local_deep_research.exporters")
rx = types.ModuleType("local_deep_research.exporters.ris_exporter")
class RISExporter:
    def export(self, md):
        return types.SimpleNamespace(content=b"TY  - ELEC\nTI  - a\nER  - \nTY  - ELEC\nTI  - b\nER  - \n")
rx.RISExporter = RISExporter
to = types.ModuleType("local_deep_research.text_optimization")
cf = types.ModuleType("local_deep_research.text_optimization.citation_formatter")
import enum
class CitationMode(enum.Enum):
    NUMBER_HYPERLINKS = "number_hyperlinks"
cf.CitationMode = CitationMode
class CitationFormatter:
    def __init__(self, mode):
        pass
    def format_document(self, content):
        return content
cf.CitationFormatter = CitationFormatter
for name, mod in {
    "local_deep_research": ldr, "local_deep_research.api": api,
    "local_deep_research.api.settings_utils": su,
    "local_deep_research.advanced_search_system": adv,
    "local_deep_research.advanced_search_system.questions": qs,
    "local_deep_research.advanced_search_system.questions.decomposition_question": dq,
    "local_deep_research.utilities": ut, "local_deep_research.utilities.citation_normalizer": cn,
    "local_deep_research.exporters": ex, "local_deep_research.exporters.ris_exporter": rx,
    "local_deep_research.text_optimization": to, "local_deep_research.text_optimization.citation_formatter": cf,
}.items():
    sys.modules[name] = mod

lc = types.ModuleType("langchain_core")
docs_mod = types.ModuleType("langchain_core.documents")
class Document:
    def __init__(self, page_content, metadata=None):
        self.page_content = page_content
        self.metadata = metadata or {}
docs_mod.Document = Document
fm = types.ModuleType("langchain_core.language_models")
fcm = types.ModuleType("langchain_core.language_models.fake_chat_models")
class FakeListChatModel:
    def __init__(self, responses):
        self.responses = responses
fcm.FakeListChatModel = FakeListChatModel
rm = types.ModuleType("langchain_core.retrievers")
class BaseRetriever:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
    def invoke(self, query):
        return self._get_relevant_documents(query, run_manager=None)
rm.BaseRetriever = BaseRetriever
for name, mod in {"langchain_core": lc, "langchain_core.documents": docs_mod,
                  "langchain_core.language_models": fm, "langchain_core.language_models.fake_chat_models": fcm,
                  "langchain_core.retrievers": rm}.items():
    sys.modules[name] = mod

spec = importlib.util.spec_from_file_location("ldr_probe_under_test", probe_path)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
sys.argv = [probe_path, "--upstream", up, "--out", out]
raise SystemExit(probe.main())
"""


class LocalDeepResearchProbeExitCodes(unittest.TestCase):
    def make_upstream(self, root: Path) -> Path:
        up = root / "src"
        pkg = up / "src" / "local_deep_research"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("# stub\n", encoding="utf-8")
        (pkg / "__version__.py").write_text('__version__ = "2.1.0"\n', encoding="utf-8")
        (up / "LICENSE").write_text("MIT License\n", encoding="utf-8")
        (up / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.12,<3.15"\ndependencies = []\n', encoding="utf-8")
        return up

    def run_driver(self, root: Path, up: Path, out: Path, mode: str):
        driver = root / "driver.py"
        driver.write_text(DRIVER, encoding="utf-8")
        home = root / "home"
        home.mkdir(exist_ok=True)
        env = dict(os.environ, HOME=str(home), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(
            [sys.executable, str(driver), str(PROBE), str(up), str(out), PIN, mode],
            capture_output=True, text=True, env=env, timeout=120, cwd=str(root),
        )

    def test_passing_stub_exits_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            up = self.make_upstream(root)
            out = root / "results.json"
            proc = self.run_driver(root, up, out, "pass")
            self.assertTrue(out.is_file(), proc.stderr)
            results = load(out)
            self.assertEqual(results["checks_passed"], results["checks_total"], results["checks"])
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))

    def test_failed_check_exits_1_and_writes_results(self):
        """probe.py exits 1 (not 0) when the pin matches but a check fails.

        Fail: a failed check is reported with exit 0, so an automated rerun
        treats a failed trial as a pass.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            up = self.make_upstream(root)
            out = root / "results.json"
            proc = self.run_driver(root, up, out, "drop_sources")
            self.assertTrue(out.is_file(), proc.stderr)
            results = load(out)
            failed = sorted(k for k, v in results["checks"].items() if not v)
            self.assertIn("quick_summary_two_sources", failed)
            self.assertTrue(results["checks"]["pin_matches"])
            self.assertEqual(proc.returncode, 1, (proc.stdout, proc.stderr, failed))

    def test_missing_upstream_exits_2_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.run(
                [sys.executable, str(PROBE), "--upstream", str(Path(tmp) / "missing"), "--out", str(out)],
                capture_output=True, text=True, env=env, timeout=120,
            )
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream checkout missing", proc.stderr)
            self.assertFalse(out.exists())

    def test_mismatched_pin_exits_2_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            up = self.make_upstream(root)
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
            subprocess.run(["git", "init", "-q", str(up)], check=True, env=env)
            subprocess.run(["git", "-C", str(up), "add", "."], check=True, env=env)
            subprocess.run(["git", "-C", str(up), "commit", "-q", "-m", "x"], check=True, env=env)
            head = subprocess.run(["git", "-C", str(up), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True, env=env).stdout.strip()
            self.assertNotEqual(head, PIN)
            out = root / "results.json"
            out.write_text("sentinel\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(PROBE), "--upstream", str(up), "--out", str(out)],
                capture_output=True, text=True, env=dict(env, PYTHONDONTWRITEBYTECODE="1"), timeout=120,
            )
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("upstream HEAD %s is not the pin %s" % (head, PIN), proc.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "sentinel\n")


def _load_probe_for_snapshot_test():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ldr_probe_snapshot_test", PROBE)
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


class LocalDeepResearchSnapshotIsShallow(unittest.TestCase):
    """The watched-path snapshot must not recurse into or read the real HOME."""

    def snap(self, mod, base):
        return mod.snapshot([base])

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


if __name__ == "__main__":
    unittest.main()
