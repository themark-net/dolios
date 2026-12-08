"""Integrate land never merges a stage card as text, and apply never lowers.

arize-phoenix 2026-12-06: the lane's verdict commit (a69e9b23) appended a
promotion_history row to data/stages/arize-phoenix.json while the 04:02 tick
(981f1f76) appended a different row at the same spot. `git rebase origin/main`
conflicted and the lane parked "land failed" where the loop's park-retry never
looks. These run the real integrate_lane.sh against a bare remote with a stub
grok, and the real catalog_apply_verdict.py.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.lane_key import setUpModule, tearDownModule  # noqa: F401
from tests.test_catalog_i1_path import INTEGRATE, _apply, _integrate_repo
from tests.test_catalog_loop_tick import git

SLUG = "arize-shape"


def _row(date: str) -> dict:
    return {
        "kind": "stage", "from": "I2", "to": "I3", "result": "refuse",
        "passed": ["R-not-excluded"],
        "failed": [{"rule": "R-main-receipt", "detail": "missing-main-receipt"}],
        "rules": "data/promotion-rules.json@v1", "by": "rules", "date": date,
        "verdict": f"eval/evals/{SLUG}/VERDICT.json",
    }


def _card(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# The check runs sandboxed (read-only FS), so it reports through stdout only.
CHECK = """\
import json, os, pathlib
gate = pathlib.Path(os.environ["DOLIOS_TOOL_CACHE"]) / "gate"
print(json.dumps({"outcome": gate.read_text().strip() if gate.exists() else "pass"}))
"""

_IMC_PATH = Path(__file__).resolve().parents[1] / "scripts" / "integrate_main_check.py"


def _imc():
    import importlib.util
    spec = importlib.util.spec_from_file_location("imc_test", _IMC_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SANDBOX = _imc().sandbox_ok()
# Skip only where bwrap is absent (CI, pregate's bwrap-hidden pass). On a host
# with bwrap on PATH (nimo, pregate's host-PATH re-run) a broken sandbox fails
# these tests instead of skipping them (fix-3 FU S4).
# DOLIOS_SANDBOX_MUST_RUN=1 (the CI sandbox job) turns a skip into a failure.
_MUST_RUN = ((bool(__import__("shutil").which("bwrap")) and not os.environ.get("GITHUB_ACTIONS")
              and os.environ.get("DOLIOS_TEST_HIDE_SANDBOX") != "1")
             or os.environ.get("DOLIOS_SANDBOX_MUST_RUN") == "1")


def needs_sandbox(fn):
    if SANDBOX:
        return fn
    if _MUST_RUN:
        def _fail(self, *a, **k):
            self.fail("bwrap is on PATH but the sandbox self-test fails; sandbox tests must run here")
        _fail.__name__ = fn.__name__
        return _fail
    return unittest.skip("bwrap sandbox unavailable here (CI hides bwrap); the check fails closed")(fn)


def install_main_check(repo: Path, slug: str = SLUG, body: str = CHECK) -> None:
    """A pinned registry main check, like data/main-checks.json arize-phoenix."""
    import hashlib
    script = repo / "scripts" / "main_checks" / f"{slug}.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(body, encoding="utf-8")
    (repo / "data" / "main-checks.json").write_text(json.dumps({
        "schema": "dolios.main-checks.v1",
        "checks": {slug: {"script": f"scripts/main_checks/{slug}.py", "timeout": 30, "cache": ["gate", "sleep"],
                          "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}},
    }, indent=2) + "\n", encoding="utf-8")


def landed_receipt(test: unittest.TestCase, bare: Path, slug: str = SLUG) -> dict:
    """The receipt on main, checked to be the main check's, at the landed integration commit."""
    receipt = json.loads(subprocess.check_output(
        ["git", "--git-dir", str(bare), "show", f"main:eval/integrate/{slug}/receipt.json"], text=True))
    test.assertEqual(receipt["run_kind"], "pipeline")
    test.assertIn("main-check", receipt["run_id"])
    test.assertRegex(receipt.get("land_nonce", ""), r"^[0-9a-f]{32}$")
    test.assertEqual(subprocess.run(["git", "--git-dir", str(bare), "merge-base", "--is-ancestor",
                                     receipt["main_sha"], "main"]).returncode, 0)
    subject = subprocess.check_output(["git", "--git-dir", str(bare), "log", "-1", "--format=%s",
                                       receipt["main_sha"]], text=True).strip()
    test.assertEqual(subject, "lane: commit verdict artifacts", "the check did not run at the landed integration commit")
    return receipt


def _to_i2(td: Path, register_check: bool = True) -> tuple[Path, Path]:
    """The arize shape at I2 on main (the 03:02 tick state)."""
    clone, bare = _integrate_repo(td)
    card_path = clone / "data" / "stages" / f"{SLUG}.json"
    (clone / "scripts" / "arize_shape_probe.py").write_text("print('probe')\n", encoding="utf-8")
    probe = clone / "eval" / "evals" / SLUG
    probe.mkdir(parents=True)
    (probe / "results.json").write_text('{"ok": 1}\n', encoding="utf-8")
    (probe / "probe.py").write_text("print('probe')\n", encoding="utf-8")
    verdict = td / "propose-i3.json"
    verdict.write_text(json.dumps({
        "metric": "probe_score", "threshold": 1, "value_gate": "pass",
        "modularity_gate": "pass", "proposed_stage": "I3",
    }), encoding="utf-8")
    out = _apply(clone, card_path, verdict)
    assert out.returncode == 0 and _card(card_path)["integration_stage"] == "I2", out.stdout + out.stderr
    if register_check:
        install_main_check(clone)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "arize-shape to I2")
    git(clone, "push", "-q", "origin", "HEAD:main")
    return clone, bare


def _write_grok(path: Path, move_main: bool, run_kind: str = "pipeline") -> None:
    """Implement: write the verdict and a main receipt, append a lane row to
    the card, then (like the 04:02 tick) push a different row to main."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        set -e
        prompt=""; prev=""
        for arg in "$@"; do
          if [ "$prev" = "--prompt-file" ]; then prompt=$arg; fi
          prev=$arg
        done
        if grep -q "Self-review" "$prompt"; then exit 0; fi
        sha=$(git rev-parse origin/main)
        root=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
        python3 - "$sha" "$root" "{int(move_main)}" << 'PY'
        import json, subprocess, sys
        from pathlib import Path
        sha, root, move = sys.argv[1], Path(sys.argv[2]), sys.argv[3] == "1"
        d = Path("eval/integrate/{SLUG}"); d.mkdir(parents=True, exist_ok=True)
        (d / "VERDICT.json").write_text(json.dumps({{
            "metric": "probe_score", "threshold": 1, "value_gate": "pass",
            "modularity_gate": "pass", "proposed_stage": "I3",
        }}) + "\\n", encoding="utf-8")
        (d / "receipt.json").write_text(json.dumps({{
            "slug": "{SLUG}", "run_kind": "{run_kind}", "main_sha": sha,
            "run_id": "run-arize", "started": "2026-12-06T11:00:00Z",
            "finished": "2026-12-06T11:01:00Z", "outcome": "ok",
            "tool_version": "0", "did": "ran the probe",
        }}) + "\\n", encoding="utf-8")
        base = {json.dumps(_row("DATE"))}
        def row(date):
            r = dict(base)
            r["date"] = date
            return r
        card = Path("data/stages/{SLUG}.json")
        body = json.loads(card.read_text(encoding="utf-8"))
        body.setdefault("promotion_history", []).append(row("2026-12-01"))
        card.write_text(json.dumps(body, indent=2) + "\\n", encoding="utf-8")
        if move:
            mcard = root / "data/stages/{SLUG}.json"
            body = json.loads(mcard.read_text(encoding="utf-8"))
            body.setdefault("promotion_history", []).append(row("2026-12-02"))
            mcard.write_text(json.dumps(body, indent=2) + "\\n", encoding="utf-8")
            env = {{"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}}
            subprocess.check_call(["git", "-C", str(root), "commit", "-q", "-am", "catalog: regenerate loop outputs"], env=env)
            subprocess.check_call(["git", "-C", str(root), "push", "-q", "origin", "HEAD:refs/heads/main"], env=env)
        PY
        exit 0
    """), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _env(td: Path, grok: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "DOLIOS_OPS_ROOT"}
    env.update({
        "PATH": str(grok.parent) + os.pathsep + env.get("PATH", ""),
        "DOLIOS_GROK_BIN": str(grok),
        "DOLIOS_MODEL_LOCK": str(td / "model.lock"),
        "DOLIOS_CLOUD_YES": "1",
        "DOLIOS_CLOUD_MAX_USD": "99",
        "DOLIOS_LOOP_STATE": str(td / "loopstate"),
        "DOLIOS_DCG_DISABLE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "DOLIOS_TOOL_CACHE": str(td / "cache"),
    })
    return env


def _run(clone: Path, env: dict) -> subprocess.CompletedProcess:
    (clone / "tmp").mkdir(exist_ok=True)
    (clone / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n", encoding="utf-8")
    return subprocess.run(
        ["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1206"],
        cwd=clone, env=env, capture_output=True, text=True, timeout=120,
    )


def _remote_card(bare: Path) -> dict:
    return json.loads(subprocess.check_output(
        ["git", "--git-dir", str(bare), "show", f"main:data/stages/{SLUG}.json"], text=True))


class IntegrateLandCardConflictTest(unittest.TestCase):
    @needs_sandbox
    def test_main_moves_the_card_during_the_lane_and_the_land_still_reaches_i3(self):
        """Fail: rebase conflicts in the card and the lane parks "land failed".
        Recover: the land rebuilds on fresh main, keeps main's row, drops the
        lane's text edit, and apply re-derives I3 from the receipt."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            grok = td / "bin" / "grok"
            _write_grok(grok, move_main=True)
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-4000:] + run.stdout[-2000:])
            self.assertNotIn("CONFLICT", run.stderr)
            remote = _remote_card(bare)
            self.assertEqual(remote["integration_stage"], "I3")
            self.assertIn(f"receipt:eval/integrate/{SLUG}/receipt.json", remote["evidence"])
            dates = [r.get("date") for r in remote.get("promotion_history", [])]
            self.assertIn("2026-12-02", dates, "main's own row was lost")
            self.assertNotIn("2026-12-01", dates, "the lane's text edit of the card landed")
            self.assertTrue(any(r.get("result") == "promote" and r.get("to") == "I3"
                                for r in remote["promotion_history"]))
            landed_receipt(self, bare)
            progress = (clone / "tmp" / "integrate" / "progress.md").read_text(encoding="utf-8")
            self.assertIn("card re-applied on main", progress)
            self.assertIn(f"{SLUG} landed", progress)
            self.assertFalse((clone / "tmp" / "integrate" / f"{SLUG}.parked").exists())

    @needs_sandbox
    def test_arize_card_only_receipt_lands_with_the_refusal_re_applied_on_mains_card(self):
        """The exact arize-phoenix shape: the lane writes a card-only receipt.
        Fail: the conflict parks, or the card-only receipt keeps it at I2.
        Recover: the land succeeds, the lane receipt is dropped, the rebuild
        re-applies the verdict on main's card (refusal row, main's row kept),
        and the registry main check at the landed SHA lifts it to I3."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            grok = td / "bin" / "grok"
            _write_grok(grok, move_main=True, run_kind="card-only")
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-4000:] + run.stdout[-2000:])
            remote = _remote_card(bare)
            self.assertEqual(remote["integration_stage"], "I3", "the main check did not lift the card-only lane")
            hist = remote.get("promotion_history", [])
            dates = [r.get("date") for r in hist]
            self.assertIn("2026-12-02", dates)
            self.assertNotIn("2026-12-01", dates)
            self.assertTrue(any(r.get("result") == "refuse"
                                and r.get("verdict") == f"eval/integrate/{SLUG}/VERDICT.json" for r in hist),
                            "the lane's verdict was not re-applied on main's card")

    @needs_sandbox
    def test_land_failure_is_mirrored_to_loop_state_and_a_loop_retry_relaunches(self):
        """Fail: the park lived only under the lane root, park-retry never saw
        it, and the stale marker made every relaunch exit 2. Recover: the
        park is mirrored, and after park-retry re-opens it the lane runs."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            hook = bare / "hooks" / "pre-receive"
            hook.write_text("#!/bin/sh\necho 'push refused by test' >&2\nexit 1\n", encoding="utf-8")
            hook.chmod(0o755)
            grok = td / "bin" / "grok"
            _write_grok(grok, move_main=False)
            env = _env(td, grok)
            first = _run(clone, env)
            self.assertNotEqual(first.returncode, 0, first.stdout)
            loop_park = td / "loopstate" / "integrate" / f"{SLUG}.parked"
            self.assertEqual(loop_park.read_text(encoding="utf-8").strip(), "land failed")
            # FU3: park-retry relaunches it; no phantom main recheck 2h later.
            self.assertFalse((td / "loopstate" / "integrate" / f"{SLUG}.main-check-pending").exists(),
                             "a land-failed park left the pending marker")
            progress = (clone / "tmp" / "integrate" / "progress.md").read_text(encoding="utf-8")
            self.assertIn("land retry on fresh main", progress)
            blocked = _run(clone, env)
            self.assertNotEqual(blocked.returncode, 0, "relaunched before park-retry re-opened it")
            # What catalog_park_retry.py does on a retry.
            loop_park.rename(loop_park.with_name(f"{SLUG}.parked.1"))
            (td / "loopstate" / "integrate" / f"{SLUG}.retry-count").write_text("1\n", encoding="utf-8")
            hook.unlink()
            again = _run(clone, env)
            self.assertEqual(again.returncode, 0, again.stderr[-4000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I3")
            self.assertTrue((clone / "tmp" / "integrate" / f"{SLUG}.parked.1").is_file())


def _remote_has(bare: Path, rel: str) -> bool:
    return subprocess.run(["git", "--git-dir", str(bare), "cat-file", "-e", f"main:{rel}"]).returncode == 0


class MainCheckTest(unittest.TestCase):
    """After the land, the main check (not the lane) writes the receipt."""

    @needs_sandbox
    def test_failing_main_check_lands_but_stays_i2_and_records_why(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")
            grok = td / "bin" / "grok"
            _write_grok(grok, move_main=False)
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, f"eval/integrate/{SLUG}/receipt.json"),
                             "the lane's self-written pipeline receipt landed")
            flag = td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed"
            self.assertIn("check-outcome-not-pass", flag.read_text())
            self.assertFalse((td / "loopstate" / "integrate" / f"{SLUG}.parked").exists())

    def test_missing_main_check_is_flagged_and_never_faked(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td, register_check=False)
            grok = td / "bin" / "grok"
            _write_grok(grok, move_main=False)  # writes a self-made "pipeline" receipt
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, f"eval/integrate/{SLUG}/receipt.json"))
            self.assertTrue((td / "loopstate" / "integrate" / f"{SLUG}.needs-main-check").is_file())
            self.assertIn("needs-main-check", (clone / "tmp" / "integrate" / "progress.md").read_text())

    def test_runner_refuses_a_non_landed_sha_and_a_lane_written_script(self):
        runner = _IMC_PATH
        nonce = "ab" * 16
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            env = dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"))
            out = td / "r.json"

            def runner_rc(sha: str) -> subprocess.CompletedProcess:
                return subprocess.run(["python3", str(runner), "--root", str(clone), "--slug", SLUG,
                                       "--receipt", str(out), "--expect-sha", sha, "--nonce", nonce],
                                      capture_output=True, text=True, env=env, timeout=60)

            out.write_text("{}")
            wrong = runner_rc("0" * 40)
            self.assertEqual(wrong.returncode, 1)
            self.assertFalse(out.exists(), "a stale receipt survived a refused run")
            git(clone, "commit", "-q", "--allow-empty", "-m", "local only")
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            local = runner_rc(head)
            self.assertEqual(local.returncode, 1, "a commit not on origin/main got a receipt")
            self.assertIn("head-not-on-origin-main", local.stderr)
            self.assertFalse(out.exists())
            git(clone, "reset", "-q", "--hard", "origin/main")
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            reg = clone / "data" / "main-checks.json"
            body = json.loads(reg.read_text())
            body["checks"][SLUG]["script"] = f"eval/integrate/{SLUG}/check.py"
            (clone / "eval" / "integrate" / SLUG).mkdir(parents=True)
            (clone / "eval" / "integrate" / SLUG / "check.py").write_text(CHECK)
            reg.write_text(json.dumps(body))
            # Uncommitted, the edit is not in the export at all: main's pinned check runs.
            ignored = runner_rc(head)
            self.assertNotIn("check-script-refused", ignored.stderr)
            if SANDBOX:
                self.assertEqual(ignored.returncode, 0, ignored.stderr)
            else:  # CI hides bwrap: main's pinned check fails closed instead.
                self.assertIn("sandbox-unavailable", ignored.stderr)
            out.unlink(missing_ok=True)
            # Landed on main, the runner refuses the non-trusted script path.
            git(clone, "add", "-A")
            git(clone, "commit", "-q", "-m", "lane-written check")
            git(clone, "push", "-q", "origin", "HEAD:main")
            git(clone, "fetch", "-q", "origin")
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            lane_written = runner_rc(head)
            self.assertEqual(lane_written.returncode, 1)
            self.assertIn("check-script-refused", lane_written.stderr)
            self.assertFalse(out.exists())

    @needs_sandbox
    def test_registry_pass_fields_must_match_exactly(self):
        """arize-phoenix's entry passes on {"ok": true, "value": 1}. A string
        "true" or a 0 value is a failure, and exit 0 alone is never a pass."""
        import hashlib
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scripts" / "main_checks" / "t.py"
            script.parent.mkdir(parents=True)
            for body, want in (('{"ok": true, "value": 1}', 0), ('{"ok": "true", "value": 1}', 1),
                               ('{"ok": 1, "value": 1}', 1), ('{"ok": true, "value": true}', 1),
                               ('{"ok": true, "value": 0}', 1), ('{"ok": true}', 1), ('not json', 1)):
                script.write_text(f"print({body!r})\n", encoding="utf-8")
                entry = {"script": "scripts/main_checks/t.py", "timeout": 20, "pass": {"ok": True, "value": 1},
                         "sha256": hashlib.sha256(script.read_bytes()).hexdigest()}
                code, _why = mod.run_check(root, "t", entry)
                self.assertEqual(code, want, body)

    def test_a_receipt_whose_sha_is_not_on_main_is_still_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            d = clone / "eval" / "integrate" / SLUG
            d.mkdir(parents=True)
            git(clone, "commit", "-q", "--allow-empty", "-m", "not on main")
            off = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            (d / "receipt.json").write_text(json.dumps({
                "slug": SLUG, "run_kind": "pipeline", "main_sha": off, "run_id": "x",
                "started": "s", "finished": "f", "outcome": "ok", "tool_version": "0", "did": "d"}))
            v = d / "VERDICT.json"
            v.write_text(json.dumps({"metric": "m", "threshold": 1, "value_gate": "pass",
                                     "modularity_gate": "pass", "proposed_stage": "I3"}))
            card_path = clone / "data" / "stages" / f"{SLUG}.json"
            out = _apply(clone, card_path, v)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("receipt-sha-not-on-main", out.stderr)
            self.assertEqual(_card(card_path)["integration_stage"], "I2")


class StaleWorktreeTest(unittest.TestCase):
    def _stale(self, td: Path, dirty: bool) -> tuple[Path, Path, subprocess.CompletedProcess]:
        clone, bare = _to_i2(td)
        wt = clone / "tmp" / "integrate" / "wt" / SLUG
        wt.parent.mkdir(parents=True)
        git(clone, "worktree", "add", "-q", "-b", f"bot/integrate-{SLUG}-1205", str(wt), "origin/main")
        if dirty:
            (wt / "stray.txt").write_text("x\n")
        grok = td / "bin" / "grok"
        _write_grok(grok, move_main=False)
        return clone, bare, _run(clone, _env(td, grok))

    @needs_sandbox
    def test_a_later_day_retry_removes_a_clean_old_worktree_and_lands(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare, run = self._stale(td, dirty=False)
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I3")
            self.assertIn("removed clean stale worktree", (clone / "tmp" / "integrate" / "progress.md").read_text())
            subprocess.check_call(["git", "-C", str(clone), "rev-parse", "--verify", "-q",
                                   f"refs/heads/bot/integrate-{SLUG}-1205"], stdout=subprocess.DEVNULL)

    def test_a_dirty_old_worktree_still_parks(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, run = self._stale(td, dirty=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertEqual((clone / "tmp" / "integrate" / f"{SLUG}.parked").read_text().strip(),
                             "worktree path exists")
            self.assertTrue((clone / "tmp" / "integrate" / "wt" / SLUG / "stray.txt").exists())


class ApplyNeverLowersTest(unittest.TestCase):
    def test_an_older_lower_verdict_keeps_the_card_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            card_path = clone / "data" / "stages" / f"{SLUG}.json"
            before = card_path.read_bytes()
            old = td / "old-i1.json"
            old.write_text(json.dumps({
                "metric": "probe_score", "threshold": 1, "value_gate": "pass",
                "modularity_gate": "pass", "proposed_stage": "I1",
            }), encoding="utf-8")
            out = _apply(clone, card_path, old)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("apply never lowers", out.stdout)
            self.assertEqual(card_path.read_bytes(), before)
            self.assertEqual(_card(card_path)["integration_stage"], "I2")

    def test_apply_stage_refuses_a_lower_target(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "cav", Path(__file__).resolve().parents[1] / "scripts" / "catalog_apply_verdict.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            card_path = clone / "data" / "stages" / f"{SLUG}.json"
            before = card_path.read_bytes()
            self.assertEqual(mod.apply_stage(card_path, "I1", clone), "would-lower")
            self.assertEqual(card_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
