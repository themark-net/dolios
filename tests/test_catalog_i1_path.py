"""Legacy I1 through I3: the loop, the clamp, the integrate lane, recheck, and the cage.

Offline. No model call and no real docker. Grok and docker are stubs.
The real stage cards in data/stages/ are not edited.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import textwrap
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tests.lane_key import setUpModule, tearDownModule  # noqa: F401
from tests.test_catalog_loop_tick import build_repo, card, git, open_integrate, run_tick
from tests.test_eval_lane import SCRIPT as EVAL_SCRIPT
from tests.test_eval_lane import lane_env, make_fixture, write_grok

ROOT = Path(__file__).resolve().parents[1]
APPLY = ROOT / "scripts" / "catalog_apply_verdict.py"
INTEGRATE = ROOT / "scripts" / "integrate_lane.sh"
PARK_RETRY = ROOT / "scripts" / "catalog_park_retry.py"
RECHECK = ROOT / "scripts" / "catalog_i3_recheck.py"
CAGE = ROOT / "scripts" / "cage_health.py"
HOUR = 3600.0
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("America/Los_Angeles"))


def _reasons(status: dict) -> dict[str, str]:
    return {row["slug"]: row["reason"] for row in status["skip_reasons"]}


def _fake_docker(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent("""\
        #!/usr/bin/env python3
        import json, os, sys
        from pathlib import Path
        state_path = Path(os.environ["FAKE_DOCKER_STATE"])
        state = json.loads(state_path.read_text(encoding="utf-8"))
        args = sys.argv[1:]
        if not args:
            sys.exit(2)
        if args[0] == "inspect" and len(args) >= 4:
            fmt, name = args[2], args[3]
            status = state["status"].get(name)
            if status is None:
                sys.stderr.write("No such object\\n")
                sys.exit(1)
            if "Status" in fmt:
                print(status)
                sys.exit(0)
            if "Networks" in fmt:
                print(json.dumps(state["networks"].get(name, {})))
                sys.exit(0)
        if args[0] == "start" and len(args) >= 2:
            name = args[1]
            state["status"][name] = "running"
            state.setdefault("started", []).append(name)
            state_path.write_text(json.dumps(state), encoding="utf-8")
            print(name)
            sys.exit(0)
        if args[0] == "exec":
            if state.get("upstream") == "unreachable":
                sys.stderr.write("Network is unreachable\\n")
                sys.exit(1)
            sys.exit(0)
        sys.stderr.write("unhandled " + " ".join(args) + "\\n")
        sys.exit(2)
    """), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _docker_state(agent="running", mcp="running", proxy="running", external=True, upstream="ok") -> dict:
    nets = {"agent-cage_external": {"Name": "agent-cage_external"}} if external else {"bridge": {}}
    return {
        "status": {
            "agent-cage-agent": agent,
            "agent-cage-mcp-host": mcp,
            "agent-cage-proxy": proxy,
        },
        "networks": {"agent-cage-proxy": nets},
        "upstream": upstream,
        "started": [],
    }


class LegacyAndSlotsTest(unittest.TestCase):
    def test_legacy_evq_marker_launches_until_a_real_verdict_exists(self):
        """A one-line VERDICT plus an evq marker is not done. VERDICT.json is."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            cards = {
                "legacy-i1": card(
                    "legacy-i1", integration_stage="I1", tier_ceiling="I2", evidence=["notes:local"],
                ),
                "held-i1": card(
                    "held-i1", integration_stage="I1", tier_ceiling="I2", evidence=["notes:local"],
                ),
                "aa-busy": card("aa-busy"),
                "aa-gpu": card("aa-gpu", uses="needs a gpu"),
                "aa-unknown": card("aa-unknown", risk_class="mystery", uses=""),
            }
            clone = build_repo(td, cards)
            legacy = clone / "eval" / "evals" / "legacy-i1"
            legacy.mkdir(parents=True)
            (legacy / "VERDICT").write_text("metric=probe\n", encoding="utf-8")
            held = clone / "eval" / "evals" / "held-i1"
            held.mkdir(parents=True)
            (held / "VERDICT.json").write_text("{}\n", encoding="utf-8")
            git(clone, "add", "eval/evals")
            git(clone, "commit", "-m", "verdicts")
            git(clone, "push", "origin", "HEAD:main")
            (td / "evq").mkdir()
            (td / "evq" / "legacy-i1.done").write_text("done\n", encoding="utf-8")
            (td / "evq" / "held-i1.done").write_text("done\n", encoding="utf-8")
            (td / "state" / "eval").mkdir(parents=True)
            (td / "state" / "eval" / "aa-busy.dispatched").write_text("loop\n", encoding="utf-8")
            proc, state, _wt, _log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("legacy-i1", status["launched"])
            self.assertNotIn("held-i1", status["launched"])
            self.assertNotIn("aa-busy", status["launched"])
            reasons = _reasons(status)
            self.assertEqual(reasons["legacy-i1"], "legacy-evq-no-verdict")
            self.assertEqual(reasons["held-i1"], "done")
            self.assertEqual(reasons["aa-busy"], "dispatched")
            self.assertEqual(reasons["aa-gpu"], "needs-mark")
            self.assertEqual(reasons["aa-unknown"], "launch-check")

    def test_integrate_keeps_a_slot_under_a_trial_backlog(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            cards = {f"trial-{index:02d}": card(f"trial-{index:02d}") for index in range(8)}
            cards["zz-integrate"] = open_integrate("zz-integrate")
            clone = build_repo(td, cards)
            proc, state, _wt, _log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            launched = status["launched"]
            self.assertEqual(len(launched), 4, launched)
            self.assertIn("zz-integrate", launched)
            self.assertEqual(launched[:3], ["trial-00", "trial-01", "trial-02"])
            self.assertNotIn("trial-03", launched)
            self.assertNotIn("trial-03", status["skipped_taken"])
            shutil.rmtree(state)
            state.mkdir()
            day = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y%m%d")
            (state / f"started-{day}").write_text("19\n", encoding="utf-8")
            again, state2, _wt2, _log2 = run_tick(td, clone)
            self.assertEqual(again.returncode, 0, (again.stdout + again.stderr)[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status2["launched"], ["zz-integrate"])

    def test_integrate_ignores_an_eval_marker_and_a_live_integrate_marker_takes_it(self):
        """An eval .dispatched does not take an integrate lane.

        Fail: the tick skips the I2 card because $STATE/eval/<slug>.dispatched
        exists, so integrate_lane.sh never starts. Recover: that tick launches
        the integrate lane. A marker already under $STATE/integrate still skips.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            cards = {
                "aa-held": open_integrate("aa-held"),
                "zz-openint": open_integrate("zz-openint"),
            }
            clone = build_repo(td, cards)
            (td / "state" / "eval").mkdir(parents=True)
            (td / "state" / "eval" / "zz-openint.dispatched").write_text("stale eval\n", encoding="utf-8")
            (td / "state" / "eval" / "zz-openint.done").write_text("stale eval\n", encoding="utf-8")
            (td / "state" / "integrate").mkdir(parents=True)
            (td / "state" / "integrate" / "aa-held.dispatched").write_text("live integrate\n", encoding="utf-8")
            proc, state, _wt, log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("zz-openint", status["launched"])
            self.assertNotIn("aa-held", status["launched"])
            self.assertEqual(_reasons(status)["aa-held"], "dispatched")
            text = log.read_text(encoding="utf-8")
            self.assertIn("integrate_lane.sh", text)
            self.assertIn("--slug zz-openint", text)
            self.assertNotIn("--slug aa-held", text)


class ClampAndIntegrateTest(unittest.TestCase):
    def test_arize_shape_refuses_then_clamps_then_the_integrate_lane_reaches_i3(self):
        """Missing files refuse. Typed files clamp to I2. A JSON receipt reaches I3."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _integrate_repo(td)
            card_path = clone / "data" / "stages" / "arize-shape.json"
            verdict = td / "propose-i3.json"
            verdict.write_text(json.dumps({
                "metric": "probe_score",
                "threshold": 1,
                "value_gate": "pass",
                "modularity_gate": "pass",
                "proposed_stage": "I3",
            }), encoding="utf-8")
            before = json.loads(card_path.read_text(encoding="utf-8"))
            refused = _apply(clone, card_path, verdict)
            self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
            self.assertIn("above-ceiling", refused.stderr)
            stayed = json.loads(card_path.read_text(encoding="utf-8"))
            self.assertEqual(stayed["integration_stage"], "I1")
            self.assertEqual(stayed["evidence"], before["evidence"])
            script = clone / "scripts" / "arize_shape_probe.py"
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text("print('probe')\n", encoding="utf-8")
            probe_dir = clone / "eval" / "evals" / "arize-shape"
            probe_dir.mkdir(parents=True)
            (probe_dir / "results.json").write_text('{"ok": 1}\n', encoding="utf-8")
            (probe_dir / "probe.py").write_text("print('probe')\n", encoding="utf-8")
            clamped = _apply(clone, card_path, verdict)
            self.assertEqual(clamped.returncode, 0, clamped.stderr)
            self.assertIn("clamped I3 -> I2", clamped.stdout)
            self.assertIn("PROMOTE I2", clamped.stdout)
            promoted = json.loads(card_path.read_text(encoding="utf-8"))
            self.assertEqual(promoted["integration_stage"], "I2")
            self.assertIn("path:scripts/arize_shape_probe.py", promoted["evidence"])
            self.assertIn("probe:eval/evals/arize-shape/results.json", promoted["evidence"])
            self.assertIn("probe:eval/evals/arize-shape/probe.py", promoted["evidence"])
            self.assertIn("https://example.com/arize-shape", promoted["evidence"])
            self.assertIn("license:Apache-2.0", promoted["evidence"])
            self.assertIn("pin:abc123", promoted["evidence"])
            self.assertIn("notes:keep this note", promoted["evidence"])
            still = _apply(clone, card_path, verdict)
            self.assertEqual(still.returncode, 1, still.stdout + still.stderr)
            self.assertIn("missing-main-receipt", still.stderr)
            self.assertEqual(json.loads(card_path.read_text(encoding="utf-8"))["integration_stage"], "I2")
            git(clone, "add", "-A")
            git(clone, "commit", "-m", "clamp arize-shape to I2")
            git(clone, "push", "origin", "HEAD:main")
            pre_land = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True,
            ).strip()
            log = td / "grok.log"
            grok = td / "bin" / "grok"
            _write_integrate_grok(grok, log)
            env = {k: v for k, v in os.environ.items() if k != "PFY_OPS_ROOT"}
            env.update({
                "PATH": str(td / "bin") + os.pathsep + env.get("PATH", ""),
                "PFY_GROK_BIN": str(grok),
                "PFY_MODEL_LOCK": str(td / "model.lock"),
                "PFY_CLOUD_YES": "1",
                "PFY_CLOUD_MAX_USD": "99",
                "PFY_LOOP_STATE": str(td / "loopstate"),
                "PFY_DCG_DISABLE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            })
            (clone / "tmp").mkdir(exist_ok=True)
            (clone / "tmp" / "TICKET-arize-shape.md").write_text("arize-shape ticket\n", encoding="utf-8")
            run = subprocess.run(
                ["bash", str(INTEGRATE), "--root", str(clone), "--slug", "arize-shape", "--date", "1205"],
                cwd=clone, env=env, capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(run.returncode, 0, run.stderr[-4000:] + run.stdout[-2000:])
            remote = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/arize-shape.json"], text=True,
            ))
            self.assertEqual(remote["integration_stage"], "I3")
            self.assertIn("receipt:eval/integrate/arize-shape/receipt.json", remote["evidence"])
            receipt = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:eval/integrate/arize-shape/receipt.json"],
                text=True,
            ))
            self.assertEqual(receipt["main_sha"], pre_land)
            self.assertEqual(receipt["run_kind"], "pipeline")
            ancestor = subprocess.run(
                ["git", "--git-dir", str(bare), "merge-base", "--is-ancestor", pre_land, "main"],
            )
            self.assertEqual(ancestor.returncode, 0)
            landed = (clone / "tmp" / "integrate" / "LANDED_arize-shape").read_text(encoding="utf-8").strip()
            loop_landed = (td / "loopstate" / "integrate" / "LANDED_arize-shape").read_text(encoding="utf-8").strip()
            self.assertEqual(landed, loop_landed)
            self.assertFalse((clone / "tmp" / "integrate" / "wt" / "arize-shape" / "eval" / "integrate" / "arize-shape" / "probe.py").exists())
            messages = subprocess.check_output(
                ["git", "--git-dir", str(bare), "log", "--format=%s", "main"], text=True,
            )
            self.assertIn("lane: commit verdict artifacts", messages)
            progress = (clone / "tmp" / "integrate" / "progress.md").read_text(encoding="utf-8")
            self.assertIn("test_select mode=none", progress)

    def test_raise_before_apply_clamps_in_the_same_tick(self):
        """A landed I3 verdict on a ceiling-I1 card raises, then clamps.

        Fail: apply runs on the old ceiling and refuses above-ceiling, and
        the raise shows up only afterwards. Recover: this tick's card is
        ceiling I3 and stage I2, and the slug is applied, not apply-refused.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            slug = "raise-i1"
            clone = build_repo(td, {
                slug: card(
                    slug,
                    integration_stage="I1",
                    tier_ceiling="I1",
                    evidence=["probe:eval/evals/raise-i1/results.json"],
                    potential="medium",
                ),
            })
            probed = clone / "eval" / "evals" / slug
            probed.mkdir(parents=True)
            (probed / "results.json").write_text('{"ok": 1}\n', encoding="utf-8")
            (probed / "VERDICT.json").write_text(json.dumps({
                "metric": "probe_score",
                "threshold": 1,
                "value_gate": "pass",
                "modularity_gate": "pass",
                "proposed_stage": "I3",
            }, indent=2) + "\n", encoding="utf-8")
            git(clone, "add", "eval/evals")
            git(clone, "commit", "-m", "raise-i1 verdict")
            git(clone, "push", "origin", "HEAD:main")
            (td / "state" / "eval").mkdir(parents=True)
            (td / "state" / "eval" / f"LANDED_{slug}").write_text("landed\n", encoding="utf-8")
            proc, state, wt, _log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            self.assertNotIn("above-ceiling", blob)
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn(slug, status["auto_raised"])
            self.assertIn(slug, status["applied"])
            self.assertNotIn(slug, status["apply_refused"])
            apply_log = (state / f"apply-{slug}.log").read_text(encoding="utf-8")
            self.assertIn("clamped I3 -> I2", apply_log)
            self.assertNotIn("above-ceiling", apply_log)
            updated = json.loads((wt / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["tier_ceiling"], "I3")
            self.assertEqual(updated["integration_stage"], "I2")
            self.assertEqual(updated["ceiling_history"][-1]["from"], "I1")
            self.assertEqual(updated["ceiling_history"][-1]["to"], "I3")


class DirtyAfterGrokTest(unittest.TestCase):
    def test_expected_artifacts_are_committed_and_unexpected_dirt_is_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_fixture(td, {"widget": card("widget", integration_stage="I0", tier_ceiling="I0", evidence=[])})
            grok = td / "bin" / "grok"
            write_grok(grok, textwrap.dedent("""\
                #!/bin/sh
                set -e
                prompt=""
                prev=""
                for arg in "$@"; do
                  if [ "$prev" = "--prompt-file" ]; then prompt=$arg; fi
                  prev=$arg
                done
                if grep -q "Self-review" "$prompt"; then exit 0; fi
                mkdir -p eval/evals/widget
                printf '%s\\n' '{"metric":"probe_score","threshold":1,"value_gate":"pass","modularity_gate":"pass","proposed_stage":"I1"}' > eval/evals/widget/VERDICT.json
                exit 0
            """))
            state = td / "evalstate"
            proc = subprocess.run(
                ["bash", str(EVAL_SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1205"],
                cwd=clone, env=lane_env(td, grok, approve=True), capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr[-4000:] + proc.stdout[-1500:])
            messages = subprocess.check_output(
                ["git", "--git-dir", str(bare), "log", "--format=%s", "main"], text=True,
            )
            self.assertIn("lane: commit verdict artifacts", messages)
            ticket = (state / "wt" / "widget" / "tmp" / "TICKET-widget.md").read_text(encoding="utf-8")
            self.assertIn("path:", ticket)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_fixture(td, {"widget": card("widget")})
            grok = td / "bin" / "grok"
            write_grok(grok, textwrap.dedent("""\
                #!/bin/sh
                set -e
                prompt=""
                prev=""
                for arg in "$@"; do
                  if [ "$prev" = "--prompt-file" ]; then prompt=$arg; fi
                  prev=$arg
                done
                if grep -q "Self-review" "$prompt"; then exit 0; fi
                mkdir -p eval/evals/widget scripts
                printf '%s\\n' '{}' > eval/evals/widget/VERDICT.json
                printf '%s\\n' 'echo bad' > scripts/foo.sh
                exit 0
            """))
            state = td / "evalstate"
            proc = subprocess.run(
                ["bash", str(EVAL_SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1205"],
                cwd=clone, env=lane_env(td, grok, approve=True), capture_output=True, text=True, timeout=90,
            )
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn("dirty worktree after grok", (state / "widget.parked").read_text(encoding="utf-8"))
            messages = subprocess.check_output(
                ["git", "--git-dir", str(bare), "log", "--format=%s", "main"], text=True,
            )
            self.assertNotIn("lane: commit verdict artifacts", messages)
            wt = state / "wt" / "widget"
            self.assertTrue((wt / "scripts" / "foo.sh").is_file())
            aged = time.time() - 3 * HOUR
            os.utime(state / "widget.parked", (aged, aged))
            env = dict(os.environ, PFY_MAIN_GREEN="1")
            retry = subprocess.run(
                ["python3", str(PARK_RETRY), "--repo", str(clone), "--dir", f"eval={state}", "--now", str(time.time())],
                capture_output=True, text=True, env=env, timeout=60,
            )
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertIn("hold eval widget not-retryable", retry.stdout.splitlines())
            self.assertTrue((wt / "scripts" / "foo.sh").is_file())

    def test_park_retry_resumes_allowlisted_dirt_and_keeps_unexpected_dirt(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = td / "repo"
            repo.mkdir()
            _git(repo, "init", "-q", "-b", "main")
            _git(repo, "config", "user.email", "t@t")
            _git(repo, "config", "user.name", "t")
            _git(repo, "config", "core.hooksPath", "/dev/null")
            _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
            _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
            state = td / "eval"
            now = time.time()
            _park(state, "tracked", "dirty worktree after grok", now)
            _park(state, "freshdir", "dirty worktree after grok", now)
            _park(state, "exists", "worktree path exists", now)
            _park(state, "evil", "dirty worktree after grok", now)
            tracked = state / "wt" / "tracked"
            _git(repo, "worktree", "add", "-q", "-b", "bot/eval-tracked-1205", str(tracked), "HEAD")
            _write_tree(tracked, "tracked", "v1\n")
            _git(tracked, "add", "-A")
            _git(tracked, "commit", "-q", "-m", "first verdict")
            _write_tree(tracked, "tracked", "v2\n")
            fresh = state / "wt" / "freshdir"
            _git(repo, "worktree", "add", "-q", "-b", "bot/eval-freshdir-1205", str(fresh), "HEAD")
            _write_tree(fresh, "freshdir", "new\n")
            exists = state / "wt" / "exists"
            _git(repo, "worktree", "add", "-q", "-b", "bot/eval-exists-1205", str(exists), "HEAD")
            _write_tree(exists, "exists", "left\n")
            evil = state / "wt" / "evil"
            _git(repo, "worktree", "add", "-q", "-b", "bot/eval-evil-1205", str(evil), "HEAD")
            _write_tree(evil, "evil", "v\n")
            (evil / "scripts").mkdir()
            (evil / "scripts" / "foo.sh").write_text("echo bad\n", encoding="utf-8")
            env = dict(os.environ, PFY_MAIN_GREEN="1")
            out = subprocess.run(
                ["python3", str(PARK_RETRY), "--repo", str(repo), "--dir", f"eval={state}", "--now", str(now)],
                capture_output=True, text=True, env=env, timeout=60,
            )
            self.assertEqual(out.returncode, 0, out.stderr)
            lines = out.stdout.splitlines()
            self.assertIn("retry eval tracked 1", lines)
            self.assertIn("retry eval freshdir 1", lines)
            self.assertIn("retry eval exists 1", lines)
            self.assertIn("hold eval evil not-retryable", lines)
            self.assertFalse(tracked.exists())
            self.assertFalse(fresh.exists())
            self.assertFalse(exists.exists())
            self.assertTrue((evil / "scripts" / "foo.sh").is_file())
            shown = _git(repo, "show", "bot/eval-tracked-1205:eval/evals/tracked/VERDICT.json", text=True)
            self.assertIn("v2", shown.stdout)
            fresh_verdict = _git(repo, "show", "bot/eval-freshdir-1205:eval/evals/freshdir/VERDICT.json", text=True)
            self.assertIn("new", fresh_verdict.stdout)
            fresh_probe = _git(repo, "show", "bot/eval-freshdir-1205:eval/evals/freshdir/probe.py", text=True)
            self.assertIn("print(1)", fresh_probe.stdout)
            evil_log = _git(repo, "log", "--format=%s", "bot/eval-evil-1205", text=True).stdout
            self.assertNotIn("lane: commit verdict artifacts", evil_log)


class RecheckTest(unittest.TestCase):
    def test_fail_demotes_pass_repromotes_and_a_missing_receipt_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", root / "data" / "promotion-rules.json")
            (root / "gate.py").write_text(
                "from pathlib import Path\nimport sys\n"
                "sys.exit(0 if Path('gate.txt').read_text().strip() == 'pass' else 1)\n",
                encoding="utf-8",
            )
            (root / "gate.txt").write_text("fail\n", encoding="utf-8")
            registry = {
                "version": 1,
                "timeout_s": 5,
                "checks": {
                    "stay": {"argv": ["true"], "cage": False},
                    "drop": {"argv": ["python3", "gate.py"], "cage": False},
                    "gramps": "none",
                    "busy": {"argv": ["false"], "cage": False},
                },
            }
            (root / "data" / "i3-health-checks.json").write_text(json.dumps(registry), encoding="utf-8")
            for slug in ("stay", "drop", "gramps", "busy"):
                _stage(root, slug, "I3")
            state = root / "state"
            (state / "eval").mkdir(parents=True)
            (state / "eval" / "busy.pid").write_text(f"{os.getpid()} lane\n", encoding="utf-8")
            first = _recheck(root, state, True)
            self.assertTrue(any(line.startswith("cage:") for line in first), first)
            stay = json.loads((root / "data" / "stages" / "stay.json").read_text(encoding="utf-8"))
            self.assertEqual(stay["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", stay)
            self.assertFalse((root / "eval" / "integrate" / "stay" / "receipt.json").exists())
            report = json.loads((root / "data" / "i3-recheck.json").read_text(encoding="utf-8"))
            by_slug = {row["slug"]: row for row in report["results"]}
            self.assertEqual(by_slug["stay"]["status"], "working")
            self.assertEqual(by_slug["stay"]["reason"], "working; no main-run receipt")
            self.assertIn("working\tstay\tworking; no main-run receipt", first)
            self.assertIsNotNone(by_slug["stay"]["receipt"])
            summary = next(line for line in first if line.startswith("summary\t"))
            self.assertIn("working=1", summary)
            self.assertIn("flagged=1", summary)
            self.assertIn("demoted=1", summary)
            self.assertIn("total=4", summary)
            drop = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(drop["integration_stage"], "I2")
            self.assertTrue(drop["recheck_failed"])
            self.assertEqual(drop["promotion_history"][-1]["result"], "demote")
            self.assertTrue(any(line.startswith("demote\tdrop\t") for line in first))
            frozen = (root / "data" / "stages" / "drop.json").read_bytes()
            again = _recheck(root, state, True)
            self.assertEqual((root / "data" / "stages" / "drop.json").read_bytes(), frozen)
            self.assertFalse(any(line.startswith("demote\tdrop") for line in again))
            gramps = json.loads((root / "data" / "stages" / "gramps.json").read_text(encoding="utf-8"))
            self.assertEqual(gramps["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", gramps)
            self.assertEqual(by_slug["gramps"]["status"], "flagged")
            self.assertEqual(by_slug["gramps"]["reason"], "no probe: no command registered")
            self.assertIn("flag\tgramps\tno probe: no command registered", first)
            self.assertIsNone(by_slug["gramps"]["receipt"])
            busy = json.loads((root / "data" / "stages" / "busy.json").read_text(encoding="utf-8"))
            self.assertEqual(busy["integration_stage"], "I3")
            self.assertEqual(by_slug["busy"]["status"], "skipped")
            (root / "gate.txt").write_text("pass\n", encoding="utf-8")
            promoted = _recheck(root, state, True)
            self.assertIn("promote\tdrop", promoted)
            back = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(back["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", back)
            self.assertEqual(back["promotion_history"][-1]["result"], "promote")
            skipped = _recheck(root, state, False)
            self.assertEqual(skipped, ["skipped week"])

    def test_same_week_recovery_promotes_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", root / "data" / "promotion-rules.json")
            (root / "gate.py").write_text(
                "from pathlib import Path\nimport sys\n"
                "sys.exit(0 if Path('gate.txt').read_text().strip() == 'pass' else 1)\n",
                encoding="utf-8",
            )
            (root / "gate.txt").write_text("fail\n", encoding="utf-8")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"drop": {"argv": ["python3", "gate.py"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "drop", "I3")
            state = root / "state"
            first = _recheck(root, state, True)
            self.assertTrue(any(line.startswith("demote\tdrop") for line in first))
            (root / "gate.txt").write_text("pass\n", encoding="utf-8")
            recovered = _recheck(root, state, False)
            self.assertNotEqual(recovered, ["skipped week"])
            self.assertIn("promote\tdrop", recovered)
            self.assertTrue(any(line.startswith("working\tdrop\t") for line in recovered))
            back = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(back["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", back)
            self.assertEqual(_recheck(root, state, False), ["skipped week"])

    def test_cage_down_flags_a_recheck_and_does_not_demote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", root / "data" / "promotion-rules.json")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"caged": {"argv": ["false"], "cage": True}},
            }), encoding="utf-8")
            _stage(root, "caged", "I3")
            fake = root / "bin" / "docker"
            _fake_docker(fake)
            state_path = root / "docker.json"
            state_path.write_text(json.dumps(_docker_state(agent="exited")), encoding="utf-8")
            env = dict(os.environ, PFY_DOCKER_BIN=str(fake), FAKE_DOCKER_STATE=str(state_path))
            env["PFY_CAGE_AUTO_RECOVER"] = "0"
            env.pop("PFY_LOOP_STATE", None)
            proc = subprocess.run(
                ["python3", str(RECHECK), "--root", str(root), "--state", str(root / "state"), "--force"],
                capture_output=True, text=True, env=env, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("flag\tcaged\tcage-down:", proc.stdout)
            report = json.loads((root / "data" / "i3-recheck.json").read_text(encoding="utf-8"))
            row = report["results"][0]
            self.assertEqual(row["slug"], "caged")
            self.assertEqual(row["status"], "flagged")
            self.assertTrue(row["reason"].startswith("cage-down:"))
            self.assertIsNone(row["receipt"])
            card = json.loads((root / "data" / "stages" / "caged.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", card)

    def test_tick_accepts_the_recheck_report_and_the_demotion(self):
        """A demote plus data/i3-recheck.json is not a stray generated path.

        Fail: commit_generated exits 3 and the tick dies with
        'stray generated paths'. Recover: the tick exits 0, the report is
        on disk, and the I3 card is I2.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "drop-i3": card(
                    "drop-i3",
                    integration_stage="I3",
                    tier_ceiling="I3",
                    evidence=["probe:local"],
                    potential="medium",
                ),
            })
            registry = clone / "data" / "i3-health-checks.json"
            registry.write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"drop-i3": {"argv": ["false"], "cage": False}},
            }) + "\n", encoding="utf-8")
            git(clone, "add", "data/i3-health-checks.json")
            git(clone, "commit", "-m", "fixture recheck")
            git(clone, "push", "origin", "HEAD:main")
            proc, state, wt, _log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            self.assertNotIn("stray generated paths", blob)
            report = json.loads((wt / "data" / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertTrue(report["week"])
            row = next(item for item in report["results"] if item["slug"] == "drop-i3")
            self.assertEqual(row["status"], "demoted")
            updated = json.loads((wt / "data" / "stages" / "drop-i3.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["integration_stage"], "I2")
            self.assertTrue(updated["recheck_failed"])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("drop-i3", status["applied"])
            self.assertGreaterEqual(status["i3_recheck"]["demoted"], 1)
            self.assertTrue(any(line.startswith("demote\tdrop-i3") for line in status["i3_recheck"]["lines"]))
            self.assertIn("data/i3-recheck.json", blob)
            self.assertIn("data/stages/drop-i3.json", blob)


def _cage_env(fake: Path, state_path: Path, loop_state: Path | None = None) -> dict:
    env = dict(os.environ, PFY_DOCKER_BIN=str(fake), FAKE_DOCKER_STATE=str(state_path))
    env.pop("PFY_CAGE_AUTO_RECOVER", None)
    env.pop("PFY_LOOP_STATE", None)
    if loop_state is not None:
        env["PFY_LOOP_STATE"] = str(loop_state)
    return env


def _stopped_stack() -> dict:
    state = _docker_state(agent="exited", mcp="exited", proxy="exited")
    state["status"]["agent-cage-dns"] = "exited"
    state["status"]["other-exited"] = "exited"
    state["started"] = []
    return state


class CageHealthTest(unittest.TestCase):
    def test_agent_down_parks_and_auto_recover_starts_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            fake = td / "bin" / "docker"
            _fake_docker(fake)
            state_path = td / "docker.json"
            loop_state = td / "loop-state"
            state_path.write_text(json.dumps(_stopped_stack()), encoding="utf-8")
            env = _cage_env(fake, state_path)
            # No state dir: default-on recover still does not start anything.
            down = subprocess.run(["python3", str(CAGE)], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(down.returncode, 1, down.stdout)
            self.assertIn("agent-cage-agent not running", down.stdout)
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8")).get("started", []), [])
            # Default (unset) plus a state dir starts only the allowlist.
            env = _cage_env(fake, state_path, loop_state)
            up = subprocess.run(
                ["python3", str(CAGE), "--state", str(loop_state)],
                capture_output=True, text=True, env=env, timeout=20,
            )
            self.assertEqual(up.returncode, 1, up.stdout + up.stderr)
            self.assertIn("agent-cage-proxy not running", up.stdout)
            started = json.loads(state_path.read_text(encoding="utf-8"))["started"]
            self.assertEqual(started, ["agent-cage-agent", "agent-cage-mcp-host"])
            for banned in ("agent-cage-proxy", "agent-cage-dns", "other-exited"):
                self.assertNotIn(banned, started)
            # Inside 6 hours the stamp blocks another start.
            body = json.loads(state_path.read_text(encoding="utf-8"))
            body["status"]["agent-cage-agent"] = "exited"
            body["status"]["agent-cage-mcp-host"] = "exited"
            state_path.write_text(json.dumps(body), encoding="utf-8")
            held = subprocess.run(
                ["python3", str(CAGE), "--state", str(loop_state)],
                capture_output=True, text=True, env=env, timeout=20,
            )
            self.assertEqual(held.returncode, 1, held.stdout)
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["started"], started)
            # A stamp older than 6 hours allows one more pair of starts.
            stamp = loop_state / "cage-auto-recover.stamp"
            old = time.time() - 7 * 3600
            os.utime(stamp, (old, old))
            again = subprocess.run(
                ["python3", str(CAGE), "--state", str(loop_state)],
                capture_output=True, text=True, env=env, timeout=20,
            )
            self.assertEqual(again.returncode, 1, again.stdout)
            restarted = json.loads(state_path.read_text(encoding="utf-8"))["started"]
            self.assertEqual(restarted, started + ["agent-cage-agent", "agent-cage-mcp-host"])
            # Opt-out starts nothing, even with a due stamp.
            os.utime(stamp, (old, old))
            body = json.loads(state_path.read_text(encoding="utf-8"))
            body["status"]["agent-cage-agent"] = "exited"
            body["status"]["agent-cage-mcp-host"] = "exited"
            frozen = list(body["started"])
            state_path.write_text(json.dumps(body), encoding="utf-8")
            env["PFY_CAGE_AUTO_RECOVER"] = "0"
            opted = subprocess.run(
                ["python3", str(CAGE), "--state", str(loop_state)],
                capture_output=True, text=True, env=env, timeout=20,
            )
            self.assertEqual(opted.returncode, 1, opted.stdout)
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["started"], frozen)
            # Proxy network loss names the manual connect. It does not start the proxy.
            bare = _cage_env(fake, state_path)
            state_path.write_text(json.dumps(_docker_state(external=False)), encoding="utf-8")
            proxy = subprocess.run(["python3", str(CAGE)], capture_output=True, text=True, env=bare, timeout=20)
            self.assertEqual(proxy.returncode, 1, proxy.stdout)
            self.assertIn("agent-cage-proxy has no agent-cage_external network", proxy.stdout)
            self.assertIn("docker network connect agent-cage_external agent-cage-proxy", proxy.stdout)
            self.assertEqual(json.loads(state_path.read_text(encoding="utf-8")).get("started", []), [])
            state_path.write_text(json.dumps(_docker_state(upstream="unreachable")), encoding="utf-8")
            upstream = subprocess.run(["python3", str(CAGE)], capture_output=True, text=True, env=bare, timeout=20)
            self.assertIn("upstream unreachable", upstream.stdout)

    def test_docker_cli_error_flags_only_cage_slugs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "promotion-rules.json", root / "data" / "promotion-rules.json")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {
                    "caged": {"argv": ["true"], "cage": True},
                    "plain": {"argv": ["true"], "cage": False},
                },
            }), encoding="utf-8")
            _stage(root, "caged", "I3")
            _stage(root, "plain", "I3")
            env = dict(os.environ, PFY_DOCKER_BIN=str(root / "missing-docker"))
            env["PFY_CAGE_AUTO_RECOVER"] = "0"
            env.pop("PFY_LOOP_STATE", None)
            proc = subprocess.run(
                ["python3", str(RECHECK), "--root", str(root), "--force"],
                capture_output=True, text=True, env=env, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("flag\tcaged\tcage-down:", proc.stdout)
            self.assertIn("docker-cli error", proc.stdout)
            self.assertIn("working\tplain\t", proc.stdout)
            caged = json.loads((root / "data" / "stages" / "caged.json").read_text(encoding="utf-8"))
            plain = json.loads((root / "data" / "stages" / "plain.json").read_text(encoding="utf-8"))
            self.assertEqual(caged["integration_stage"], "I3")
            self.assertEqual(plain["integration_stage"], "I3")

    def test_loop_parks_a_cage_slug_and_launches_it_after_recover(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"cage-tool": card("cage-tool")})
            registry = clone / "data" / "i3-health-checks.json"
            registry.parent.mkdir(parents=True, exist_ok=True)
            registry.write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"cage-tool": {"argv": ["true"], "cage": True}},
            }), encoding="utf-8")
            git(clone, "add", "-A")
            git(clone, "commit", "-m", "cage registry")
            git(clone, "push", "origin", "HEAD:main")
            fake = td / "bin" / "docker"
            _fake_docker(fake)
            state_path = td / "docker.json"
            state_path.write_text(json.dumps(_docker_state(agent="exited")), encoding="utf-8")
            extra = {
                "PFY_DOCKER_BIN": str(fake),
                "FAKE_DOCKER_STATE": str(state_path),
                "PFY_CAGE_CHECK": "1",
                "PFY_CAGE_AUTO_RECOVER": "0",
            }
            proc, state, wt, _log = run_tick(td, clone, extra=extra)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertNotIn("cage-tool", status["launched"])
            self.assertTrue(_reasons(status)["cage-tool"].startswith("cage-down:"), status["skip_reasons"])
            self.assertIn("agent-cage-agent not running", status["cage"])
            needs = (wt / "tmp" / "ops" / "eval" / "catalog-queue" / "needs-mark.tsv").read_text(encoding="utf-8")
            self.assertIn("cage-tool\tcage-down\t", needs)
            shutil.rmtree(state)
            extra["PFY_CAGE_AUTO_RECOVER"] = "1"
            again, state2, _wt2, log2 = run_tick(td, clone, extra=extra)
            self.assertEqual(again.returncode, 0, (again.stdout + again.stderr)[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("cage-tool", status2["launched"])
            self.assertEqual(status2["cage"], "ok")
            self.assertIn("agent-cage-agent", json.loads(state_path.read_text(encoding="utf-8"))["started"])
            self.assertIn("--unit=pfy-lane-eval-cage-tool", log2.read_text(encoding="utf-8"))


def _apply(repo: Path, card_path: Path, verdict: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["python3", str(APPLY), "--root", str(repo), "--card", str(card_path), "--verdict", str(verdict)],
        capture_output=True, text=True, timeout=30,
    )


def _integrate_repo(td: Path) -> tuple[Path, Path]:
    seed = td / "seed"
    bare = td / "origin.git"
    clone = td / "clone"
    seed.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=seed)
    git(seed, "config", "user.email", "lane@example.com")
    git(seed, "config", "user.name", "Lane")
    stubs = {
        "scripts/catalog_check.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
        "scripts/grill_ticket.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
        "scripts/check_no_encoded_payloads.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
        "scripts/test_select.py": (
            "#!/usr/bin/env python3\nimport json\n"
            "print(json.dumps({'mode': 'none', 'reason': 'fixture', 'modules': [], 'changed': [], 'source': 'ast'}))\n"
        ),
        "scripts/run_tests.py": "#!/usr/bin/env python3\nraise SystemExit(3)\n",
        ".gitignore": "tmp/\n",
        "README": "fixture\n",
    }
    for rel, text in stubs.items():
        path = seed / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (seed / "data").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "data" / "promotion-rules.json", seed / "data" / "promotion-rules.json")
    body = {
        "name": "arize-shape",
        "integration_stage": "I1",
        "tier_ceiling": "I3",
        "intent": "staged_evaluation",
        "uses": "Preview large JSON files for an agent.",
        "potential": "medium",
        "non_goals": ["no install"],
        "risk_class": "none",
        "evidence": [
            "https://example.com/arize-shape",
            "license:Apache-2.0",
            "pin:abc123",
            "notes:keep this note",
            "scripts/arize_shape_probe.py",
        ],
    }
    stages = seed / "data" / "stages"
    stages.mkdir(parents=True, exist_ok=True)
    (stages / "arize-shape.json").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "seed")
    subprocess.check_call(["git", "init", "--bare", "-q", str(bare)])
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-q", "-u", "origin", "main")
    subprocess.check_call(["git", "--git-dir", str(bare), "symbolic-ref", "HEAD", "refs/heads/main"])
    subprocess.check_call(["git", "clone", "-q", str(bare), str(clone)])
    git(clone, "config", "user.email", "lane@example.com")
    git(clone, "config", "user.name", "Lane")
    return clone, bare


def _write_integrate_grok(path: Path, log: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        set -e
        if [ "${{PFY_MODEL_LOCK_HELD:-}}" != "1" ]; then
          echo "model lock not held" >&2
          exit 1
        fi
        printf '%s\\n' "$*" >> {log}
        prompt=""
        prev=""
        for arg in "$@"; do
          if [ "$prev" = "--prompt-file" ]; then prompt=$arg; fi
          prev=$arg
        done
        if grep -q "Self-review" "$prompt"; then exit 0; fi
        sha=$(git rev-parse origin/main)
        mkdir -p eval/integrate/arize-shape
        python3 - "$sha" << 'PY'
        import json, sys
        from pathlib import Path
        sha = sys.argv[1]
        Path("eval/integrate/arize-shape/VERDICT.json").write_text(json.dumps({{
            "metric": "probe_score", "threshold": 1, "value_gate": "pass",
            "modularity_gate": "pass", "proposed_stage": "I3",
        }}) + "\\n", encoding="utf-8")
        Path("eval/integrate/arize-shape/receipt.json").write_text(json.dumps({{
            "slug": "arize-shape", "run_kind": "pipeline", "main_sha": sha,
            "run_id": "run-arize", "started": "2026-11-08T00:00:00Z",
            "finished": "2026-11-08T00:01:00Z", "outcome": "ok",
            "tool_version": "0", "did": "ran the probe",
        }}) + "\\n", encoding="utf-8")
        PY
        exit 0
    """), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _git(repo: Path, *args: str, text: bool = False) -> subprocess.CompletedProcess:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
    )
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=text, check=not text, env=env, timeout=60)


def _write_tree(wt: Path, slug: str, body: str) -> None:
    base = wt / "eval" / "evals" / slug
    base.mkdir(parents=True, exist_ok=True)
    (base / "VERDICT.json").write_text(body, encoding="utf-8")
    (base / "probe.py").write_text("print(1)\n", encoding="utf-8")
    (base / "results.json").write_text('{"ok": 1}\n', encoding="utf-8")


def _park(state: Path, slug: str, reason: str, now: float) -> None:
    state.mkdir(parents=True, exist_ok=True)
    marker = state / f"{slug}.parked"
    marker.write_text(reason + "\n", encoding="utf-8")
    os.utime(marker, (now - 3 * HOUR, now - 3 * HOUR))


def _stage(root: Path, slug: str, stage: str) -> None:
    path = root / "data" / "stages" / f"{slug}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "name": slug,
        "integration_stage": stage,
        "tier_ceiling": "I3",
        "evidence": ["probe:local"],
    }, indent=2) + "\n", encoding="utf-8")


def _recheck(root: Path, state: Path, force: bool) -> list[str]:
    import scripts.catalog_i3_recheck as mod
    return mod.recheck(root, state, force, NOW)


PROBED_SLUGS = (
    "agent-cage-pnnl",
    "bumblebee",
    "destructive-command-guard",
    "headson",
    "llama-cpp-ngram-mod",
    "neatroots",
    "ollama",
    "opencode-mem",
    "project-process-bootstrap",
    "sandlock",
    "skillspector",
    "sponsio",
    "taste-skill",
)


class ProbeRegistryTest(unittest.TestCase):
    def test_thirteen_tools_call_the_probe_and_skill_up_stays_unprobed(self):
        data = json.loads((ROOT / "data" / "i3-health-checks.json").read_text(encoding="utf-8"))
        checks = data["checks"]
        for slug in PROBED_SLUGS:
            entry = checks[slug]
            self.assertEqual(entry["argv"], ["python3", "scripts/i3_probes.py", slug])
            self.assertIs(entry["cage"], False)
            self.assertEqual(entry["timeout_s"], 10)
        skill = checks["skill-up"]
        self.assertEqual(
            skill["none"],
            "no probe: catch-up report and entry only, no host binary or service",
        )
        self.assertNotIn("argv", skill)
        self.assertEqual(checks["hiroute"]["argv"][0], "bash")
        self.assertIs(checks["write-guard-mcp"]["cage"], True)
        self.assertEqual(checks["grok-cli-bootstrap"]["argv"][1], "bootstrap/grok-cli/scripts/verify_skills.py")

    def test_version_bin_passes_and_a_missing_binary_fails(self):
        probe = ROOT / "scripts" / "i3_probes.py"
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            binary = td / "bumblebee"
            binary.write_text("#!/bin/sh\necho 'bumblebee v9'\n", encoding="utf-8")
            binary.chmod(0o755)
            ok = subprocess.run(
                ["python3", str(probe), "bumblebee"],
                capture_output=True, text=True, timeout=15,
                env=dict(os.environ, PFY_BUMBLEBEE_BIN=str(binary)),
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("bumblebee v9", ok.stdout)
            missing = subprocess.run(
                ["python3", str(probe), "bumblebee"],
                capture_output=True, text=True, timeout=15,
                env=dict(os.environ, PFY_BUMBLEBEE_BIN=str(td / "missing")),
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("bumblebee binary missing", missing.stderr)

    def test_ollama_loopback_passes_and_a_closed_port_fails(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - stdlib name
                body = b'{"models":[],"pad":"' + (b"x" * 5000) + b'"}'
                if self.path != "/api/tags":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):  # noqa: A003
                return

        probe = ROOT / "scripts" / "i3_probes.py"
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            ok = subprocess.run(
                ["python3", str(probe), "ollama"],
                capture_output=True, text=True, timeout=15,
                env=dict(os.environ, PFY_OLLAMA_URL="http://127.0.0.1:%s/api/tags" % port),
            )
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout.strip(), "GET /api/tags HTTP 200")
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()
        closed = subprocess.run(
            ["python3", str(probe), "ollama"],
            capture_output=True, text=True, timeout=15,
            env=dict(os.environ, PFY_OLLAMA_URL="http://127.0.0.1:%s/api/tags" % closed_port),
        )
        self.assertNotEqual(closed.returncode, 0)
        self.assertIn("unreachable", closed.stderr)
        refused = subprocess.run(
            ["python3", str(probe), "ollama"],
            capture_output=True, text=True, timeout=15,
            env=dict(os.environ, PFY_OLLAMA_URL="http://example.invalid/api/tags"),
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("non-loopback", refused.stderr)


class TickLivePathTest(unittest.TestCase):
    def test_cage_check_defaults_on_and_opt_out_lets_the_slug_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"cage-tool": card("cage-tool")})
            (clone / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"cage-tool": {"argv": ["true"], "cage": True}},
            }) + "\n", encoding="utf-8")
            git(clone, "add", "-A")
            git(clone, "commit", "-m", "cage registry")
            git(clone, "push", "origin", "HEAD:main")
            fake = td / "bin" / "docker"
            _fake_docker(fake)
            state_path = td / "docker.json"
            state_path.write_text(json.dumps(_docker_state(agent="exited")), encoding="utf-8")
            extra = {
                "PFY_DOCKER_BIN": str(fake),
                "FAKE_DOCKER_STATE": str(state_path),
                "PFY_CAGE_CHECK": "__unset__",
                "PFY_CAGE_AUTO_RECOVER": "0",
            }
            proc, state, _wt, _log = run_tick(td, clone, extra=extra)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertNotIn("cage-tool", status["launched"])
            self.assertTrue(_reasons(status)["cage-tool"].startswith("cage-down:"))
            shutil.rmtree(state)
            extra["PFY_CAGE_CHECK"] = "0"
            again, state2, _wt2, _log2 = run_tick(td, clone, extra=extra)
            self.assertEqual(again.returncode, 0, (again.stdout + again.stderr)[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("cage-tool", status2["launched"])
            self.assertEqual(status2["cage"], "")

    def test_recheck_demote_commits_and_the_next_tick_promotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "drop-i3": card(
                    "drop-i3",
                    integration_stage="I3",
                    tier_ceiling="I3",
                    evidence=["probe:local"],
                    potential="medium",
                ),
            })
            gate = td / "probe-gate.txt"
            gate.write_text("fail\n", encoding="utf-8")
            (clone / "gate.py").write_text(
                "import os, sys\nfrom pathlib import Path\n"
                "sys.exit(0 if Path(os.environ['PFY_GATE_FILE']).read_text().strip() == 'pass' else 1)\n",
                encoding="utf-8",
            )
            (clone / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"drop-i3": {"argv": ["python3", "gate.py"], "cage": False}},
            }) + "\n", encoding="utf-8")
            git(clone, "config", "commit.gpgsign", "false")
            git(clone, "add", "-A")
            git(clone, "commit", "-m", "fixture gate")
            git(clone, "push", "origin", "HEAD:main")
            day = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y%m%d")
            (td / "state").mkdir()
            (td / "state" / ("started-%s" % day)).write_text("20\n", encoding="utf-8")
            extra = {
                "PFY_LOOP_NO_PUSH": "0",
                "PFY_GATE_FILE": str(gate),
                "PFY_CAGE_CHECK": "0",
                "PFY_CAGE_AUTO_RECOVER": "0",
            }
            proc, state, _wt, _log = run_tick(td, clone, extra=extra)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            bare = td / "origin.git"
            remote = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/drop-i3.json"],
                text=True,
            ))
            self.assertEqual(remote["integration_stage"], "I2")
            self.assertTrue(remote["recheck_failed"])
            subject = subprocess.check_output(
                ["git", "--git-dir", str(bare), "log", "-1", "--format=%s", "main"],
                text=True,
            )
            self.assertIn("catalog: regenerate loop outputs", subject)
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("drop-i3", status["applied"])
            self.assertGreaterEqual(status["i3_recheck"]["demoted"], 1)
            gate.write_text("pass\n", encoding="utf-8")
            shutil.rmtree(state)
            again, state2, _wt2, _log2 = run_tick(td, clone, extra=extra)
            blob2 = again.stdout + "\n" + again.stderr
            self.assertEqual(again.returncode, 0, blob2[-4000:])
            remote2 = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/drop-i3.json"],
                text=True,
            ))
            self.assertEqual(remote2["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", remote2)
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("drop-i3", status2["applied"])
            self.assertTrue(any(line.startswith("promote\tdrop-i3") for line in status2["i3_recheck"]["lines"]))

    def test_recheck_opt_out_leaves_the_card_at_i3(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "drop-i3": card(
                    "drop-i3",
                    integration_stage="I3",
                    tier_ceiling="I3",
                    evidence=["probe:local"],
                    potential="medium",
                ),
            })
            (clone / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"drop-i3": {"argv": ["false"], "cage": False}},
            }) + "\n", encoding="utf-8")
            git(clone, "add", "-A")
            git(clone, "commit", "-m", "fixture false check")
            git(clone, "push", "origin", "HEAD:main")
            proc, state, wt, _log = run_tick(td, clone, extra={"PFY_I3_RECHECK": "0"})
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            card_now = json.loads((wt / "data" / "stages" / "drop-i3.json").read_text(encoding="utf-8"))
            self.assertEqual(card_now["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", card_now)
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["i3_recheck"]["lines"], ["opt-out"])
            self.assertNotIn("drop-i3", status["applied"])

    def test_tick_reapplies_a_refused_arize_verdict_and_the_lane_reaches_i3(self):
        """No manual apply. The tick retries the refuse, then the next tick launches."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            slug = "arize-shape"
            clone = build_repo(td, {
                slug: card(
                    slug,
                    integration_stage="I1",
                    tier_ceiling="I3",
                    potential="medium",
                    uses="Preview large JSON files for an agent.",
                    evidence=[
                        "https://example.com/arize-shape",
                        "license:Apache-2.0",
                        "pin:abc123",
                        "notes:keep this note",
                        "scripts/arize_shape_probe.py",
                    ],
                    promotion_history=[{
                        "kind": "stage",
                        "from": "I1",
                        "to": "I3",
                        "result": "refuse",
                        "date": "2026-11-11",
                        "verdict": "eval/evals/arize-shape/VERDICT.json",
                        "failed": [
                            {"rule": "R-evidence", "detail": "evidence I1"},
                            {"rule": "R-main-receipt", "detail": "missing-main-receipt"},
                        ],
                    }],
                ),
            })
            stubs = {
                # Imported by apply (self_pipeline_problems) and executed by the lane.
                "scripts/catalog_check.py": (
                    "#!/usr/bin/env python3\n"
                    "def self_pipeline_problems(name, card):\n"
                    "    return []\n"
                    "if __name__ == '__main__':\n"
                    "    raise SystemExit(0)\n"
                ),
                "scripts/grill_ticket.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
                "scripts/check_no_encoded_payloads.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
                "scripts/test_select.py": (
                    "#!/usr/bin/env python3\nimport json\n"
                    "print(json.dumps({'mode': 'none', 'reason': 'fixture', 'modules': [], 'changed': [], 'source': 'ast'}))\n"
                ),
                "scripts/run_tests.py": "#!/usr/bin/env python3\nraise SystemExit(3)\n",
                "scripts/arize_shape_probe.py": "print('probe')\n",
            }
            for rel, text in stubs.items():
                path = clone / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            probed = clone / "eval" / "evals" / slug
            probed.mkdir(parents=True)
            (probed / "results.json").write_text('{"ok": 1}\n', encoding="utf-8")
            (probed / "probe.py").write_text("print('probe')\n", encoding="utf-8")
            (probed / "VERDICT.json").write_text(json.dumps({
                "metric": "probe_score",
                "threshold": 1,
                "value_gate": "pass",
                "modularity_gate": "pass",
                "proposed_stage": "I3",
            }) + "\n", encoding="utf-8")
            git(clone, "config", "commit.gpgsign", "false")
            git(clone, "add", "-A")
            git(clone, "commit", "-m", "refused arize-shape")
            git(clone, "push", "origin", "HEAD:main")
            day = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y%m%d")
            (td / "state").mkdir()
            (td / "state" / ("started-%s" % day)).write_text("20\n", encoding="utf-8")
            extra = {
                "PFY_LOOP_NO_PUSH": "0",
                "PFY_MAIN_GREEN": "1",
                "PFY_CAGE_CHECK": "0",
                "PFY_CAGE_AUTO_RECOVER": "0",
            }
            first, state, _wt, log1 = run_tick(td, clone, extra=extra)
            blob = first.stdout + "\n" + first.stderr
            self.assertEqual(first.returncode, 0, blob[-4000:])
            bare = td / "origin.git"
            remote = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/arize-shape.json"],
                text=True,
            ))
            self.assertEqual(remote["integration_stage"], "I2", blob[-2500:])
            self.assertIn("path:scripts/arize_shape_probe.py", remote["evidence"])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn(slug, status["applied"])
            self.assertNotIn(slug, status["launched"])
            self.assertTrue(any("promote" in line and slug in line for line in status["rule_retry"]))
            self.assertNotIn("integrate_lane.sh", log1.read_text(encoding="utf-8") if log1.exists() else "")
            shutil.rmtree(state)
            second, state2, _wt2, log2 = run_tick(td, clone, extra=extra)
            blob2 = second.stdout + "\n" + second.stderr
            self.assertEqual(second.returncode, 0, blob2[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn(slug, status2["launched"])
            launched = log2.read_text(encoding="utf-8")
            self.assertIn("integrate_lane.sh", launched)
            self.assertIn("--slug arize-shape", launched)
            subprocess.check_call(["git", "-C", str(clone), "fetch", "-q", "origin"])
            subprocess.check_call(["git", "-C", str(clone), "reset", "-q", "--hard", "origin/main"])
            pre_land = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True,
            ).strip()
            grok_log = td / "grok.log"
            grok = td / "bin" / "grok"
            _write_integrate_grok(grok, grok_log)
            env = {key: value for key, value in os.environ.items() if key != "PFY_OPS_ROOT"}
            env.update({
                "PATH": str(td / "bin") + os.pathsep + env.get("PATH", ""),
                "PFY_GROK_BIN": str(grok),
                "PFY_MODEL_LOCK": str(td / "model.lock"),
                "PFY_CLOUD_YES": "1",
                "PFY_CLOUD_MAX_USD": "99",
                "PFY_LOOP_STATE": str(td / "loopstate"),
                "PFY_DCG_DISABLE": "1",
                "PFY_MAIN_GREEN": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            })
            (clone / "tmp").mkdir(exist_ok=True)
            (clone / "tmp" / "TICKET-arize-shape.md").write_text("arize-shape ticket\n", encoding="utf-8")
            run = subprocess.run(
                ["bash", str(INTEGRATE), "--root", str(clone), "--slug", slug, "--date", "1205",
                 "--ticket", str(clone / "tmp" / "TICKET-arize-shape.md")],
                cwd=clone, env=env, capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(run.returncode, 0, run.stderr[-4000:] + run.stdout[-2000:])
            landed_card = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/arize-shape.json"],
                text=True,
            ))
            self.assertEqual(landed_card["integration_stage"], "I3")
            self.assertIn("receipt:eval/integrate/arize-shape/receipt.json", landed_card["evidence"])
            receipt = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:eval/integrate/arize-shape/receipt.json"],
                text=True,
            ))
            self.assertEqual(receipt["main_sha"], pre_land)
            self.assertEqual(receipt["run_kind"], "pipeline")
            marker = (td / "loopstate" / "integrate" / "LANDED_arize-shape").read_text(encoding="utf-8").strip()
            self.assertTrue(marker)


if __name__ == "__main__":
    unittest.main()
