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
import signal
import stat
import time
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
from tests.test_integrate_main_check_export import _imc, SLEEP_CHECK, INTEGRATE
from tests.test_integrate_main_check_trust import RECEIPT, _grok
from tests._proc_reap import procs_for, reap, sandbox_ready, wait_sandbox_ready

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
                                 env=dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"), TMPDIR=str(td / "tmpx")))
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
        for rel in ("dolioslib/lane_graph.py", "scripts/main_checks/arize-phoenix.py", "data/main-checks.json",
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
            tag = f"dolios-mc-{SLUG}-" + hashlib.sha256(str(clone).encode()).hexdigest()[:8]
            mine = tmpx / f"{tag}.AAAAAA"
            other_slug = tmpx / (tag.replace(SLUG, SLUG + "x", 1) + ".BBBBBB")
            other_root = tmpx / f"dolios-mc-{SLUG}-00000000.CCCCCC"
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
                                 env=dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"), TMPDIR=str(td / "tmpx")))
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


SWEEP = REPO / "scripts" / "lane_dead_sweep.py"


def _systemctl(td: Path, answer: str, code: int) -> Path:
    path = td / "bin" / "systemctl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho \"$@\" >> '{td}/systemctl.calls'\necho {answer}\nexit {code}\n")
    path.chmod(0o755)
    return path


def _sweep(td: Path, dirs: list[str], systemctl: Path, now: float | None = None) -> str:
    argv = [sys.executable, str(SWEEP), "--systemctl", str(systemctl)]
    for d in dirs:
        argv += ["--dir", d]
    if now is not None:
        argv += ["--now", str(now)]
    out = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


class DeadLaneSweepTest(unittest.TestCase):
    """Tester #2: a SIGKILLed lane's dispatch marker blocked its relaunch."""

    @needs_sandbox
    def test_a_sigkilled_real_lane_is_cleared_and_relaunches(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            try:
                clone, _bare = _arize_repo(td, check=SLEEP_CHECK)
                (td / "cache" / "sleep").write_text("1")
                grok = td / "bin" / "grok"
                _grok(grok, "")
                env = _env_x(td, grok)
                (clone / "tmp").mkdir(exist_ok=True)
                (clone / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n")
                state = td / "loopstate" / "integrate"
                state.mkdir(parents=True, exist_ok=True)
                (state / f"{SLUG}.dispatched").write_text("loop-parent x\n")  # the tick's marker
                proc = subprocess.Popen(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1206"],
                                        cwd=clone, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
                try:
                    # The export dir is created before bwrap execs. Kill only once
                    # the sandboxed check is running, so --die-with-parent is armed.
                    deadline = time.monotonic() + 120
                    while not sandbox_ready(td) and time.monotonic() < deadline:
                        self.assertIsNone(proc.poll(), "the lane ended before its check")
                        time.sleep(0.05)
                    wait_sandbox_ready(td, timeout=max(0.0, deadline - time.monotonic()))
                finally:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                clear_at = time.monotonic() + 5
                left = procs_for(td)
                while left and time.monotonic() < clear_at:
                    time.sleep(0.05)
                    left = procs_for(td)
                self.assertEqual(left, [], "a sandboxed process still references the lane scratch")
                lane_marks = clone / "tmp" / "integrate"
                self.assertTrue((lane_marks / f"{SLUG}.dispatched").is_file())
                (td / "cache" / "sleep").unlink()
                blocked = _lane(clone, env)
                self.assertEqual(blocked.returncode, 2, "the premise: the stale marker blocks the relaunch")
                dirs = [f"integrate={state}", f"integrate={lane_marks}"]
                inactive = _systemctl(td, "inactive", 3)
                self.assertEqual(_sweep(td, dirs, inactive), "", "a fresh marker must be held")
                out = _sweep(td, dirs, inactive, now=time.time() + 3600)
                self.assertEqual(out.split(), ["dead-lane", "integrate", SLUG, "inactive"])
                self.assertIn(f"--user is-active dolios-lane-integrate-{SLUG}", (td / "systemctl.calls").read_text())
                self.assertFalse((state / f"{SLUG}.dispatched").exists())
                self.assertFalse((lane_marks / f"{SLUG}.dispatched").exists())
                self.assertEqual(len(list(lane_marks.glob(f"{SLUG}.dispatched.dead-*"))), 1, "the marker was not kept aside")
                run = _lane(clone, env)
                self.assertEqual(run.returncode, 0, run.stderr[-3000:])
                self.assertNotIn("already dispatched", run.stderr)
            finally:
                reap(td)

    def _marker(self, td: Path, age: float = 3600) -> Path:
        d = td / "st"
        d.mkdir(exist_ok=True)
        m = d / "s1.dispatched"
        m.write_text("loop-parent x\n")
        t = time.time() - age
        os.utime(m, (t, t))
        return d

    def test_holds(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            d = self._marker(td)
            self.assertEqual(_sweep(td, [f"eval={d}"], _systemctl(td, "active", 0)), "", "an active unit was cleared")
            self.assertEqual(_sweep(td, [f"eval={d}"], _systemctl(td, "activating", 0)), "")
            self.assertEqual(_sweep(td, [f"eval={d}"], td / "no-such-systemctl"), "", "no systemctl must hold")
            (d / "s1.done").write_text("")
            self.assertEqual(_sweep(td, [f"eval={d}"], _systemctl(td, "inactive", 3)), "", "a finished lane was swept")
            (d / "s1.done").unlink()
            live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "integrate_lane"])
            try:
                (d / "s1.pid").write_text(f"{live.pid}\n")
                self.assertEqual(_sweep(td, [f"eval={d}"], _systemctl(td, "inactive", 3)), "", "a live lane pid was swept")
            finally:
                live.kill()
                live.wait()
            self.assertEqual(_sweep(td, [f"eval={d}"], _systemctl(td, "inactive", 3)).split(),
                             ["dead-lane", "eval", "s1", "inactive"])
            self.assertTrue(list(d.glob("s1.dispatched.dead-*")))


class CacheBindTest(unittest.TestCase):
    """FU1: the sandbox sees only the tool-cache paths the registry lists."""

    PROBE = textwrap.dedent("""\
        import json, os, socket
        c = os.environ["DOLIOS_TOOL_CACHE"]
        seen = [r for r in ("tools/a/x", "tools/b/x", "gate", "sock") if os.path.exists(os.path.join(c, r))]
        print(json.dumps({"outcome": "pass" if seen == ["tools/a/x"] else ",".join(seen) or "none"}))
    """)

    def _run(self, td: Path, cache_spec):
        cache = td / "cache"
        for rel in ("tools/a/x", "tools/b/x", "gate"):
            (cache / rel).parent.mkdir(parents=True, exist_ok=True)
            (cache / rel).write_text("x")
        if not (cache / "sock").exists():
            import socket as _s
            srv = _s.socket(_s.AF_UNIX)
            here = os.getcwd()
            os.chdir(cache)  # relative bind: a long TMPDIR (pregate) exceeds sun_path
            try:
                srv.bind("sock")
            finally:
                os.chdir(here)
                srv.close()
        root = td / "repo"
        (root / "scripts" / "main_checks").mkdir(parents=True, exist_ok=True)
        (root / "scripts" / "main_checks" / "t.py").write_text(self.PROBE)
        spec = {"script": "scripts/main_checks/t.py", "timeout": 30,
                "sha256": hashlib.sha256(self.PROBE.encode()).hexdigest()}
        if cache_spec is not None:
            spec["cache"] = cache_spec
        old = dict(os.environ)
        try:
            os.environ["DOLIOS_TOOL_CACHE"] = str(cache)
            return _imc().run_check(root, "t", spec)
        finally:
            os.environ.clear()
            os.environ.update(old)

    @needs_sandbox
    def test_only_listed_cache_paths_are_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._run(Path(tmp), ["tools/a"]), (0, "check-pass"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._run(Path(tmp), None), (1, "check-outcome-not-pass"), "no list must bind nothing")

    def test_bad_cache_specs_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = os.path.realpath(tmp)
            os.makedirs(os.path.join(cache, "tools", "a"))
            os.symlink("/etc", os.path.join(cache, "tools", "esc"))
            cb = _imc().cache_binds
            self.assertEqual(cb(cache, None), [])
            self.assertEqual(cb(cache, ["tools/a"]), [os.path.join(cache, "tools/a")])
            for bad in (["../x"], ["/etc"], ["tools/../.."], ["tools/esc"], "tools/a", [1], ["a"] * 17):
                self.assertIsNone(cb(cache, bad), bad)
            # Tester C03: entries only the pattern refuses (all exist inside the cache).
            for rel in (".hidden", "a/b/c/d/e", "-x", "sp ace", "tools/.git"):
                os.makedirs(os.path.join(cache, rel), exist_ok=True)
                self.assertIsNone(cb(cache, [rel]), rel)


class HideSandboxSwitchTest(unittest.TestCase):
    """T3 pregate parity: DOLIOS_TEST_HIDE_SANDBOX=1 hides the absolute-path
    bwrap and pasta (disable-only: the check fails closed)."""

    def test_the_switch_hides_bwrap_and_pasta_and_the_check_fails_closed(self):
        probe = 'import json\nprint(json.dumps({"outcome": "pass"}))\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts" / "main_checks").mkdir(parents=True)
            (root / "scripts" / "main_checks" / "t.py").write_text(probe)
            spec = {"script": "scripts/main_checks/t.py", "timeout": 30,
                    "sha256": hashlib.sha256(probe.encode()).hexdigest()}
            old = dict(os.environ)
            try:
                os.environ["DOLIOS_TEST_HIDE_SANDBOX"] = "1"
                imc = _imc()
                self.assertIsNone(imc.bwrap_path())
                self.assertIsNone(imc.pasta_path())
                self.assertFalse(imc.sandbox_ok())
                self.assertEqual(imc.run_check(root, "t", spec), (2, "sandbox-unavailable"))
            finally:
                os.environ.clear()
                os.environ.update(old)


class RealTickLandedTest(unittest.TestCase):
    """FU6 (P15/P16): the real catalog_loop.sh tick, not an extracted loop.
    An I3 card whose I3 verdict is already applied is skipped (no apply, no
    refusal log); an old I3 card with an I4 verdict and an unrecorded nonce
    is refused once and recorded, and the next tick does not re-judge it."""

    def test_at_stage_skip_and_refuse_once_in_a_real_tick(self):
        from tests.test_catalog_loop_tick import build_repo, card, run_tick
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            cards = {s: card(s, integration_stage="I3", tier_ceiling="I4", evidence=["probe:local"])
                     for s in ("aa-at", "aa-old")}
            clone = build_repo(td, cards)
            for slug, stage in (("aa-at", "I3"), ("aa-old", "I4")):
                d = clone / "eval" / "integrate" / slug
                d.mkdir(parents=True)
                (d / "receipt.json").write_text(json.dumps({
                    "slug": slug, "run_kind": "pipeline", "main_sha": "0" * 40, "run_id": "main-check-x",
                    "outcome": "ok", "land_nonce": "ab" * 16}) + "\n")
                (d / "VERDICT.json").write_text(json.dumps({
                    "metric": "probe_score", "threshold": 1, "value": 1, "value_gate": "pass",
                    "modularity_gate": "pass", "proposed_stage": stage}) + "\n")
            git(clone, "add", "-A")
            git(clone, "commit", "-qm", "receipts")
            git(clone, "push", "-q", "origin", "HEAD:main")
            state = td / "state"
            (state / "integrate").mkdir(parents=True)
            for slug in ("aa-at", "aa-old"):
                (state / "integrate" / f"LANDED_{slug}").write_text("sha\n")
            proc, state, _wt, _log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-3000:])
            self.assertFalse((state / "apply-aa-at.log").exists(), "the at-stage card was re-judged (P15/P16)")
            self.assertTrue((state / "apply-aa-old.log").exists(), "the I4 verdict was never judged")
            once = state / "integrate" / "aa-old.landed-refused"
            self.assertTrue(once.is_file(), "the refusal was not recorded")
            (state / "apply-aa-old.log").unlink()
            proc2, state, _wt, _log = run_tick(td, clone)
            self.assertEqual(proc2.returncode, 0, (proc2.stdout + proc2.stderr)[-3000:])
            self.assertFalse((state / "apply-aa-old.log").exists(), "the refused verdict was re-judged on the next tick")



def _stale_lane_shape(td: Path, tracked_dirty: bool = False, untracked: bool = False):
    """What a parked real lane leaves (the live arize 03:02 shape): the loop
    and lane-root park markers, a worktree on bot/integrate-<slug>-1206 that
    is not on origin, holding only ignored dolioslib/__pycache__ and tmp/ notes."""
    from tests.test_integrate_land_card_conflict import _to_i2
    clone, bare = _to_i2(td)
    (td / "tmpx").mkdir(exist_ok=True)
    (td / "cache").mkdir(exist_ok=True)
    ign = clone / ".gitignore"
    body = ign.read_text() if ign.exists() else ""
    if "__pycache__/" not in body or "tmp/" not in body.split():
        ign.write_text(body + "__pycache__/\n*.pyc\ntmp/\n")
        git(clone, "add", ".gitignore")
        git(clone, "commit", "-qm", "ignore")
        git(clone, "push", "-q", "origin", "HEAD:main")
    lane_root = clone / "tmp" / "integrate"
    wt = lane_root / "wt" / SLUG
    wt.parent.mkdir(parents=True, exist_ok=True)
    git(clone, "worktree", "add", "-q", "-b", f"bot/integrate-{SLUG}-1206", str(wt), "origin/main")
    (wt / "dolioslib" / "__pycache__").mkdir(parents=True)
    (wt / "dolioslib" / "__pycache__" / "mod.cpython-312.pyc").write_bytes(b"\x00pyc")
    notes = wt / "tmp" / "ops" / "eval" / "integrate" / SLUG
    notes.mkdir(parents=True)
    (notes / "NOTES.md").write_text("lane notes worth keeping\n")
    (wt / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n")
    (clone / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n")
    if tracked_dirty:
        (wt / ".gitignore").write_text((wt / ".gitignore").read_text() + "# edited\n")
    if untracked:
        (wt / "stray.txt").write_text("unignored\n")
    for d in (lane_root,):
        (d / f"{SLUG}.parked").write_text("land failed\n")
        (d / f"{SLUG}.dispatched").write_text("pid 1\n")
    state = td / "loopstate" / "integrate"
    state.mkdir(parents=True)
    (state / f"{SLUG}.parked").write_text("land failed\n")
    (state / f"{SLUG}.dispatched").write_text("loop-parent x\n")
    old = time.time() - 10 * 3600
    os.utime(state / f"{SLUG}.parked", (old, old))
    return clone, bare, state, wt


def _park_retry(clone: Path, state: Path) -> list[str]:
    return subprocess.run(
        ["python3", str(REPO / "scripts" / "catalog_park_retry.py"), "--repo", str(clone),
         "--dir", f"integrate={state}", "--wt-root", f"integrate={clone / 'tmp' / 'integrate' / 'wt'}",
         "--history", str(state.parent / "h.tsv")],
        capture_output=True, text=True, env=dict(os.environ, DOLIOS_MAIN_GREEN="1"), check=True,
        timeout=120).stdout.splitlines()


class StaleIgnoredWorktreeTest(unittest.TestCase):
    """Live blocker (2026-12-06 03:02): park-retry held arize on
    dirty-worktree for ignored-only leftovers and the lane's stale removal
    refused them, so arize could never relaunch. Ignored-only now archives
    and removes; tracked or unignored dirt still holds."""

    def _archive(self, state: Path) -> Path:
        found = sorted(state.glob(f"stale-{SLUG}-bot_integrate-{SLUG}-1206-*.tar.gz"))
        self.assertEqual(len(found), 1, sorted(p.name for p in state.iterdir()))
        return found[0]

    def test_next_tick_reopens_archives_removes_and_relaunch_passes_the_worktree_step(self):
        import tarfile
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare, state, wt = _stale_lane_shape(td)
            remote = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "--verify", "-q",
                                     f"refs/heads/bot/integrate-{SLUG}-1206"], capture_output=True)
            self.assertNotEqual(remote.returncode, 0, "fixture: the branch must not be on origin")
            lines = _park_retry(clone, state)
            self.assertIn(f"retry integrate {SLUG} 1", lines)
            self.assertNotIn(f"hold integrate {SLUG} dirty-worktree", lines)
            arc = self._archive(state)
            self.assertEqual(stat.S_IMODE(arc.stat().st_mode), 0o600)
            with tarfile.open(arc) as tar:
                names = tar.getnames()
                manifest = tar.extractfile("STALE-WORKTREE-MANIFEST").read().decode()
                notes = tar.extractfile(f"tmp/ops/eval/integrate/{SLUG}/NOTES.md").read().decode()
            self.assertIn(f"tmp/ops/eval/integrate/{SLUG}/NOTES.md", names)
            self.assertIn(f"tmp/TICKET-{SLUG}.md", names)
            self.assertEqual(notes, "lane notes worth keeping\n")
            self.assertFalse([n for n in names if n.endswith(".pyc") or "__pycache__" in n], names)
            self.assertIn(f"branch bot/integrate-{SLUG}-1206", manifest)
            self.assertFalse(wt.exists(), "the stale worktree was not removed")
            git(clone, "rev-parse", "--verify", f"bot/integrate-{SLUG}-1206")  # local ref kept
            # Relaunch (the real lane, new day): the handshake re-opens the lane
            # park and the lane gets past the worktree step on -1207.
            env = _env_x(td, td / "bin" / "grok")
            env["DOLIOS_LOOP_STATE"] = str(state.parent)
            _grok_stub(td / "bin" / "grok")
            (clone / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n")
            run = subprocess.run(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1207"],
                                 cwd=clone, env=env, capture_output=True, text=True, timeout=180)
            out = run.stdout + run.stderr
            self.assertNotIn("worktree path exists", out)
            self.assertNotIn("already dispatched", out)
            self.assertTrue((clone / "tmp" / "integrate" / f"{SLUG}.parked.1").is_file(), out[-2000:])
            self.assertEqual(subprocess.run(["git", "-C", str(clone), "rev-parse", "--verify", "-q",
                                             f"bot/integrate-{SLUG}-1207"], capture_output=True).returncode, 0, out[-3000:])

    def test_lane_stale_removal_archives_ignored_only(self):
        """The lane path alone (park-retry already re-opened the loop park,
        but the worktree is still there): remove_stale_wt archives it."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            (state / f"{SLUG}.parked").rename(state / f"{SLUG}.parked.1")
            (state / f"{SLUG}.dispatched").unlink()
            (state / f"{SLUG}.retry-count").write_text("1\n")
            env = _env_x(td, td / "bin" / "grok")
            env["DOLIOS_LOOP_STATE"] = str(state.parent)
            _grok_stub(td / "bin" / "grok")
            run = subprocess.run(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1206"],
                                 cwd=clone, env=env, capture_output=True, text=True, timeout=180)
            out = run.stdout + run.stderr
            self.assertNotIn("worktree path exists", out)
            self._archive(state)
            git(clone, "rev-parse", "--verify", f"bot/integrate-{SLUG}-1206")

    def test_tracked_and_unignored_dirt_still_hold(self):
        for kw in ({"tracked_dirty": True}, {"untracked": True}):
            with self.subTest(**kw), tempfile.TemporaryDirectory() as tmp:
                td = Path(tmp)
                clone, _bare, state, wt = _stale_lane_shape(td, **kw)
                self.assertIn(f"hold integrate {SLUG} dirty-worktree", _park_retry(clone, state))
                self.assertTrue(wt.exists())
                self.assertTrue((state / f"{SLUG}.parked").exists())
                self.assertFalse(list(state.glob("stale-*")))
                (state / f"{SLUG}.parked").rename(state / f"{SLUG}.parked.1")
                (state / f"{SLUG}.dispatched").unlink()
                (state / f"{SLUG}.retry-count").write_text("1\n")
                env = _env_x(td, td / "bin" / "grok")
                env["DOLIOS_LOOP_STATE"] = str(state.parent)
                _grok_stub(td / "bin" / "grok")
                run = subprocess.run(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1206"],
                                     cwd=clone, env=env, capture_output=True, text=True, timeout=180)
                self.assertIn("worktree path exists", run.stdout + run.stderr)
                self.assertTrue(wt.exists())
                self.assertFalse(list(state.glob("stale-*")))

    def test_unsafe_worktree_is_not_archived(self):
        """A worktree on a branch outside bot/integrate-<slug>-MMDD holds."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            git(wt, "checkout", "-q", "-b", "feature/other")
            self.assertIn(f"hold integrate {SLUG} stale-worktree-unsafe", _park_retry(clone, state))
            self.assertTrue(wt.exists())
            self.assertFalse(list(state.glob("stale-*")))



class StaleArchiveLimitsTest(unittest.TestCase):
    """Tester B1 + should-fix 1/2/3/5 (0fa43514): the archive is lane-controlled
    input read by the uncaged loop. Over a limit, a nested repo or a hardlink
    holds with nothing archived and nothing removed; files stream; one slug's
    exception never stops another; partial archives never get the final name."""

    def _hold(self, td: Path, plant, reason: str):
        clone, _bare, state, wt = _stale_lane_shape(td)
        plant(wt)
        self.assertIn(f"hold integrate {SLUG} {reason}", _park_retry(clone, state))
        self.assertTrue(wt.exists(), "the worktree was removed")
        self.assertTrue((state / f"{SLUG}.parked").exists())
        self.assertFalse(list(state.glob("stale-*")) + list(state.glob(".stale-tmp-*")))
        return clone, state, wt

    def test_sparse_1g_file_holds_fast_without_reading_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            with open(wt / "tmp" / "big.bin", "wb") as fh:
                fh.truncate(1 << 30)
            probe = ("import resource,subprocess,sys;"
                     "r=subprocess.run(sys.argv[1:],capture_output=True,text=True);"
                     "print(r.stdout);print('MAXRSS',resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)")
            cmd = ["python3", str(REPO / "scripts" / "catalog_park_retry.py"), "--repo", str(clone),
                   "--dir", f"integrate={state}", "--wt-root", f"integrate={clone / 'tmp' / 'integrate' / 'wt'}",
                   "--history", str(state.parent / "h.tsv")]
            t0 = time.time()
            r = subprocess.run(["python3", "-c", probe, *cmd], capture_output=True, text=True, timeout=120,
                               env=dict(os.environ, DOLIOS_MAIN_GREEN="1"))
            self.assertLess(time.time() - t0, 20)
            self.assertIn(f"hold integrate {SLUG} stale-worktree-oversize", r.stdout)
            maxrss_kb = int(r.stdout.rsplit("MAXRSS", 1)[1].split()[0])
            self.assertLess(maxrss_kb, 200 * 1024, "the loop read the sparse file into memory")
            self.assertTrue(wt.exists())
            self.assertFalse(list(state.glob("stale-*")) + list(state.glob(".stale-tmp-*")))

    def test_per_file_cap(self):
        def plant(wt):
            with open(wt / "tmp" / "nine.bin", "wb") as fh:
                fh.truncate(9 << 20)
        with tempfile.TemporaryDirectory() as tmp:
            self._hold(Path(tmp), plant, "stale-worktree-oversize")

    def test_total_cap(self):
        def plant(wt):
            for i in range(5):
                with open(wt / "tmp" / f"seven{i}.bin", "wb") as fh:
                    fh.truncate(7 << 20)
        with tempfile.TemporaryDirectory() as tmp:
            self._hold(Path(tmp), plant, "stale-worktree-oversize")

    def test_file_count_cap(self):
        def plant(wt):
            d = wt / "tmp" / "many"
            d.mkdir()
            for i in range(2001):
                (d / f"f{i}").write_bytes(b"")
        with tempfile.TemporaryDirectory() as tmp:
            self._hold(Path(tmp), plant, "stale-worktree-oversize")

    def test_nested_repo_dir_and_file_hold(self):
        def plant_dir(wt):
            subprocess.run(["git", "init", "-q", str(wt / "tmp" / "upstream")], check=True)
            (wt / "tmp" / "upstream" / "work.txt").write_text("not on any remote\n")

        def plant_file(wt):
            d = wt / "tmp" / "linked"
            d.mkdir()
            (d / ".git").write_text("gitdir: /nowhere\n")
        for plant in (plant_dir, plant_file):
            with self.subTest(plant.__name__), tempfile.TemporaryDirectory() as tmp:
                self._hold(Path(tmp), plant, "stale-worktree-nested-repo")

    def test_hardlink_holds(self):
        def plant(wt):
            os.link(wt / "tmp" / f"TICKET-{SLUG}.md", wt / "tmp" / "hard.md")
        with tempfile.TemporaryDirectory() as tmp:
            self._hold(Path(tmp), plant, "stale-worktree-hardlink")

    def test_temp_name_sweep_and_retention(self):
        import tarfile
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            old = time.time() - 3600
            stale_tmp = state / f".stale-tmp-{SLUG}-1-99999.tar.gz"
            stale_tmp.write_bytes(b"partial")
            os.utime(stale_tmp, (old, old))
            fresh_other = state / ".stale-tmp-other-slug-1-1.tar.gz"
            fresh_other.write_bytes(b"x")
            for i in range(25):
                f = state / f"stale-{SLUG}-bot_integrate-{SLUG}-0101-{1000 + i}.tar.gz"
                f.write_bytes(b"old")
                os.utime(f, (old - 1000 + i, old - 1000 + i))
            self.assertIn(f"retry integrate {SLUG} 1", _park_retry(clone, state))
            self.assertFalse(stale_tmp.exists(), "our stale temp was not swept")
            self.assertTrue(fresh_other.exists(), "another slug's temp was touched")
            self.assertEqual(list(state.glob(f".stale-tmp-{SLUG}-*")), [])
            arcs = sorted(state.glob(f"stale-{SLUG}-bot_*.tar.gz"))
            self.assertEqual(len(arcs), 20)
            new = sorted(state.glob(f"stale-{SLUG}-bot_integrate-{SLUG}-1206-*.tar.gz"))
            self.assertEqual(len(new), 1)
            with tarfile.open(new[0]) as tar:
                self.assertIn(f"tmp/ops/eval/integrate/{SLUG}/NOTES.md", tar.getnames())

    def test_one_slug_exception_does_not_stop_the_next(self):
        sys.path.insert(0, str(REPO / "scripts"))
        import catalog_park_retry as cpr
        from tests.test_catalog_park_retry import make_repo, park
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            state = td / "loop" / "eval"
            now = time.time()
            park(state, "aa-boom", "run_tests failed", 3, now)
            park(state, "bb-ok", "run_tests failed", 3, now)
            real = cpr._tree_state

            def boom(kind, slug, wt):
                if slug == "aa-boom":
                    raise MemoryError("planted")
                return real(kind, slug, wt)
            old_env = os.environ.get("DOLIOS_MAIN_GREEN")
            os.environ["DOLIOS_MAIN_GREEN"] = "1"
            cpr._tree_state = boom
            try:
                lines = cpr.run(repo, [("eval", state)], td / "loop" / "h.tsv", now, 2, 2.0)
            finally:
                cpr._tree_state = real
                if old_env is None:
                    os.environ.pop("DOLIOS_MAIN_GREEN", None)
                else:
                    os.environ["DOLIOS_MAIN_GREEN"] = old_env
            self.assertIn("hold eval aa-boom error-MemoryError", lines)
            self.assertIn("retry eval bb-ok 1", lines)
            self.assertTrue((state / "aa-boom.parked").exists())



def _swa():
    sys.path.insert(0, str(REPO / "scripts"))
    import stale_wt_archive
    return stale_wt_archive


def _lane_env(td: Path, state: Path) -> dict:
    env = _env_x(td, td / "bin" / "grok")
    env["DOLIOS_LOOP_STATE"] = str(state.parent)
    _grok_stub(td / "bin" / "grok")
    return env


def _lane_relaunch(td: Path, clone: Path, state: Path, env: dict) -> str:
    (state / f"{SLUG}.parked").rename(state / f"{SLUG}.parked.1")
    (state / f"{SLUG}.dispatched").unlink()
    (state / f"{SLUG}.retry-count").write_text("1\n")
    run = subprocess.run(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1207"],
                         cwd=clone, env=env, capture_output=True, text=True, timeout=180)
    return run.stdout + run.stderr


class StaleRemovalSafetyTest(unittest.TestCase):
    """Reviewer B1/B2/S1 (0fa43514): no --force (git re-checks dirt made after
    classify), an archive failure removes nothing, and the archive refuses
    planted links and leaves no partial file."""

    def test_b1_dirt_after_archive_is_refused_by_git_in_park_retry(self):
        swa = _swa()
        import catalog_park_retry as cpr
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            real = cpr.stale_wt_archive.archive

            def archive_then_dirty(w, d, slug, now):
                out = real(w, d, slug, now)
                (w / "late.txt").write_text("unignored, made after classify\n")
                return out
            cpr.stale_wt_archive.archive = archive_then_dirty
            os.environ["DOLIOS_MAIN_GREEN"] = "1"
            try:
                lines = cpr.run(clone, [("integrate", state)], state.parent / "h.tsv", time.time(), 2, 2.0,
                                {"integrate": clone / "tmp" / "integrate" / "wt"})
            finally:
                cpr.stale_wt_archive.archive = real
                os.environ.pop("DOLIOS_MAIN_GREEN", None)
            self.assertIn(f"hold integrate {SLUG} worktree-remove-failed", lines)
            self.assertTrue((wt / "late.txt").is_file(), "git --force removed a dirty worktree")
            self.assertTrue((state / f"{SLUG}.parked").exists())
            del swa

    def test_b1_dirt_after_archive_is_refused_by_git_in_the_lane(self):
        """A python3 shim dirties the tree right after the lane's archive call."""
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            env = _lane_env(td, state)
            real_py = shutil.which("python3")
            shim = td / "bin" / "python3"
            shim.write_text(f"""#!/bin/sh
"{real_py}" "$@"; rc=$?
case "$*" in *stale_wt_archive.py*--archive-dir*) echo late > "{wt}/late.txt" ;; esac
exit $rc
""")
            shim.chmod(0o755)
            out = _lane_relaunch(td, clone, state, env)
            self.assertTrue((wt / "late.txt").is_file(), "the lane removed a dirty worktree: " + out[-1500:])
            self.assertIn("worktree path exists", out)

    def test_b2_archive_failure_removes_nothing_in_park_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            now = str(int(time.time()))
            (state / f"stale-{SLUG}-bot_integrate-{SLUG}-1206-{now}.tar.gz").symlink_to(td / "elsewhere")
            lines = subprocess.run(
                ["python3", str(REPO / "scripts" / "catalog_park_retry.py"), "--repo", str(clone),
                 "--dir", f"integrate={state}", "--wt-root", f"integrate={clone / 'tmp' / 'integrate' / 'wt'}",
                 "--history", str(state.parent / "h.tsv"), "--now", now],
                capture_output=True, text=True, env=dict(os.environ, DOLIOS_MAIN_GREEN="1"), check=True,
                timeout=120).stdout.splitlines()
            self.assertIn(f"hold integrate {SLUG} archive-failed", lines)
            self.assertTrue(wt.is_dir(), "the worktree was removed after a failed archive")
            self.assertFalse((td / "elsewhere").exists())
            self.assertEqual(list(state.glob(".stale-tmp-*")), [])

    def test_b2_archive_failure_removes_nothing_in_the_lane(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            env = _lane_env(td, state)
            (wt / "tmp" / "unreadable.md").write_text("x\n")
            (wt / "tmp" / "unreadable.md").chmod(0)
            try:
                out = _lane_relaunch(td, clone, state, env)
            finally:
                (wt / "tmp" / "unreadable.md").chmod(0o600)
            self.assertTrue(wt.is_dir(), "the lane removed the worktree after a failed archive: " + out[-1500:])
            self.assertIn("worktree path exists", out)
            self.assertEqual(list(state.glob("stale-*")) + list(state.glob(".stale-tmp-*")), [])

    def test_s1_planted_links_and_partial_cleanup(self):
        swa = _swa()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            _clone, _bare, _state, wt = _stale_lane_shape(td)
            outside = td / "outside"
            outside.write_text("keep\n")
            now = 1700000000
            dest_dir = td / "arch"
            dest_dir.mkdir()
            final = dest_dir / f"stale-{SLUG}-bot_integrate-{SLUG}-1206-{now}.tar.gz"
            # A5: a link planted at the final name and at our temp name.
            final.symlink_to(outside)
            with self.assertRaises(OSError):
                swa.archive(wt, dest_dir, SLUG, now)
            self.assertEqual(outside.read_text(), "keep\n")
            final.unlink()
            tmpname = dest_dir / f".stale-tmp-{SLUG}-{now}-{os.getpid()}.tar.gz"
            tmpname.symlink_to(outside)
            with self.assertRaises(OSError):
                swa.archive(wt, dest_dir, SLUG, now)
            self.assertEqual(outside.read_text(), "keep\n")
            self.assertTrue(tmpname.is_symlink(), "a planted link was replaced")
            tmpname.unlink()
            # A6: a symlinked archive dir.
            link_dir = td / "linkdir"
            link_dir.symlink_to(dest_dir)
            with self.assertRaises(OSError):
                swa.archive(wt, link_dir, SLUG, now)
            self.assertEqual(sorted(p.name for p in dest_dir.iterdir()), [])
            # A7: a failure mid-write leaves no final file and no temp.
            real_plan = swa.plan
            swa.plan = lambda w: [(rel, size + 1) for rel, size in real_plan(w)]
            try:
                with self.assertRaises(OSError):
                    swa.archive(wt, dest_dir, SLUG, now)
            finally:
                swa.plan = real_plan
            self.assertEqual(sorted(p.name for p in dest_dir.iterdir()), [])

    def test_fu8_directory_swapped_for_a_symlink_is_refused(self):
        swa = _swa()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            _clone, _bare, _state, wt = _stale_lane_shape(td)
            secret = td / "secret"
            secret.mkdir()
            (secret / "a.txt").write_text("abc")
            (wt / "tmp" / "sw").symlink_to(secret)
            real_plan = swa.plan
            swa.plan = lambda w: [("tmp/sw/a.txt", 3)]
            try:
                with self.assertRaises(OSError):
                    swa.archive(wt, td / "arch", SLUG, 1700000000)
            finally:
                swa.plan = real_plan
            self.assertEqual(sorted(p.name for p in (td / "arch").iterdir()), [])



class TesterProbeMutantTest(unittest.TestCase):
    """Tester probe-only mutants at 0fa43514: A03 (archiver follows links),
    A05 (loose lane-branch pattern), S05 (sweep follows a symlinked marker)."""

    def test_a03_ignored_symlinks_are_not_archived_or_followed(self):
        import tarfile
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, state, wt = _stale_lane_shape(td)
            secret = td / "secret.txt"
            secret.write_text("outside the worktree\n")
            (wt / "tmp" / "link.md").symlink_to(secret)
            self.assertIn(f"retry integrate {SLUG} 1", _park_retry(clone, state))
            arcs = sorted(state.glob(f"stale-{SLUG}-*.tar.gz"))
            self.assertEqual(len(arcs), 1)
            with tarfile.open(arcs[0]) as tar:
                names = tar.getnames()
                blobs = [tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()]
            self.assertNotIn("tmp/link.md", names)
            self.assertFalse([b for b in blobs if b"outside the worktree" in b])

    def test_a05_branch_must_be_exactly_bot_kind_slug_mmdd(self):
        for branch in (f"bot/integrate-{SLUG}-12060", f"bot/integrate-{SLUG}-1206-x", f"bot/integrate-{SLUG}x-1206",
                       f"xbot/integrate-{SLUG}-1206", f"bot/eval-{SLUG}-1206"):
            with self.subTest(branch=branch), tempfile.TemporaryDirectory() as tmp:
                td = Path(tmp)
                clone, _bare, state, wt = _stale_lane_shape(td)
                git(wt, "checkout", "-q", "-b", branch)
                self.assertIn(f"hold integrate {SLUG} stale-worktree-unsafe", _park_retry(clone, state))
                self.assertTrue(wt.exists())
                self.assertFalse(list(state.glob("stale-*")))

    def test_s05_sweep_does_not_follow_a_symlinked_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            d = td / "state" / "integrate"
            d.mkdir(parents=True)
            target = td / "real-marker"
            target.write_text("pid 999999999\n")
            old = time.time() - 86400
            os.utime(target, (old, old))
            (d / "lane-x.dispatched").symlink_to(target)
            ctl = _systemctl(td, "inactive", 3)
            out = _sweep(td, [f"integrate={d}"], ctl)
            self.assertNotIn("dead-lane", out)
            self.assertTrue((d / "lane-x.dispatched").is_symlink())
            self.assertEqual(target.read_text(), "pid 999999999\n")
            # Control: the same marker as a regular file is swept.
            (d / "lane-x.dispatched").unlink()
            (d / "lane-x.dispatched").write_text("pid 999999999\n")
            os.utime(d / "lane-x.dispatched", (old, old))
            self.assertIn("dead-lane integrate lane-x", _sweep(td, [f"integrate={d}"], ctl))


def _grok_stub(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)


if __name__ == "__main__":
    unittest.main()
