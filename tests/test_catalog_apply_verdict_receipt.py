import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_mod():
    path = ROOT / "scripts" / "catalog_apply_verdict.py"
    spec = importlib.util.spec_from_file_location("catalog_apply_verdict", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(repo, *args):
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Grill",
            "GIT_AUTHOR_EMAIL": "grill@example.com",
            "GIT_COMMITTER_NAME": "Grill",
            "GIT_COMMITTER_EMAIL": "grill@example.com",
        }
    )
    subprocess.check_call(["git", *args], cwd=repo, env=env)


def make_repo(td):
    repo = td / "repo"
    bare = td / "origin.git"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-b", "main", str(repo)])
    (repo / "README").write_text("a\n")
    git(repo, "add", "README")
    git(repo, "commit", "-m", "init")
    subprocess.check_call(["git", "init", "--bare", str(bare)])
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-u", "origin", "main")
    main_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    git(repo, "checkout", "-b", "side")
    (repo / "README").write_text("b\n")
    git(repo, "commit", "-am", "side")
    side_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    git(repo, "checkout", "main")
    return repo, main_sha, side_sha


def write_receipt(repo, slug, sha, run_kind="pipeline", raw=None):
    path = repo / "eval" / "integrate" / slug / "receipt.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_text(raw)
        return path
    path.write_text(
        json.dumps(
            {
                "slug": slug,
                "run_kind": run_kind,
                "main_sha": sha,
                "run_id": "run-1",
                "started": "2026-11-08T00:00:00Z",
                "finished": "2026-11-08T00:01:00Z",
                "outcome": "ok",
                "tool_version": "0",
                "did": "ran in the pipeline",
            }
        )
    )
    return path


def write_card(td, slug, ceiling, evidence, stage="I2"):
    path = td / f"{slug}.json"
    path.write_text(
        json.dumps(
            {
                "slug": slug,
                "integration_stage": stage,
                "tier_ceiling": ceiling,
                "evidence": evidence,
            }
        )
    )
    return path


class ReceiptRuleTest(unittest.TestCase):
    def test_refusals_keep_bytes_and_valid_receipt_can_reach_i3(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo, main_sha, side_sha = make_repo(td)
            make_only = write_card(td, "makeonly", "I3", ["make:tool"])
            before = make_only.read_bytes()
            self.assertEqual(mod.apply_stage(make_only, "I3", repo), "missing-main-receipt")
            self.assertEqual(make_only.read_bytes(), before)
            path_only = write_card(td, "pathonly", "I3", ["path:tools/x"])
            before = path_only.read_bytes()
            self.assertEqual(mod.apply_stage(path_only, "I3", repo), "missing-main-receipt")
            self.assertEqual(path_only.read_bytes(), before)
            write_receipt(repo, "badjson", main_sha, raw="{")
            bad = write_card(td, "badjson", "I3", ["receipt:eval/integrate/badjson/receipt.json"])
            before = bad.read_bytes()
            self.assertEqual(mod.apply_stage(bad, "I3", repo), "receipt-malformed")
            self.assertEqual(bad.read_bytes(), before)
            write_receipt(repo, "badkind", main_sha, run_kind="branch")
            kind = write_card(td, "badkind", "I3", ["receipt:eval/integrate/badkind/receipt.json"])
            self.assertEqual(mod.apply_stage(kind, "I3", repo), "receipt-malformed")
            write_receipt(repo, "offmain", side_sha)
            off = write_card(td, "offmain", "I3", ["receipt:eval/integrate/offmain/receipt.json"])
            before = off.read_bytes()
            self.assertEqual(mod.apply_stage(off, "I3", repo), "receipt-sha-not-on-main")
            self.assertEqual(off.read_bytes(), before)
            empty = td / "nogit"
            empty.mkdir()
            write_receipt(empty, "nogit", main_sha)
            nogit = write_card(td, "nogit", "I3", ["receipt:eval/integrate/nogit/receipt.json"])
            self.assertEqual(mod.apply_stage(nogit, "I3", empty), "git-unavailable")
            write_receipt(repo, "lowceil", main_sha)
            low = write_card(td, "lowceil", "I1", ["receipt:eval/integrate/lowceil/receipt.json"])
            before = low.read_bytes()
            self.assertEqual(mod.apply_stage(low, "I3", repo), "tier_ceiling")
            self.assertEqual(low.read_bytes(), before)
            write_receipt(repo, "failed", main_sha)
            failed_path = repo / "eval" / "integrate" / "failed" / "receipt.json"
            body = json.loads(failed_path.read_text(encoding="utf-8"))
            body["outcome"] = "fail"
            failed_path.write_text(json.dumps(body), encoding="utf-8")
            failed = write_card(td, "failed", "I3", ["receipt:eval/integrate/failed/receipt.json"])
            before = failed.read_bytes()
            self.assertEqual(mod.apply_stage(failed, "I3", repo), "receipt-malformed")
            self.assertEqual(failed.read_bytes(), before)
            body["outcome"] = "Pass"
            failed_path.write_text(json.dumps(body), encoding="utf-8")
            self.assertIsNone(mod.apply_stage(failed, "I3", repo))
            write_receipt(repo, "goodtool", main_sha)
            good = write_card(td, "goodtool", "I3", ["receipt:eval/integrate/goodtool/receipt.json"])
            self.assertIsNone(mod.apply_stage(good, "I3", repo))
            self.assertEqual(json.loads(good.read_text())["integration_stage"], "I3")

    def test_i4_without_embed_refuses_then_embed_applies(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo, main_sha, _side = make_repo(td)
            write_receipt(repo, "embedtool", main_sha)
            card = write_card(
                td,
                "embedtool",
                "I4",
                ["receipt:eval/integrate/embedtool/receipt.json"],
            )
            before = card.read_bytes()
            self.assertEqual(mod.apply_stage(card, "I4", repo), "missing-embed")
            self.assertEqual(card.read_bytes(), before)
            body = json.loads(before)
            body["evidence"] = [
                "submodule:tools/embedtool",
                "receipt:eval/integrate/embedtool/receipt.json",
            ]
            card.write_text(json.dumps(body))
            self.assertIsNone(mod.apply_stage(card, "I4", repo))
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I4")


class TypedEvidenceTest(unittest.TestCase):
    def test_retype_refuses_dotdot_absolute_outside_prefix_and_symlink_escape(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "scripts").mkdir(parents=True)
            (repo / "eval").mkdir()
            (repo / "scripts" / "ok.py").write_text("print(1)\n", encoding="utf-8")
            (repo / "eval" / "not-a-root.py").write_text("print(1)\n", encoding="utf-8")
            outside = Path(tmp) / "outside.py"
            outside.write_text("print(1)\n", encoding="utf-8")
            os.symlink(outside, repo / "scripts" / "escape.py")
            self.assertEqual(mod._retype_one("scripts/ok.py", repo), "path:scripts/ok.py")
            self.assertEqual(mod._retype_one("../secrets.txt", repo), "../secrets.txt")
            self.assertEqual(mod._retype_one("scripts/../scripts/ok.py", repo), "scripts/../scripts/ok.py")
            self.assertEqual(mod._retype_one("/etc/passwd", repo), "/etc/passwd")
            self.assertEqual(mod._retype_one("eval/not-a-root.py", repo), "eval/not-a-root.py")
            self.assertEqual(mod._retype_one("scripts/escape.py", repo), "scripts/escape.py")
            self.assertEqual(mod._retype_one("scripts/missing.py", repo), "scripts/missing.py")

    def test_retype_refuses_a_root_outside_the_allowed_prefix(self):
        """A file under eval/ is not typed. Dropping the root check would type it."""
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "eval").mkdir(parents=True)
            (repo / "eval" / "not-a-root.py").write_text("print(1)\n", encoding="utf-8")
            self.assertEqual(mod._retype_one("eval/not-a-root.py", repo), "eval/not-a-root.py")
            self.assertFalse(mod._retype_one("eval/not-a-root.py", repo).startswith("path:"))

    def test_retype_refuses_a_symlink_that_stays_in_the_repo_but_leaves_the_roots(self):
        """scripts/link.py -> eval/target.py resolves inside the repo, outside the roots."""
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "scripts").mkdir(parents=True)
            (repo / "eval").mkdir()
            (repo / "eval" / "target.py").write_text("print(1)\n", encoding="utf-8")
            os.symlink(repo / "eval" / "target.py", repo / "scripts" / "link.py")
            self.assertEqual(mod._retype_one("scripts/link.py", repo), "scripts/link.py")

    def test_retype_types_each_allowed_root_and_only_those(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            for root in ("scripts", "harness", "bootstrap", "examples", "docs", "tools", "data"):
                (repo / root).mkdir(parents=True)
                (repo / root / "f.txt").write_text("x\n", encoding="utf-8")
            for root in ("scripts", "harness", "bootstrap", "examples", "docs"):
                self.assertEqual(mod._retype_one(f"{root}/f.txt", repo), f"path:{root}/f.txt")
            for root in ("tools", "data"):
                self.assertEqual(mod._retype_one(f"{root}/f.txt", repo), f"{root}/f.txt")
            (repo / "docs" / "sub").mkdir()
            os.symlink(repo / "docs" / "f.txt", repo / "docs" / "sub" / "inside.txt")
            self.assertEqual(mod._retype_one("docs/sub/inside.txt", repo), "path:docs/sub/inside.txt")


class BadReceiptTest(unittest.TestCase):
    def test_bad_receipt_item_is_not_replaced_by_the_on_disk_file(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo, main_sha, _side = make_repo(td)
            write_receipt(repo, "tool", main_sha)
            clean = {
                "name": "tool",
                "integration_stage": "I2",
                "risk_class": "none",
                "evidence": [],
            }
            _updated, linked, note = mod.link_main_receipt(clean, repo, "tool")
            self.assertEqual(note, "linked", note)
            self.assertEqual(linked, "receipt:eval/integrate/tool/receipt.json")
            dotted = {
                "name": "tool",
                "integration_stage": "I2",
                "risk_class": "none",
                "evidence": ["receipt:../receipt.json"],
            }
            updated, linked, note = mod.link_main_receipt(dotted, repo, "tool")
            self.assertIsNone(linked)
            self.assertNotEqual(note, "linked")
            self.assertEqual(updated["evidence"], ["receipt:../receipt.json"])
            self.assertNotIn("receipt:eval/integrate/tool/receipt.json", updated["evidence"])
            self.assertEqual(mod.receipt_problem(dotted, repo, "tool"), "receipt-malformed")
            missing = {
                "name": "tool",
                "integration_stage": "I2",
                "risk_class": "none",
                "evidence": ["receipt:elsewhere/receipt.json"],
            }
            updated, linked, note = mod.link_main_receipt(missing, repo, "tool")
            self.assertIsNone(linked)
            self.assertNotIn("receipt:eval/integrate/tool/receipt.json", updated["evidence"])
            self.assertNotEqual(note, "linked")


class ExcludedClampTest(unittest.TestCase):
    def _verdict(self, path: Path, stage: str) -> None:
        path.write_text(json.dumps({
            "metric": "probe_score",
            "threshold": 1,
            "value_gate": "pass",
            "modularity_gate": "pass",
            "proposed_stage": stage,
        }), encoding="utf-8")

    def _card(self, repo: Path, slug: str) -> Path:
        path = repo / "data" / "stages" / f"{slug}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "name": slug,
            "integration_stage": "I0",
            "intent": "awareness",
            "uses": "format local notes",
            "features": ["lists files"],
            "non_goals": ["no install"],
            "potential": "low",
            "evidence": ["entry:sources/entries/note.md"],
        }), encoding="utf-8")
        return path

    def test_catalog_fit_awareness_is_advisory_and_evidence_decides(self):
        """Catalog-fit awareness no longer refuses. The verdict and evidence decide:
        an I3 proposal clamps to I1 on evidence, an I1 proposal promotes to I1."""
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = td / "repo"
            (repo / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", repo / "data" / "promotion-rules.json")
            fit = repo / "eval" / "catalog-fit"
            fit.mkdir(parents=True)
            shutil.copy2(ROOT / "eval" / "catalog-fit" / "goat.json", fit / "goat.json")
            card = self._card(repo, "goat")
            verdict = td / "verdict.json"
            self._verdict(verdict, "I3")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(mod.apply_verdict(card, verdict, None, repo), 0)
            self.assertIn("clamped I3 -> I1", buf.getvalue())
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I1")

    def test_catalog_fit_awareness_does_not_block_an_i1_proposal(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = td / "repo"
            (repo / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", repo / "data" / "promotion-rules.json")
            fit = repo / "eval" / "catalog-fit"
            fit.mkdir(parents=True)
            shutil.copy2(ROOT / "eval" / "catalog-fit" / "goat.json", fit / "goat.json")
            card = self._card(repo, "goat")
            verdict = td / "verdict.json"
            self._verdict(verdict, "I1")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(mod.apply_verdict(card, verdict, None, repo), 0)
            self.assertIn("PROMOTE", buf.getvalue())
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I1")

    def test_a_normal_card_still_clamps_when_it_is_not_excluded(self):
        mod = load_mod()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = td / "repo"
            (repo / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", repo / "data" / "promotion-rules.json")
            card = self._card(repo, "plain")
            verdict = td / "verdict.json"
            self._verdict(verdict, "I3")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = mod.apply_verdict(card, verdict, None, repo)
            self.assertEqual(code, 0)
            self.assertIn("clamped", buf.getvalue())
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I1")
