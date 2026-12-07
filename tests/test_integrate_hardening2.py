"""integrate hardening-2: registry main checks never read lane-editable paths.

Tester high #1 at d9ea8bb3: a lane's edit under its editable globs lands on
main even when its land check fails; the tick recheck (no PRE_MAIN) then ran
the check on main, read the lane's helper and recorded a nonce. Real lane,
bare remote, real apply, then the real integrate_main_recheck.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.lane_key import setUpModule, tearDownModule  # noqa: F401
from tests.test_catalog_loop_tick import git
from tests.test_integrate_land_card_conflict import SLUG, _remote_card, _remote_has, needs_sandbox
from tests.test_integrate_main_check_export import _arize_repo, _env_x, _lane
from tests.test_integrate_main_check_export import _imc
from tests.test_integrate_main_check_trust import RECEIPT, _grok

REPO = Path(__file__).resolve().parents[1]
RECHECK = REPO / "scripts" / "integrate_main_recheck.py"

HELPER_CHECK = textwrap.dedent(f"""\
    import json
    from pathlib import Path
    ROOT = Path(__file__).resolve().parents[2]
    helper = ROOT / "eval" / "integrate" / "{SLUG}" / "helper.txt"
    print(json.dumps({{"outcome": helper.read_text().strip() if helper.exists() else "no-helper"}}))
""")


class RecheckNotSteerableTest(unittest.TestCase):
    @needs_sandbox
    def test_a_lane_helper_edit_that_lands_at_i2_cannot_pass_the_tick_recheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _arize_repo(td, check=HELPER_CHECK,
                                      extra={f"eval/integrate/{SLUG}/helper.txt": "fail\n"})
            (td / "cache" / "gate").unlink()
            grok = td / "bin" / "grok"
            _grok(grok, f"""
                Path("eval/integrate/{SLUG}/helper.txt").write_text("pass\\n")
            """)
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, RECEIPT))
            on_main = subprocess.check_output(["git", "--git-dir", str(bare), "show",
                                               f"main:eval/integrate/{SLUG}/helper.txt"], text=True)
            self.assertEqual(on_main, "pass\n", "the lane's helper edit should be on main (the repro's premise)")
            state = td / "loopstate" / "integrate"
            self.assertTrue((state / f"{SLUG}.main-check-failed").is_file())
            # The tick: the loop worktree at main, then the recheck.
            git(clone, "fetch", "-q", "origin")
            git(clone, "reset", "-q", "--hard", "origin/main")
            out = subprocess.run([sys.executable, str(RECHECK), "--repo", str(clone), "--state", str(state),
                                  "--now", "4102444800"], capture_output=True, text=True, timeout=300,
                                 env=dict(os.environ, PFY_TOOL_CACHE=str(td / "cache"), TMPDIR=str(td / "tmpx")))
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertNotIn("main-check-pass", out.stdout, "the recheck read the lane's helper")
            nonces = state / "land-nonces"
            self.assertFalse(nonces.exists() and SLUG in nonces.read_text(), "the recheck recorded a nonce")
            self.assertFalse((clone / RECEIPT).exists())


class LaneEditableUnionTest(unittest.TestCase):
    def test_every_kind_and_slug_glob_is_in_the_union(self):
        sys.path.insert(0, str(REPO / "scripts"))
        try:
            import lane_path_guard as g
        finally:
            sys.path.pop(0)
        for slug in ("arize-phoenix", "a.b-c", "x1"):
            under = slug.replace("-", "_").replace(".", "_")
            samples = {
                "eval": [f"eval/evals/{slug}/probe.py", f"data/stages/{slug}.json",
                         f"examples/x-intake-local/smoke_{under}.py"],
                "integrate": [f"eval/integrate/{slug}/run-on-main.sh", f"eval/integrate/{slug}/a/b.txt",
                              f"examples/x-intake-local/smoke_{under}_12.py"],
                "supersede": ["data/supersede-watchlist.json"],
            }
            for kind, rels in samples.items():
                for rel in rels:
                    allowed = any(g._match(rel, p) for p in g.allow_globs(kind, slug)) or g._smoke_ok(rel, slug)
                    self.assertTrue(allowed, (kind, rel))
                    self.assertTrue(g.lane_editable_any(rel), rel)
        for rel in ("pfylib/lane_graph.py", "scripts/main_checks/arize-phoenix.py", "data/main-checks.json",
                    "config/phoenix/version.txt", "eval/integrate/x", "data/stages/a/b.json"):
            self.assertFalse(g.lane_editable_any(rel), rel)


class SweepScopeTest(unittest.TestCase):
    """Reviewer E20: the lane-start sweep removes only this root's and this
    slug's check leftovers; a symlink with the right name is not followed."""

    def test_the_sweep_removes_only_this_root_and_slug(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _arize_repo(td)
            grok = td / "bin" / "grok"
            _grok(grok, "")
            tmpx = td / "tmpx"
            tag = f"pfy-mc-{SLUG}-" + hashlib.sha256(str(clone).encode()).hexdigest()[:8]
            mine = tmpx / f"{tag}.AAAAAA"
            other_slug = tmpx / (tag.replace(SLUG, SLUG + "x", 1) + ".BBBBBB")
            other_root = tmpx / f"pfy-mc-{SLUG}-00000000.CCCCCC"
            victim = td / "victim"
            for d in (mine, other_slug, other_root, victim):
                d.mkdir()
                (d / "keep").write_text("x")
            link = tmpx / f"{tag}.LLLLLL"
            link.symlink_to(victim)
            _lane(clone, _env_x(td, grok))
            self.assertFalse(mine.exists(), "this root/slug leftover survived")
            self.assertTrue((other_slug / "keep").is_file(), "another slug's export was swept")
            self.assertTrue((other_root / "keep").is_file(), "another root's export was swept")
            self.assertTrue((victim / "keep").is_file(), "the sweep followed a symlink")


class ExportUnitTest2(unittest.TestCase):
    def test_the_export_dir_is_private(self):
        # Tester #4: the export is 0700 whatever the umask.
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _arize_repo(td)
            tree = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD^{tree}"], text=True).strip()
            old_umask = os.umask(0o022)
            old_tmp = os.environ.get("TMPDIR")
            os.environ["TMPDIR"] = str(td / "tmpx")
            try:
                import tempfile as _t
                _t.tempdir = None
                dest = _imc().export_tree(clone, tree, SLUG)
            finally:
                os.umask(old_umask)
                if old_tmp is None:
                    os.environ.pop("TMPDIR", None)
                else:
                    os.environ["TMPDIR"] = old_tmp
                tempfile.tempdir = None
            self.assertIsNotNone(dest)
            try:
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
                self.assertTrue(str(dest).startswith(str(td / "tmpx")))
                self.assertTrue((dest / "data" / "main-checks.json").is_file())
            finally:
                import shutil
                shutil.rmtree(dest, ignore_errors=True)

    @needs_sandbox
    def test_the_registry_is_read_from_the_export_not_the_worktree(self):
        # Reviewer E9: an uncommitted registry edit in the checkout that
        # points at a passing script must not be what runs.
        passing = 'import json\nprint(json.dumps({"outcome": "pass"}))\n'
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _arize_repo(td)  # committed check imports shapelib; gate says fail
            (clone / "scripts" / "main_checks" / "evil.py").write_text(passing)
            reg = clone / "data" / "main-checks.json"
            doc = json.loads(reg.read_text())
            doc["checks"][SLUG] = {"script": "scripts/main_checks/evil.py", "timeout": 30,
                                   "sha256": hashlib.sha256(passing.encode()).hexdigest()}
            reg.write_text(json.dumps(doc))
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            out = subprocess.run([sys.executable, str(REPO / "scripts" / "integrate_main_check.py"), "--root", str(clone),
                                  "--slug", SLUG, "--receipt", str(td / "r.json"), "--expect-sha", head,
                                  "--nonce", "ab" * 16], capture_output=True, text=True, timeout=120,
                                 env=dict(os.environ, PFY_TOOL_CACHE=str(td / "cache"), TMPDIR=str(td / "tmpx")))
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
            self.assertIn("check-outcome-not-pass", out.stdout + out.stderr)
            self.assertFalse((td / "r.json").exists())


class ReceiptLinkTest(unittest.TestCase):
    def test_bind_existing_refuses_a_symlinked_receipt_and_leaves_the_target(self):
        # Reviewer E17.
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            target = td / "elsewhere.json"
            body = json.dumps({"slug": SLUG, "main_sha": "a" * 40, "run_kind": "pipeline"})
            target.write_text(body)
            receipt = td / "eval" / "receipt.json"
            receipt.parent.mkdir()
            receipt.symlink_to(target)
            self.assertEqual(_imc().bind_existing(receipt, SLUG, "a" * 40, "ab" * 16), 1)
            self.assertFalse(receipt.is_symlink() or receipt.exists())
            self.assertEqual(target.read_text(), body)


class LandedRefuseOnceTest(unittest.TestCase):
    """T6: the tick's LANDED loop (extracted verbatim) with a refusing
    apply_verdict: refused once per receipt+verdict bytes, then held; a new
    receipt is judged again."""

    def _loop(self, td: Path, state: Path, calls: Path) -> None:
        text = (REPO / "scripts" / "catalog_loop.sh").read_text()
        start = text.index('for base in "$STATE/integrate" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT"; do')
        loop = text[start: text.index("\ndone\n", start) + 6]
        script = (f"set -u\nshopt -s nullglob\nSTATE={state}\nINTEGRATE_ROOT={td / 'none1'}\n"
                  f"INTEGRATE2_ROOT={td / 'none2'}\napply_refused=()\n"
                  f"apply_verdict() {{ printf '%s\\n' \"$1\" >> {calls}; apply_refused+=(\"$1\"); }}\n" + loop)
        subprocess.run(["bash", "-c", script], cwd=td, check=True, timeout=60)

    def test_an_i4_verdict_on_an_old_i3_card_is_refused_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / "scripts").symlink_to(REPO / "scripts")
            state = td / "state"
            (state / "integrate").mkdir(parents=True)
            calls = td / "calls"
            d = td / "eval" / "integrate" / "old-i3"
            d.mkdir(parents=True)
            (d / "receipt.json").write_text('{"main_sha": "a"}')
            (d / "VERDICT.json").write_text(json.dumps({"proposed_stage": "I4"}))
            (td / "data" / "stages").mkdir(parents=True)
            (td / "data" / "stages" / "old-i3.json").write_text(json.dumps({"integration_stage": "I3"}))
            (state / "integrate" / "LANDED_old-i3").write_text("sha\n")
            for _ in range(3):
                self._loop(td, state, calls)
            self.assertEqual(calls.read_text().split(), ["old-i3"], "refused more than once")
            self.assertTrue((state / "integrate" / "old-i3.landed-refused").is_file(), "the refusal was not recorded")
            (d / "receipt.json").write_text('{"main_sha": "b", "land_nonce": "ab"}')
            self._loop(td, state, calls)
            self.assertEqual(calls.read_text().split(), ["old-i3", "old-i3"], "a new receipt was not judged")


if __name__ == "__main__":
    unittest.main()
