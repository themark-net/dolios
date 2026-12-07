"""integrate hardening-2: registry main checks never read lane-editable paths.

Tester high #1 at d9ea8bb3: a lane's edit under its editable globs lands on
main even when its land check fails; the tick recheck (no PRE_MAIN) then ran
the check on main, read the lane's helper and recorded a nonce. Real lane,
bare remote, real apply, then the real integrate_main_recheck.py.
"""
from __future__ import annotations

import json
import os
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


if __name__ == "__main__":
    unittest.main()
