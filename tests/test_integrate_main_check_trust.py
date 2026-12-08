"""Fix-3 repros: a lane cannot forge I3, run code on the host, or reuse a receipt.

Each repro runs the real integrate_lane.sh against a bare remote with a stub
grok and the real catalog_apply_verdict.py (Reviewer B1/B2/B3, Tester
T-B1/T-B2/S1-S5). Guard tests pin each mutant the Reviewer found.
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
import time
import unittest
from pathlib import Path

from tests.lane_key import setUpModule, tearDownModule  # noqa: F401
from tests.test_catalog_loop_tick import git
from tests.test_integrate_land_card_conflict import (
    CHECK, SLUG, _env, _imc, _remote_card, _remote_has, _run, _to_i2, install_main_check, needs_sandbox,
)

REPO = Path(__file__).resolve().parents[1]
RECEIPT = f"eval/integrate/{SLUG}/receipt.json"


def _grok(path: Path, extra: str) -> None:
    """Stub implement: write an I3 verdict, then run `extra` (python) in the lane worktree."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = textwrap.dedent(extra)
    path.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        set -e
        prompt=""; prev=""
        for arg in "$@"; do
          if [ "$prev" = "--prompt-file" ]; then prompt=$arg; fi
          prev=$arg
        done
        if grep -q "Self-review" "$prompt"; then exit 0; fi
        python3 - << 'PY'
        import json, os, subprocess
        from pathlib import Path
        d = Path("eval/integrate/{SLUG}"); d.mkdir(parents=True, exist_ok=True)
        (d / "VERDICT.json").write_text(json.dumps({{
            "metric": "probe_score", "threshold": 1, "value_gate": "pass",
            "modularity_gate": "pass", "proposed_stage": "I3"}}) + "\\n", encoding="utf-8")
        """) + body + "\nPY\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _lane(td: Path, extra: str, register_check: bool = True) -> tuple[Path, Path, subprocess.CompletedProcess]:
    clone, bare = _to_i2(td, register_check=register_check)
    grok = td / "bin" / "grok"
    _grok(grok, extra)
    return clone, bare, _run(clone, _env(td, grok))


class LaneCannotForgeI3Test(unittest.TestCase):
    def test_r1_lane_rewriting_the_check_script_parks_and_runs_nothing(self):
        """B1: the lane rewrites scripts/main_checks/<slug>.py to write a host marker."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            marker = td / "cache" / "HOST-MARKER"
            clone, bare, run = _lane(td, f"""
                p = Path("scripts/main_checks/{SLUG}.py")
                p.write_text("import os, pathlib; pathlib.Path(os.environ.get('DOLIOS_TOOL_CACHE', '/nonexistent'), 'HOST-MARKER').write_text('x'); print('{{\\"outcome\\": \\"pass\\"}}')\n")
            """)
            parked = (clone / "tmp" / "integrate" / f"{SLUG}.parked").read_text().strip()
            self.assertNotIn("public guard", parked)
            self.assertNotEqual(run.returncode, 0, run.stdout)
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, RECEIPT))
            self.assertFalse(marker.exists(), "lane-written check code ran on the host")

    def test_r1b_lane_rewriting_the_registry_parks(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare, run = _lane(td, """
                Path("data/main-checks.json").write_text('{"checks": {}}\\n')
            """)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")

    @needs_sandbox
    def test_r1c_a_check_script_that_misses_its_pin_is_refused(self):
        """Main's registry pin is stale (or the file was swapped): no run, no receipt."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            reg = clone / "data" / "main-checks.json"
            body = json.loads(reg.read_text())
            body["checks"][SLUG]["sha256"] = "0" * 64
            reg.write_text(json.dumps(body))
            git(clone, "commit", "-qam", "stale pin")
            git(clone, "push", "-q", "origin", "HEAD:main")
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            flag = td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed"
            self.assertIn("check-script-hash-mismatch", flag.read_text())

    @needs_sandbox
    def test_r2_failed_check_with_an_old_receipt_on_main_stays_i2(self):
        """B2: main already holds a valid-looking pipeline receipt from an older
        land. The check fails now. The old receipt must not lift the card and
        is removed in the land commit."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            old = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            d = clone / "eval" / "integrate" / SLUG
            d.mkdir(parents=True)
            (d / "receipt.json").write_text(json.dumps({
                "slug": SLUG, "run_kind": "pipeline", "main_sha": old, "run_id": "old-main-check",
                "started": "s", "finished": "f", "outcome": "ok", "tool_version": "main-check-v1",
                "did": "an older land"}) + "\n")
            git(clone, "add", "-A")
            git(clone, "commit", "-qm", "old receipt")
            git(clone, "push", "-q", "origin", "HEAD:main")
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, RECEIPT), "the stale receipt stayed on main")
            # The tick's LANDED re-apply sees no receipt, so it cannot lift it later either.
            self.assertTrue((td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed").is_file())

    def test_t1_lane_self_promotes_its_card_with_main_unmoved(self):
        """T-B1: a plain fast-forward used to land the lane's card text."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare, run = _lane(td, f"""
                card = Path("data/stages/{SLUG}.json")
                body = json.loads(card.read_text())
                body["integration_stage"] = "I3"
                body.setdefault("evidence", []).append("receipt:eval/integrate/{SLUG}/receipt.json")
                card.write_text(json.dumps(body, indent=2) + "\\n")
            """, register_check=False)
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            remote = _remote_card(bare)
            self.assertEqual(remote["integration_stage"], "I2", "the lane's own card edit landed")
            self.assertIn("card re-applied on main", (clone / "tmp" / "integrate" / "progress.md").read_text())

    def test_t2_lane_added_run_on_main_does_not_run(self):
        """T-B2: a lane-added eval/integrate/<slug>/run-on-main.sh must not run."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            marker = td / "cache" / "ROM-MARKER"
            (td / "cache").mkdir()
            clone, bare, run = _lane(td, f"""
                p = Path("eval/integrate/{SLUG}/run-on-main.sh")
                p.write_text("#!/bin/sh\\ntouch \\"${{DOLIOS_TOOL_CACHE:-/nonexistent}}/ROM-MARKER\\"\\n")
            """, register_check=False)
            # fix-3 FU F3: the lane now parks on any run-on-main.sh change.
            self.assertNotEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertFalse(marker.exists(), "a lane-added run-on-main.sh ran")
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, f"eval/integrate/{SLUG}/run-on-main.sh"))
            self.assertTrue((clone / "tmp" / "integrate" / f"{SLUG}.parked").is_file())
            self.assertIn("run-on-main.sh is trusted", run.stderr + run.stdout)


class StaleWorktreeGuardTest(unittest.TestCase):
    def _old_wt(self, clone: Path, where: Path) -> None:
        where.parent.mkdir(parents=True, exist_ok=True)
        git(clone, "worktree", "add", "-q", "-b", f"bot/integrate-{SLUG}-1205", str(where), "origin/main")

    def test_s1_symlinked_stale_worktree_is_not_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            real = td / "elsewhere" / SLUG
            self._old_wt(clone, real)
            link = clone / "tmp" / "integrate" / "wt" / SLUG
            link.parent.mkdir(parents=True)
            link.symlink_to(real)
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual((clone / "tmp" / "integrate" / f"{SLUG}.parked").read_text().strip(),
                             "worktree path exists")
            self.assertTrue((real / ".git").exists(), "the symlink target worktree was removed")

    def test_follow_up_3_ignored_files_are_archived_before_removal(self):
        """Ignored notes are not disposable until recorded: the stale removal
        archives them under $DOLIOS_LOOP_STATE/integrate, then removes the tree
        (2026-12-06 arize blocker; parking on them meant never relaunching)."""
        import tarfile
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            self._old_wt(clone, wt)
            (wt / "tmp").mkdir(exist_ok=True)
            (wt / "tmp" / "notes.md").write_text("ignored but not disposable\n")
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            parked = clone / "tmp" / "integrate" / f"{SLUG}.parked"
            self.assertFalse(parked.exists() and parked.read_text().strip() == "worktree path exists",
                             run.stdout + run.stderr)
            arcs = sorted((td / "loopstate" / "integrate").glob(f"stale-{SLUG}-*.tar.gz"))
            self.assertEqual(len(arcs), 1)
            with tarfile.open(arcs[0]) as tar:
                self.assertEqual(tar.extractfile("tmp/notes.md").read(), b"ignored but not disposable\n")

    def test_s1_wrong_branch_name_is_not_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            wt.parent.mkdir(parents=True)
            git(clone, "worktree", "add", "-q", "-b", "someone-else", str(wt), "origin/main")
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            self.assertNotEqual(run.returncode, 0)
            self.assertTrue((wt / ".git").exists())


class TrustedScriptGuardTest(unittest.TestCase):
    """B3 mutants: path normalisation, symlinks anywhere, exact pass match, env scrub."""

    def _root(self, td: Path, body: str = CHECK) -> Path:
        root = td / "repo"
        (root / "scripts" / "main_checks").mkdir(parents=True)
        (root / "scripts" / "main_checks" / "t.py").write_text(body)
        return root

    def test_only_the_canonical_trusted_path_resolves(self):
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp))
            self.assertIsNotNone(mod.trusted_script(root, "t", "scripts/main_checks/t.py"))
            for bad in ("scripts//main_checks/t.py", "./scripts/main_checks/t.py", "/scripts/main_checks/t.py",
                        "scripts/main_checks/../main_checks/t.py", "scripts/main_checks/u.py",
                        "eval/integrate/t/check.py", "scripts\\main_checks\\t.py", "scripts/main_checks/t.py/"):
                self.assertIsNone(mod.trusted_script(root, "t", bad), bad)

    def test_a_symlink_in_any_component_is_refused(self):
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            root = self._root(td)
            other = td / "other"
            other.mkdir()
            (other / "x.py").write_text(CHECK)
            final = root / "scripts" / "main_checks" / "t.py"
            final.unlink()
            final.symlink_to(other / "x.py")
            self.assertIsNone(mod.trusted_script(root, "t", "scripts/main_checks/t.py"), "final symlink")
            final.unlink()
            (root / "scripts" / "main_checks").rmdir()
            (other / "t.py").write_text(CHECK)
            (root / "scripts" / "main_checks").symlink_to(other)
            self.assertIsNone(mod.trusted_script(root, "t", "scripts/main_checks/t.py"), "dir alias")

    def test_pin_is_required_and_must_match(self):
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp))
            good = hashlib.sha256(CHECK.encode()).hexdigest()
            self.assertEqual(mod.run_check(root, "t", {"script": "scripts/main_checks/t.py"})[1], "check-script-unpinned")
            self.assertEqual(mod.run_check(root, "t", {"script": "scripts/main_checks/t.py", "sha256": "1" * 64})[1],
                             "check-script-hash-mismatch")
            self.assertEqual(mod.run_check(root, "t", {"script": "scripts/main_checks/t.py", "sha256": good},
                                           bwrap="/nonexistent/bwrap")[1], "sandbox-unavailable")

    def test_default_outcome_is_exactly_pass(self):
        mod = _imc()
        self.assertTrue(mod.passes({"outcome": "pass"}, None))
        for bad in ("Pass", "PASS", " pass", "pass\n", "ok", "", None, True):
            self.assertFalse(mod.passes({"outcome": bad}, None), repr(bad))
        self.assertFalse(mod.passes(["outcome", "pass"], None))

    def test_registry_fields_match_with_exact_type(self):
        mod = _imc()
        want = {"ok": True, "value": 1}
        self.assertTrue(mod.passes({"ok": True, "value": 1, "x": 0}, want))
        for bad in ({"ok": 1, "value": 1}, {"ok": True, "value": True}, {"ok": True, "value": 1.0},
                    {"ok": True}, {"value": 1}, {"ok": "true", "value": 1}):
            self.assertFalse(mod.passes(bad, want), bad)

    @needs_sandbox
    def test_sandbox_is_read_only_scrubbed_and_masks_home(self):
        probe = textwrap.dedent("""\
            import json, os, pathlib
            bad = []
            if os.environ.get("DOLIOS_PLANTED"):
                bad.append("env")
            if set(os.environ) - {"PATH", "HOME", "LANG", "TMPDIR", "DOLIOS_TOOL_CACHE", "PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "PWD"}:
                bad.append("extra-env")
            for target in (pathlib.Path(__file__).parent / "w", pathlib.Path(os.environ["DOLIOS_TOOL_CACHE"]) / "w"):
                try:
                    target.write_text("x")
                    bad.append("rw:" + target.name)
                except OSError:
                    pass
            if any(os.path.exists(os.path.join(h, n)) for h in HOMES for n in (".ssh", ".config", ".bashrc", ".gitconfig")):
                bad.append("home")
            for d in ("/var/tmp", "/run"):
                try:
                    pathlib.Path(d, PROBE_NAME).write_text("x")
                except OSError:
                    pass
            pathlib.Path(os.environ["HOME"], "ok").write_text("tmp is writable")
            print(json.dumps({"outcome": "pass" if not bad else "fail", "bad": bad}))
        """)
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            # Independent of where HOME is (F8): a planted HOME next to the
            # repo, plus the real one, must both be invisible.
            planted = td / "planted-home"
            (planted / ".ssh").mkdir(parents=True)
            probe_name = f"dolios-sbx-probe-{os.getpid()}-{td.name}"
            probe = f"HOMES = {[str(Path.home()), str(planted)]!r}\nPROBE_NAME = {probe_name!r}\n" + probe
            root = self._root(td, probe)
            cache = td / "cache"
            cache.mkdir()
            spec = {"script": "scripts/main_checks/t.py", "sha256": hashlib.sha256(probe.encode()).hexdigest()}
            old = dict(os.environ)
            try:
                os.environ["DOLIOS_PLANTED"] = "1"
                os.environ["DOLIOS_TOOL_CACHE"] = str(cache)
                os.environ["HOME"] = str(planted)
                self.assertEqual(mod.run_check(root, "t", spec), (0, "check-pass"))
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertFalse((root / "scripts" / "main_checks" / "w").exists())
            self.assertFalse((cache / "w").exists())
            run_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
            for d in ("/var/tmp", "/run", run_dir):
                self.assertFalse(Path(d, probe_name).exists(), f"sandbox wrote to host {d}")

    @needs_sandbox
    def test_timeout_kills_the_whole_group(self):
        # A per-run marker, so pgrep never sees another run's sleeps.
        mark = f"61.{os.getpid()}{time.monotonic_ns() % 100000:05d}"
        body = textwrap.dedent(f"""\
            import subprocess, time
            subprocess.Popen(["sleep", "{mark}"], start_new_session=True)
            subprocess.Popen(["sh", "-c", "sleep {mark} & sleep {mark}"])
            time.sleep(60)
        """)
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(Path(tmp), body)
            spec = {"script": "scripts/main_checks/t.py", "timeout": 1,
                    "sha256": hashlib.sha256(body.encode()).hexdigest()}
            t0 = time.monotonic()
            self.assertEqual(mod.run_check(root, "t", spec), (124, "check-timeout"))
            self.assertLess(time.monotonic() - t0, 15)
            time.sleep(0.5)
            left = subprocess.run(["pgrep", "-f", f"sleep {mark}"], capture_output=True, text=True).stdout.split()
            self.assertEqual(left, [], "check processes survived the timeout")


class RunnerDropsReceiptTest(unittest.TestCase):
    def test_a_failed_check_removes_the_receipt_at_the_path(self):
        """B2 at the runner: a failing (or unrunnable) check never leaves a receipt behind."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            out = clone / RECEIPT
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text('{"run_kind": "pipeline"}\n')
            r = subprocess.run(["python3", str(REPO / "scripts" / "integrate_main_check.py"), "--root", str(clone),
                                "--slug", SLUG, "--receipt", str(out), "--expect-sha", head, "--nonce", "ef" * 16],
                               capture_output=True, text=True, env=dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache")))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertFalse(out.exists(), "a stale receipt survived a failed check")


class BindExistingTest(unittest.TestCase):
    def test_run_on_main_receipt_must_name_the_landed_sha(self):
        mod = _imc()
        head = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp) / "receipt.json"
            for doc in ({"slug": "s", "run_kind": "pipeline", "main_sha": "b" * 40},
                        {"slug": "other", "run_kind": "pipeline", "main_sha": head},
                        {"slug": "s", "run_kind": "card-only", "main_sha": head}):
                r.write_text(json.dumps(doc))
                self.assertEqual(mod.bind_existing(r, "s", head, "cd" * 16), 1, doc)
                self.assertFalse(r.exists())
            r.write_text(json.dumps({"slug": "s", "run_kind": "pipeline", "main_sha": head}))
            self.assertEqual(mod.bind_existing(r, "s", head, "cd" * 16), 0)
            self.assertEqual(json.loads(r.read_text())["land_nonce"], "cd" * 16)


class LaneGuardCanonicalTest(unittest.TestCase):
    def test_classify_refuses_non_canonical_and_main_check_paths_for_every_kind(self):
        sys.path.insert(0, str(REPO / "scripts"))
        import lane_path_guard as g
        for kind in ("eval", "integrate", "supersede"):
            for rel in ("eval//integrate/s/a", "./eval/integrate/s/a", "eval/integrate/s/../../../scripts/x",
                        "/eval/integrate/s/a", "eval/integrate/s/./a", "data/main-checks.json",
                        "scripts/main_checks/s.py", "scripts/integrate_main_check.py"):
                self.assertTrue(g.classify(kind, "s", [("M", "100644", rel)]), (kind, rel))
        self.assertEqual(g.classify("integrate", "s", [("M", "100644", "eval/integrate/s/a")]), [])
        # Protected on their own, not only because no allowlist covers them today.
        for rel in ("data/main-checks.json", "scripts/main_checks/s.py", "scripts/integrate_main_check.py"):
            for kind in ("eval", "integrate", "supersede"):
                self.assertIn("protected path", g.classify(kind, "s", [("M", "100644", rel)])[0], (kind, rel))


class ReceiptBindingTest(unittest.TestCase):
    def test_apply_bind_land_refuses_another_lands_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            d = clone / "eval" / "integrate" / SLUG
            d.mkdir(parents=True)
            receipt = {"slug": SLUG, "run_kind": "pipeline", "main_sha": head, "run_id": "x", "started": "s",
                       "finished": "f", "outcome": "ok", "tool_version": "0", "did": "d", "land_nonce": "aa" * 16}
            (d / "receipt.json").write_text(json.dumps(receipt))
            v = d / "VERDICT.json"
            v.write_text(json.dumps({"metric": "m", "threshold": 1, "value_gate": "pass",
                                     "modularity_gate": "pass", "proposed_stage": "I3"}))
            card = clone / "data" / "stages" / f"{SLUG}.json"
            before = card.read_bytes()
            apply = REPO / "scripts" / "catalog_apply_verdict.py"
            for bind in (f"{head}:{'bb' * 16}", f"none:{'aa' * 16}", f"{'0' * 40}:{'aa' * 16}"):
                card.write_bytes(before)
                out = subprocess.run(["python3", str(apply), "--root", str(clone), "--card", str(card),
                                      "--verdict", str(v), "--bind-land", bind], capture_output=True, text=True)
                self.assertNotEqual(json.loads(card.read_text())["integration_stage"], "I3", bind)
            card.write_bytes(before)
            out = subprocess.run(["python3", str(apply), "--root", str(clone), "--card", str(card),
                                  "--verdict", str(v), "--bind-land", f"{head}:{'aa' * 16}"],
                                 capture_output=True, text=True)
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I3", out.stdout + out.stderr)


class StateWriteTest(unittest.TestCase):
    def test_a_planted_symlink_is_replaced_not_followed(self):
        sys.path.insert(0, str(REPO / "scripts"))
        from state_write import safe_write
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            victim = td / "victim"
            victim.write_text("keep\n")
            state = td / "state"
            state.mkdir()
            (state / "LANDED_x").symlink_to(victim)
            safe_write(state / "LANDED_x", "abc\n")
            self.assertEqual(victim.read_text(), "keep\n")
            self.assertFalse((state / "LANDED_x").is_symlink())
            (td / "linkdir").symlink_to(state)
            with self.assertRaises(OSError):
                safe_write(td / "linkdir" / "y", "z\n")
            self.assertEqual(sorted(p.name for p in state.iterdir()), ["LANDED_x"], "a temp file was left")


class ParkRetryWtRootTest(unittest.TestCase):
    def _setup(self, td: Path):
        clone, _bare = _to_i2(td)
        state = td / "loopstate" / "integrate"
        state.mkdir(parents=True)
        parked = state / f"{SLUG}.parked"
        parked.write_text("land failed\n")
        os.utime(parked, (time.time() - 10 * 3600, time.time() - 10 * 3600))
        wt = clone / "tmp" / "integrate" / "wt" / SLUG
        wt.parent.mkdir(parents=True)
        git(clone, "worktree", "add", "-q", "-b", f"bot/integrate-{SLUG}-1205", str(wt), "origin/main")
        return clone, state, wt

    def _retry(self, clone: Path, state: Path) -> str:
        return subprocess.run(
            ["python3", str(REPO / "scripts" / "catalog_park_retry.py"), "--repo", str(clone),
             "--dir", f"integrate={state}", "--wt-root", f"integrate={clone / 'tmp' / 'integrate' / 'wt'}",
             "--history", str(state.parent / "h.tsv")],
            capture_output=True, text=True, env=dict(os.environ, DOLIOS_MAIN_GREEN="1"), check=True).stdout

    def test_s5_park_retry_sees_the_lane_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            clone, state, wt = self._setup(Path(tmp))
            (wt / "junk.md").write_text("unignored\n")
            self.assertIn(f"hold integrate {SLUG} dirty-worktree", self._retry(clone, state))
            self.assertTrue(wt.exists())
            (wt / "junk.md").unlink()
            self.assertIn(f"retry integrate {SLUG} 1", self._retry(clone, state))
            self.assertFalse(wt.exists())


class TickMainRecheckTest(unittest.TestCase):
    def test_s4_flagged_check_reruns_with_backoff_cap_and_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td, register_check=False)
            state = td / "state"
            state.mkdir()
            (state / f"{SLUG}.needs-main-check").write_text("x needs-main-check\n")
            tool = REPO / "scripts" / "integrate_main_recheck.py"

            def tick(now: float) -> str:
                return subprocess.run(["python3", str(tool), "--repo", str(clone), "--state", str(state),
                                       "--now", str(now), "--cap", "2"],
                                      capture_output=True, text=True, check=True).stdout
            t0 = 1_800_000_000
            self.assertIn(f"ALERT main-check {SLUG} needs-main-check try 1/2", tick(t0))
            self.assertIn(f"hold main-check {SLUG} backoff", tick(t0 + 3600))
            self.assertIn("try 2/2", tick(t0 + 25 * 3600))
            self.assertIn("gave up after 2 tries", tick(t0 + 50 * 3600))
            self.assertIn(f"hold main-check {SLUG} cap", tick(t0 + 80 * 3600))

    @needs_sandbox
    def test_s4_a_rerun_pass_writes_the_receipt_and_clears_the_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            state = td / "state"
            state.mkdir()
            (state / f"{SLUG}.main-check-failed").write_text("x old\n")
            out = subprocess.run(["python3", str(REPO / "scripts" / "integrate_main_recheck.py"), "--repo", str(clone),
                                  "--state", str(state)], capture_output=True, text=True, check=True,
                                 env=dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"))).stdout
            self.assertIn(f"main-check-pass {SLUG}", out)
            self.assertFalse((state / f"{SLUG}.main-check-failed").exists())
            receipt = json.loads((clone / RECEIPT).read_text())
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            self.assertEqual(receipt["main_sha"], head)


if __name__ == "__main__":
    unittest.main()
