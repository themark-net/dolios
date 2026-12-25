"""One catalog loop tick against a local bare remote and a systemd-run stub.

No network and no model. The tick is the real scripts/catalog_loop.sh, which
prepares a worktree with scripts/loop_worktree.sh.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LOOP = ROOT / "scripts" / "catalog_loop.sh"
COPY_REL = (
    "scripts/catalog_loop.sh",
    "scripts/legacy_user_units.sh",
    "scripts/lane_dead_sweep.py",
    "scripts/state_write.py",
    "scripts/stale_wt_archive.py",
    "scripts/integrate_main_recheck.py",
    "scripts/supersede_check.py",
    "scripts/supersede_recheck_lane.sh",
    "data/supersede-watchlist.json",
    "scripts/catalog_counts.py",
    "scripts/catalog_eval_queue.py",
    "scripts/catalog_apply_verdict.py",
    "scripts/catalog_auto_raise.py",
    "scripts/promotion_rules.py",
    "scripts/catalog_fit_triage.py",
    "scripts/dolios_jev_230.py",
    "data/promotion-rules.json",
    "scripts/catalog_needs_mark.py",
    "scripts/catalog_park_retry.py",
    "scripts/lane_path_guard.py",
    "scripts/catalog_i3_recheck.py",
    "scripts/i3_report_schema.py",
    "scripts/cage_health.py",
    "scripts/i3_probes.py",
    "data/i3-health-checks.json",
    "scripts/ops_paths.py",
    "scripts/catalog_card_guard.py",
    "scripts/integrate_intake.py",
    "scripts/catalog_check.py",
    "dolioslib/__init__.py",
    "dolioslib/version.py",
    "dolioslib/model_choice.py",
    "dolioslib/cloud_cost_gate.py",
    "config/model-choice.json",
    "data/model-prices.json",
    "dolioslib/stage_registry.py",
    "dolioslib/registry.py",
    "dolioslib/untrusted_text.py",
    "scripts/integrate_ticket.py",
)


def _start_time(pid: int) -> str:
    stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    return stat.rsplit(")", 1)[1].split()[19]


def card(slug, **extra):
    body = {
        "name": slug,
        "integration_stage": "I0",
        "intent": "staged_evaluation",
        "next_gate": "eval",
        "entry": "",
        "uses": "format logs",
        "features": [],
        "tags": [],
        "potential": "ambiguous",
        "non_goals": ["no install"],
        "evidence": [],
        "tier_ceiling": "I1",
        "risk_class": "none",
    }
    body.update(extra)
    return body


def git(repo, *args):
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Lane",
        "GIT_AUTHOR_EMAIL": "lane@example.com",
        "GIT_COMMITTER_NAME": "Lane",
        "GIT_COMMITTER_EMAIL": "lane@example.com",
        "GIT_TERMINAL_PROMPT": "0",
    })
    subprocess.check_call(["git", *args], cwd=repo, env=env)


def write_stub(path: Path, log: Path, code: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\nprintf '%%s\\n' \"$*\" >> '%s'\nexit %s\n" % (log, code),
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def build_repo(td: Path, cards: dict[str, dict]) -> Path:
    seed = td / "seed"
    bare = td / "origin.git"
    clone = td / "clone"
    seed.mkdir()
    subprocess.check_call(["git", "init", "-b", "main", str(seed)])
    git(seed, "config", "user.email", "lane@example.com")
    git(seed, "config", "user.name", "Lane")
    for rel in COPY_REL:
        dest = seed / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    # The real watchlist's last_checked ages past recheck_days. supersede_check
    # then reports stale and catalog_loop.sh queues a supersede-recheck lane
    # that takes a launch slot. Stamp today in this seed only; every other
    # field stays, and the stale-watchlist test overwrites the dates itself.
    watch = seed / "data" / "supersede-watchlist.json"
    watched = json.loads(watch.read_text(encoding="utf-8"))
    checked = date.today().isoformat()
    for proj in watched["projects"]:
        proj["last_checked"] = checked
    watch.write_text(json.dumps(watched, indent=2) + "\n", encoding="utf-8")
    os.chmod(seed / "scripts" / "catalog_loop.sh", 0o755)
    os.chmod(seed / "scripts" / "supersede_recheck_lane.sh", 0o755)
    os.chmod(seed / "scripts" / "i3_probes.py", 0o755)
    stages = seed / "data" / "stages"
    stages.mkdir(parents=True)
    (stages / "_registry.json").write_text('{"version": "1"}\n', encoding="utf-8")
    for slug, body in cards.items():
        (stages / f"{slug}.json").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    queue = seed / "eval" / "catalog-queue"
    queue.mkdir(parents=True)
    (queue / "exclusions.tsv").write_text("slug\treason\nzz-mark\tneeds the operator\n", encoding="utf-8")
    # Match the real repo: lane tickets live under tmp/ and must not look like catalog output.
    (seed / ".gitignore").write_text("tmp/\n", encoding="utf-8")
    verdict = seed / "eval" / "evals" / "aa-raise" / "VERDICT.json"
    verdict.parent.mkdir(parents=True, exist_ok=True)
    verdict.write_text(json.dumps({
        "metric": "probe_score",
        "threshold": 1,
        "value_gate": "pass",
        "modularity_gate": "pass",
        "proposed_stage": "I2",
    }, indent=2) + "\n", encoding="utf-8")
    git(seed, "add", ".")
    git(seed, "commit", "-m", "seed")
    subprocess.check_call(["git", "init", "--bare", str(bare)])
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-u", "origin", "main")
    subprocess.check_call(["git", "--git-dir", str(bare), "symbolic-ref", "HEAD", "refs/heads/main"])
    subprocess.check_call(["git", "clone", str(bare), str(clone)])
    git(clone, "config", "user.email", "lane@example.com")
    git(clone, "config", "user.name", "Lane")
    return clone


COLD_SYSTEMCTL = r'''#!/bin/sh
# Cold host: no legacy units, nothing active. Keeps tick tests off the host systemctl.
case "$2" in
  list-unit-files|list-units) exit 0 ;;
  is-enabled) printf 'not-found\n'; exit 4 ;;
  is-active) printf 'inactive\n'; exit 3 ;;
esac
exit 0
'''


def cold_systemctl(td: Path) -> str:
    """Path to a stub systemctl that reports a host with no legacy units."""
    stub = Path(td) / "bin" / "systemctl-cold-default"
    if not stub.exists():
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text(COLD_SYSTEMCTL, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    return str(stub)


def run_tick(td: Path, clone: Path, code: int = 0, ops: Path | None = None, extra: dict | None = None):
    state = td / "state"
    wt = td / "wt"
    for name in ("integrate", "integrate2", "evq"):
        (td / name).mkdir(exist_ok=True)
    state.mkdir(exist_ok=True)
    log = td / "systemd.log"
    stub = td / "bin" / "systemd-run"
    write_stub(stub, log, code)
    env = os.environ.copy()
    env["DOLIOS_SYSTEMCTL"] = cold_systemctl(td)
    env.update({
        "DOLIOS_LOOP_STATE": str(state),
        "DOLIOS_LOOP_REPO": str(clone),
        "DOLIOS_LOOP_WT": str(wt),
        "DOLIOS_LOOP_NO_PUSH": "1",
        "DOLIOS_SYSTEMD_RUN": str(stub),
        "DOLIOS_INTEGRATE_ROOT": str(td / "integrate"),
        "DOLIOS_INTEGRATE2_ROOT": str(td / "integrate2"),
        "DOLIOS_EVQ_ROOT": str(td / "evq"),
        "DOLIOS_GROK_BIN": str(td / "bin" / "grok"),
        "DOLIOS_DCG_DISABLE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_TERMINAL_PROMPT": "0",
    })
    env.pop("DOLIOS_OPS_ROOT", None)
    env.pop("DOLIOS_CLOUD_MAX_USD", None)
    env.pop("DOLIOS_I3_RECHECK", None)
    env.pop("DOLIOS_I3_RECHECK_FORCE", None)
    env.pop("DOLIOS_MAIN_GREEN", None)
    # The live tick inspects docker and may start the two allowlisted
    # containers. Tests opt in with a fake docker. A caller passes
    # "__unset__" to prove the code default.
    env["DOLIOS_CAGE_CHECK"] = "0"
    env["DOLIOS_CAGE_AUTO_RECOVER"] = "0"
    env["DOLIOS_MODEL_NO_PAID"] = "1"
    env["DOLIOS_MODEL_CHOICE_PATH"] = str(td / "model-choice.json")
    env["DOLIOS_COMPARE_STATE_PATH"] = str(td / "model-compare.json")
    env["XDG_CONFIG_HOME"] = str(td / "xdg-config")
    env["XDG_STATE_HOME"] = str(td / "xdg-state")
    for key in (
        "DOLIOS_MODEL_CATALOG_FIT",
        "DOLIOS_MODEL_EVAL_SUITE",
        "DOLIOS_MODEL_MATRIX",
        "DOLIOS_MODEL_DECISION_ROUTE",
        "DOLIOS_MODEL_BUILD_LANE",
        "DOLIOS_CATFIT_MODEL",
        "DOLIOS_JEV_MODEL",
    ):
        env.pop(key, None)
    for key in (
        "DOLIOS_CATFIT_MOCK",
        "DOLIOS_CATFIT_MODEL",
        "DOLIOS_CATFIT_FALLBACK_MODEL",
        "DOLIOS_CATFIT_HOST",
        "DOLIOS_CATFIT_TIMEOUT",
        "DOLIOS_CATFIT_PER_TICK",
    ):
        env.pop(key, None)
    if ops is not None:
        env["DOLIOS_OPS_ROOT"] = str(ops)
    if extra:
        for key, value in extra.items():
            if value is None or value == "__unset__":
                env.pop(key, None)
            else:
                env[key] = value
    # Own session: on a timeout the whole group dies, so no child (a stuck cp,
    # a probe) outlives the test.
    child = subprocess.Popen(
        ["bash", str(LOOP)],
        cwd=td,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = child.communicate(timeout=90)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.communicate()
        raise
    proc = subprocess.CompletedProcess(child.args, child.returncode, out, err)
    return proc, state, wt, log


def open_integrate(slug):
    return card(
        slug,
        integration_stage="I2",
        tier_ceiling="I3",
        evidence=["probe:local"],
        potential="medium",
    )


class CatalogLoopTickTest(unittest.TestCase):
    def test_stop_exits_without_launching(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            state = td / "state"
            state.mkdir()
            (state / "STOP").write_text("stop\n", encoding="utf-8")
            log = td / "systemd.log"
            stub = td / "bin" / "systemd-run"
            write_stub(stub, log, 0)
            env = os.environ.copy()
            env["DOLIOS_SYSTEMCTL"] = cold_systemctl(td)
            env["DOLIOS_LOOP_STATE"] = str(state)
            env["DOLIOS_LOOP_NO_PUSH"] = "1"
            env["DOLIOS_SYSTEMD_RUN"] = str(stub)
            proc = subprocess.run(
                ["bash", str(LOOP)],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertFalse(log.exists())
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "stopped")
            self.assertEqual(status["launched"], [])

    def test_launch_skips_and_second_tick_is_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            cards = {
                "aa-evq": card("aa-evq"),
                # Structured requests (2026-12-25); prose still gates host promotion
                # for a category with no structured field.
                # Hard stops gate host promotion only, so stage these at I2 with
                # an I3 ceiling: launching them is an integrate (host) lane and
                # the stop genuinely blocks it. aa-prose sits at I3 so it neither
                # launches nor takes a slot.
                "aa-gpu": open_integrate("aa-gpu") | {"requires_gpu": True},
                "aa-huge": open_integrate("aa-huge") | {"download_gb": 37.6},
                "aa-prose": card("aa-prose", integration_stage="I3", tier_ceiling="I3",
                                 evidence=["probe:local"], uses="needs a gpu to pull a 37.6 GB pack"),
                "aa-i3": card("aa-i3", integration_stage="I3", tier_ceiling="I3", evidence=["probe:local"]),
                "aa-int": open_integrate("aa-int"),
                "aa-iopen": open_integrate("aa-iopen"),
                "aa-landed": open_integrate("aa-landed"),
                "aa-money": open_integrate("aa-money") | {"risk_class": "live-money"},
                "aa-raise": card("aa-raise"),
                "aa-sec": card("aa-sec", risk_class="security"),
                "aa-stay": card("aa-stay", integration_stage="I4", tier_ceiling="I4"),
                "aa-take": open_integrate("aa-take") | {"risk_class": "runtime-takeover"},
                "aa-unknown": card("aa-unknown", risk_class="mystery", uses=""),
                "zz-open": card("zz-open"),
            }
            clone = build_repo(td, cards)
            # A real VERDICT.json keeps the legacy evq marker as "done". Without
            # it the marker is ignored and aa-evq would take zz-open's slot.
            taken = clone / "eval" / "evals" / "aa-evq" / "VERDICT.json"
            taken.parent.mkdir(parents=True, exist_ok=True)
            taken.write_text('{"metric": "probe_score", "threshold": 1, "value_gate": "pass", "modularity_gate": "pass", "proposed_stage": "I1"}\n', encoding="utf-8")
            git(clone, "add", "eval/evals/aa-evq/VERDICT.json")
            git(clone, "commit", "-m", "aa-evq verdict")
            git(clone, "push", "origin", "HEAD:main")
            (td / "integrate2").mkdir()
            (td / "integrate2" / "aa-int.dispatched").write_text("pid 1\n", encoding="utf-8")
            (td / "integrate2" / "LANDED_aa-landed").write_text("abc\n", encoding="utf-8")
            (td / "evq").mkdir()
            (td / "evq" / "aa-evq.done").write_text("done\n", encoding="utf-8")
            (td / "state").mkdir()
            (td / "state" / "QUOTA_STOP.auto").write_text("stale\n", encoding="utf-8")
            proc, state, wt, log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok", blob[-2000:])
            self.assertFalse((state / "QUOTA_STOP.auto").exists())
            launched = set(status["launched"])
            # aa-sec: security scanner or guard, raised to I2 and launched under sandlock.
            self.assertEqual(launched, {"aa-iopen", "aa-raise", "aa-sec", "zz-open"})
            # The I2 host-promotion cards with a structured hard stop are skipped.
            reasons = {row["slug"]: row["reason"] for row in status.get("skip_reasons", [])}
            for slug in ("aa-gpu", "aa-huge", "aa-money", "aa-take"):
                self.assertIn(slug, reasons, reasons)
            text = log.read_text(encoding="utf-8")
            self.assertIn("--unit=dolios-lane-integrate-aa-iopen", text)
            self.assertIn("--unit=dolios-lane-eval-aa-raise", text)
            self.assertIn("--unit=dolios-lane-eval-zz-open", text)
            self.assertIn("--property=Nice=10", text)
            self.assertNotIn("DOLIOS_CLOUD_MAX_USD", text)
            self.assertEqual(text.count("--unit=dolios-lane-eval-zz-open"), 1)
            sec_line = [line for line in text.splitlines() if "dolios-lane-eval-aa-sec" in line]
            self.assertEqual(len(sec_line), 1, text)
            self.assertIn("DOLIOS_LANE_SANDBOX=sandlock", sec_line[0])
            self.assertNotIn("DOLIOS_LANE_SANDBOX", " ".join(line for line in text.splitlines() if "aa-sec" not in line))
            sec = json.loads((wt / "data" / "stages" / "aa-sec.json").read_text(encoding="utf-8"))
            self.assertEqual(sec["tier_ceiling"], "I2")
            self.assertEqual(sec["ceiling_history"][-1]["to"], "I2")
            for slug in ("aa-int", "aa-landed", "aa-evq", "aa-gpu", "aa-huge", "aa-money", "aa-take",
                         "aa-prose", "aa-unknown"):
                self.assertNotIn(slug, text, slug)
            ticket = (wt / "tmp" / "TICKET-aa-iopen.md").read_text(encoding="utf-8")
            self.assertIn("catalog-integrate-lane", ticket)
            self.assertIn("aa-iopen", ticket)
            raised = json.loads((wt / "data" / "stages" / "aa-raise.json").read_text(encoding="utf-8"))
            self.assertEqual(raised["tier_ceiling"], "I3")
            self.assertEqual(raised["ceiling_history"][-1]["by"], "catalog_loop")
            self.assertEqual(raised["ceiling_history"][-1]["to"], "I3")
            stayed = json.loads((wt / "data" / "stages" / "aa-i3.json").read_text(encoding="utf-8"))
            self.assertEqual(stayed["tier_ceiling"], "I3")
            self.assertEqual(stayed["integration_stage"], "I3")
            high = json.loads((wt / "data" / "stages" / "aa-stay.json").read_text(encoding="utf-8"))
            self.assertEqual(high["tier_ceiling"], "I4")
            # Operator queue: never in the public tree. Unset DOLIOS_OPS_ROOT puts
            # it under the worktree's gitignored tmp/ops/.
            self.assertFalse((wt / "eval" / "catalog-queue" / "needs-mark.tsv").exists())
            needs = (wt / "tmp" / "ops" / "eval" / "catalog-queue" / "needs-mark.tsv").read_bytes()
            needs_text = needs.decode("utf-8")
            self.assertTrue(needs_text.startswith("slug\tkind\treason\tevidence\tsince\n"))
            self.assertNotIn(str(td), needs_text)
            # Only hard stops are rows, each naming its rule (data/promotion-rules.json).
            self.assertIn("aa-gpu\thard-stop\tHS-gpu-unapproved: ", needs_text)
            self.assertIn("aa-huge\thard-stop\tHS-pull-over-25gb-unapproved: ", needs_text)
            self.assertNotIn("aa-sec\t", needs_text)
            self.assertIn("aa-money\thard-stop\tHS-live-money: ", needs_text)
            self.assertIn("aa-take\thard-stop\tHS-runtime-takeover: ", needs_text)
            # Unknown risk and a demotion flag are failed rules, not rows.
            self.assertNotIn("aa-unknown\t", needs_text)
            self.assertNotIn("aa-i3\t", needs_text)
            # Host promotion falls back to prose while the card has no structured
            # GPU or size field (Reviewer B1): aa-prose gets its needs-mark rows.
            self.assertIn("aa-prose\thard-stop\tHS-gpu-unapproved: ", needs_text)
            self.assertIn("aa-prose\thard-stop\tHS-pull-over-25gb-unapproved: ", needs_text)
            self.assertNotIn("\naa-iopen\t", "\n" + needs_text)
            self.assertNotIn("\naa-int\t", "\n" + needs_text)
            log.write_text("", encoding="utf-8")
            again, state2, wt2, log2 = run_tick(td, clone)
            self.assertEqual(again.returncode, 0, (again.stdout + again.stderr)[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status2["launched"], [])
            self.assertEqual(log2.read_text(encoding="utf-8"), "")
            self.assertEqual((wt2 / "tmp" / "ops" / "eval" / "catalog-queue" / "needs-mark.tsv").read_bytes(), needs)

    def test_needs_mark_goes_to_the_ops_checkout_not_public(self):
        """Fail: needs-mark.tsv shows up in the public worktree or its commit list.
        Recovery: write it under DOLIOS_OPS_ROOT and drop it from path_allowed."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"aa-gpu": card("aa-gpu", requires_gpu=True), "zz-open": card("zz-open")})
            ops = td / "ops"
            ops.mkdir()
            subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=ops)
            proc, state, wt, _log = run_tick(td, clone, ops=ops)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok", blob[-2000:])
            self.assertEqual(status["errors"], [], blob[-2000:])
            text = (ops / "eval" / "catalog-queue" / "needs-mark.tsv").read_text(encoding="utf-8")
            self.assertIn("aa-gpu\thard-stop\tHS-gpu-unapproved: ", text)
            self.assertFalse((wt / "eval" / "catalog-queue" / "needs-mark.tsv").exists())
            self.assertFalse((wt / "tmp" / "ops").exists())
            self.assertIn("ops would commit eval/catalog-queue/needs-mark.tsv", blob)
            self.assertNotIn("needs-mark", subprocess.run(
                ["git", "status", "--porcelain", "-uall"], cwd=wt, capture_output=True, text=True,
            ).stdout)

    def test_daily_cap_writes_quota_stop_and_launches_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            state = td / "state"
            state.mkdir()
            day = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y%m%d")
            (state / f"started-{day}").write_text("20\n", encoding="utf-8")
            proc, state, _wt, log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "quota")
            self.assertEqual(status["launched"], [])
            self.assertEqual(status["slots"], 0)
            self.assertTrue((state / "QUOTA_STOP.auto").is_file())
            self.assertFalse(log.exists())

    def test_running_cap_counts_integrate2_pids(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            integrate2 = td / "integrate2"
            integrate2.mkdir()
            procs = []
            try:
                for name in ("p-one", "p-two", "p-three", "p-four"):
                    proc = subprocess.Popen(["sleep", "60"])
                    procs.append(proc)
                    (integrate2 / f"{name}.pid").write_text(f"{proc.pid} {_start_time(proc.pid)}\n", encoding="utf-8")
                    (integrate2 / f"{name}.dispatched").write_text("lane\n", encoding="utf-8")
                tick, state, _wt, log = run_tick(td, clone)
            finally:
                for proc in procs:
                    proc.kill()
                    proc.wait()
            self.assertEqual(tick.returncode, 0, (tick.stdout + tick.stderr)[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok")
            self.assertEqual(status["launched"], [])
            self.assertEqual(status["slots"], 0)
            self.assertEqual(len(status["running"]), 4)
            self.assertTrue(all(row["source"] == "integrate2" for row in status["running"]))
            self.assertFalse(log.exists())

    def test_running_cap_ignores_a_reused_or_unrelated_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            integrate2 = td / "integrate2"
            integrate2.mkdir()
            procs = []
            try:
                for name, mode in (("p-stale", "stale"), ("p-bare", "bare"), ("p-real", "real")):
                    proc = subprocess.Popen(["sleep", "60"])
                    procs.append(proc)
                    if mode == "stale":
                        text = f"{proc.pid} {int(_start_time(proc.pid)) + 1}\n"
                    elif mode == "bare":
                        text = f"{proc.pid} lane\n"
                    else:
                        text = f"{proc.pid} {_start_time(proc.pid)}\n"
                    (integrate2 / f"{name}.pid").write_text(text, encoding="utf-8")
                    (integrate2 / f"{name}.dispatched").write_text("lane\n", encoding="utf-8")
                tick, state, _wt, _log = run_tick(td, clone)
            finally:
                for proc in procs:
                    proc.kill()
                    proc.wait()
            self.assertEqual(tick.returncode, 0, (tick.stdout + tick.stderr)[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual([row["slug"] for row in status["running"]], ["p-real"])
            self.assertEqual(status["slots"], 3)

    def test_systemd_failure_launches_nothing_further(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "aa-first": card("aa-first"),
                "zz-second": card("zz-second"),
            })
            proc, state, _wt, log = run_tick(td, clone, code=1)
            self.assertNotEqual(proc.returncode, 0, proc.stdout[-1500:] + proc.stderr[-1500:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "error")
            self.assertTrue(status["errors"])
            self.assertTrue((state / "eval" / "aa-first.dispatched").is_file())
            self.assertFalse((state / "eval" / "zz-second.dispatched").exists())
            self.assertEqual(log.read_text(encoding="utf-8").count("--unit="), 1)

    def test_refused_is_unique_and_a_raised_slug_is_apply_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            passing = {
                "metric": "probe_score",
                "threshold": 1,
                "value_gate": "pass",
                "modularity_gate": "pass",
                "proposed_stage": "I2",
            }
            clone = build_repo(td, {
                "aa-both": card("aa-both"),
                "aa-dup": card("aa-dup", risk_class="live-money"),
            })
            both = clone / "eval" / "evals" / "aa-both" / "VERDICT.json"
            both.parent.mkdir(parents=True, exist_ok=True)
            both.write_text(json.dumps(passing, indent=2) + "\n", encoding="utf-8")
            dup_dir = clone / "eval" / "integrate" / "aa-dup"
            dup_dir.mkdir(parents=True)
            (dup_dir / "receipt.json").write_text("{}\n", encoding="utf-8")
            (dup_dir / "VERDICT.json").write_text(
                json.dumps(passing, indent=2) + "\n",
                encoding="utf-8",
            )
            git(clone, "add", ".")
            git(clone, "commit", "-m", "verdicts")
            git(clone, "push", "origin", "main")
            state = td / "state"
            (state / "eval").mkdir(parents=True)
            (state / "eval" / "LANDED_aa-both").write_text("landed\n", encoding="utf-8")
            (td / "integrate").mkdir()
            (td / "integrate2").mkdir()
            (td / "integrate" / "LANDED_aa-dup").write_text("landed\n", encoding="utf-8")
            (td / "integrate2" / "LANDED_aa-dup").write_text("landed\n", encoding="utf-8")
            proc, state, _wt, _log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["refused"], ["aa-dup"])
            self.assertNotIn("aa-both", status["refused"])
            self.assertEqual(status["apply_refused"], ["aa-dup", "aa-both"])
            self.assertIn("aa-both", status["auto_raised"])
            self.assertNotIn("aa-dup", status["auto_raised"])

    def test_integrate2_dispatched_skips_eval_slug(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            (td / "integrate2").mkdir()
            (td / "integrate2" / "zz-open.dispatched").write_text("pid 1\n", encoding="utf-8")
            proc, state, _wt, log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertNotIn("zz-open", status["launched"])
            self.assertIn("zz-open", status["skipped_taken"])
            text = log.read_text(encoding="utf-8") if log.exists() else ""
            self.assertNotIn("dolios-lane-eval-zz-open", text)

    def test_stale_watchlist_queues_one_recheck_per_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            wl_path = clone / "data" / "supersede-watchlist.json"
            doc = json.loads(wl_path.read_text(encoding="utf-8"))
            for proj in doc["projects"]:
                proj["last_checked"] = "2020-01-01"
            wl_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
            git(clone, "add", "data/supersede-watchlist.json")
            git(clone, "commit", "-m", "stale watchlist")
            git(clone, "push", "origin", "main")
            proc, state, _wt, log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok", (proc.stdout + proc.stderr)[-2000:])
            self.assertTrue(status["supersede_stale"])
            self.assertEqual(status["launched"][0], "supersede-recheck")
            self.assertIn("zz-open", status["launched"])
            text = log.read_text(encoding="utf-8")
            self.assertEqual(text.count("supersede_recheck_lane.sh"), 1)
            log.write_text("", encoding="utf-8")
            again, state2, _wt2, log2 = run_tick(td, clone)
            self.assertEqual(again.returncode, 0, (again.stdout + again.stderr)[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status2["launched"], [])
            self.assertNotIn("supersede_recheck_lane.sh", log2.read_text(encoding="utf-8") if log2.exists() else "")

    def test_fresh_watchlist_fixture_reports_no_stale_on_the_real_clock(self):
        """Fail: build_repo keeps the real last_checked, those dates pass
        recheck_days, and supersede_check reports stale entries that take a
        launch slot. Recover: the seed stamps last_checked to today, the real
        checker (no --today) reports stale=0, and the project records stay."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            real = json.loads((ROOT / "data" / "supersede-watchlist.json").read_text(encoding="utf-8"))
            fixture = json.loads((clone / "data" / "supersede-watchlist.json").read_text(encoding="utf-8"))
            self.assertEqual(
                [proj["name"] for proj in fixture["projects"]],
                [proj["name"] for proj in real["projects"]],
            )
            self.assertEqual(
                {key: value for key, value in fixture.items() if key != "projects"},
                {key: value for key, value in real.items() if key != "projects"},
            )
            self.assertEqual(
                [{key: value for key, value in proj.items() if key != "last_checked"} for proj in fixture["projects"]],
                [{key: value for key, value in proj.items() if key != "last_checked"} for proj in real["projects"]],
            )
            today = date.today().isoformat()
            self.assertTrue(fixture["projects"])
            for proj in fixture["projects"]:
                self.assertEqual(proj["last_checked"], today)
            proc = subprocess.run(
                ["python3", "scripts/supersede_check.py"],
                cwd=clone,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertRegex(proc.stdout, r"(?m)^projects=\d+ candidates=\d+ stale=0$")
            self.assertFalse(any(line.startswith("stale:") for line in proc.stdout.splitlines()))

    def test_tick_triages_i0_offline_safe_and_a_down_model_does_not_fail(self):
        """Fail: the tick calls Ollama, triages after the queue, or a broken
        local model aborts the tick. Recover: DOLIOS_CATFIT_MOCK writes fit files
        before the queue (a confident skip drops the slug) and a refused
        Ollama logs one line and still exits 0."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            cards = {
                "aa-keep": card("aa-keep"),
                "bb-drop": card("bb-drop"),
                "cc-stay": card("cc-stay", integration_stage="I1", tier_ceiling="I2"),
                "zz-mark": card("zz-mark"),
            }
            clone = build_repo(td, cards)
            gate_dir = clone / "data" / "decision-gates"
            gate_dir.mkdir(parents=True)
            shutil.copy(
                ROOT / "data" / "decision-gates" / "catalog-fit.v0.json",
                gate_dir / "catalog-fit.v0.json",
            )
            git(clone, "add", "data/decision-gates/catalog-fit.v0.json")
            git(clone, "commit", "-m", "gate")
            git(clone, "push", "origin", "main")
            mock = td / "mock.json"
            mock.write_text(json.dumps({
                "aa-keep": {
                    "slug": "aa-keep",
                    "fit": True,
                    "overlap_with": None,
                    "verdict": "fit",
                    "reason": "loop mock",
                    "confidence": 1,
                },
                "bb-drop": {
                    "slug": "bb-drop",
                    "fit": False,
                    "overlap_with": None,
                    "verdict": "skip_install",
                    "reason": "loop mock",
                    "confidence": 1,
                },
            }), encoding="utf-8")
            safe = {
                "DOLIOS_CATFIT_MOCK": str(mock),
                "DOLIOS_CATFIT_HOST": "http://127.0.0.1:9",
                "DOLIOS_CATFIT_TIMEOUT": "1",
            }
            proc, state, wt, _log = run_tick(td, clone, extra=safe)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok", blob[-2000:])
            self.assertNotIn("catalog-fit: zz-mark", proc.stderr)
            self.assertNotIn("catalog-fit: cc-stay", proc.stderr)
            self.assertNotIn("catalog-fit: fallback", proc.stderr)
            kept = json.loads((wt / "eval" / "catalog-fit" / "aa-keep.json").read_text(encoding="utf-8"))
            dropped = json.loads((wt / "eval" / "catalog-fit" / "bb-drop.json").read_text(encoding="utf-8"))
            self.assertEqual(kept["verdict"], "fit")
            self.assertEqual(kept["model"], "qwen3.6:35b")
            self.assertNotIn("fallback_from", kept)
            self.assertEqual(dropped["verdict"], "skip_install")
            self.assertEqual(dropped["exit"], 0)
            self.assertFalse((wt / "eval" / "catalog-fit" / "cc-stay.json").exists())
            self.assertFalse((wt / "eval" / "catalog-fit" / "zz-mark.json").exists())
            queue = (wt / "eval" / "catalog-queue" / "queue.tsv").read_text(encoding="utf-8")
            self.assertIn("aa-keep", queue)
            # catalog-fit is advisory: bb-drop stays queued, behind the fit card.
            self.assertIn("bb-drop", queue)
            queued = [line.split("\t")[1] for line in queue.splitlines()[1:]]
            self.assertLess(queued.index("aa-keep"), queued.index("bb-drop"))
            self.assertIn("bb-drop", status["launched"])
            self.assertLess(status["launched"].index("aa-keep"), status["launched"].index("bb-drop"))

            down = {
                "DOLIOS_CATFIT_HOST": "http://127.0.0.1:9",
                "DOLIOS_CATFIT_TIMEOUT": "1",
            }
            again, state2, wt2, _log2 = run_tick(td, clone, extra=down)
            blob2 = again.stdout + "\n" + again.stderr
            self.assertEqual(again.returncode, 0, blob2[-4000:])
            status2 = json.loads((state2 / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status2["status"], "ok", blob2[-2000:])
            self.assertIn("ollama unreachable", again.stderr)
            self.assertIn("catalog-fit: aa-keep:", again.stderr)
            fit_dir = wt2 / "eval" / "catalog-fit"
            written = list(fit_dir.glob("*.json")) if fit_dir.is_dir() else []
            self.assertEqual(written, [])

    def test_launch_passes_cloud_max_usd_when_set(self):
        """A covering cap in the tick env must reach systemd-run lanes."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            proc, state, _wt, log = run_tick(
                td, clone, extra={"DOLIOS_CLOUD_MAX_USD": "0.01"},
            )
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok", blob[-2000:])
            self.assertIn("zz-open", status["launched"])
            text = log.read_text(encoding="utf-8")
            self.assertIn("--setenv=DOLIOS_CLOUD_MAX_USD=0.01", text)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            proc, _state, _wt, log = run_tick(
                td, clone, extra={"DOLIOS_CLOUD_MAX_USD": ""},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertNotIn("DOLIOS_CLOUD_MAX_USD", log.read_text(encoding="utf-8"))


    def test_launch_from_home_uses_worktree_working_directory(self):
        """A tick started with cwd=$HOME must still systemd-run lanes in $WT.

        Failure: dolios-catalog-loop.service uses WorkingDirectory=%h, systemd-run
        inherits that, and quarantine_clone refuses the default root under
        $HOME/.cache. Recovery: every systemd-run lane start passes
        --working-directory=$WT.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            fake_home = td / "home"
            fake_home.mkdir()
            clone = build_repo(td, {"zz-open": card("zz-open")})
            state = td / "state"
            wt = td / "wt"
            for name in ("integrate", "integrate2", "evq"):
                (td / name).mkdir()
            state.mkdir()
            log = td / "systemd.log"
            stub = td / "bin" / "systemd-run"
            write_stub(stub, log, 0)
            env = os.environ.copy()
            env["DOLIOS_SYSTEMCTL"] = cold_systemctl(td)
            env.update({
                "HOME": str(fake_home),
                "DOLIOS_LOOP_STATE": str(state),
                "DOLIOS_LOOP_REPO": str(clone),
                "DOLIOS_LOOP_WT": str(wt),
                "DOLIOS_LOOP_NO_PUSH": "1",
                "DOLIOS_SYSTEMD_RUN": str(stub),
                "DOLIOS_INTEGRATE_ROOT": str(td / "integrate"),
                "DOLIOS_INTEGRATE2_ROOT": str(td / "integrate2"),
                "DOLIOS_EVQ_ROOT": str(td / "evq"),
                "DOLIOS_GROK_BIN": str(td / "bin" / "grok"),
                "DOLIOS_DCG_DISABLE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "DOLIOS_MODEL_NO_PAID": "1",
                "DOLIOS_MODEL_CHOICE_PATH": str(td / "model-choice.json"),
                "DOLIOS_COMPARE_STATE_PATH": str(td / "model-compare.json"),
                "XDG_CONFIG_HOME": str(td / "xdg-config"),
                "XDG_STATE_HOME": str(td / "xdg-state"),
            })
            env.pop("DOLIOS_OPS_ROOT", None)
            env.pop("DOLIOS_CLOUD_MAX_USD", None)
            for key in (
                "DOLIOS_MODEL_CATALOG_FIT", "DOLIOS_MODEL_EVAL_SUITE", "DOLIOS_MODEL_MATRIX",
                "DOLIOS_MODEL_DECISION_ROUTE", "DOLIOS_MODEL_BUILD_LANE", "DOLIOS_CATFIT_MODEL",
                "DOLIOS_JEV_MODEL", "DOLIOS_CATFIT_MOCK", "DOLIOS_CATFIT_FALLBACK_MODEL",
                "DOLIOS_CATFIT_HOST", "DOLIOS_CATFIT_TIMEOUT", "DOLIOS_CATFIT_PER_TICK",
            ):
                env.pop(key, None)
            proc = subprocess.run(
                ["bash", str(LOOP)],
                cwd=str(fake_home),
                env=env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "ok", blob[-2000:])
            self.assertIn("zz-open", status["launched"])
            text = log.read_text(encoding="utf-8")
            self.assertIn("--working-directory=%s" % wt, text)
            self.assertNotIn("--working-directory=%s" % fake_home, text)

    def test_launch_passes_ops_root_when_set(self):
        """The parent has DOLIOS_OPS_ROOT; child units only get explicit --setenv."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            ops = td / "ops"
            ops.mkdir()
            clone = build_repo(td, {"zz-open": card("zz-open")})
            proc, state, _wt, log = run_tick(td, clone, ops=ops)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            self.assertIn("zz-open", json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))["launched"])
            self.assertIn("--setenv=DOLIOS_OPS_ROOT=%s" % ops, log.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"zz-open": card("zz-open")})
            proc, _state, _wt, log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertNotIn("DOLIOS_OPS_ROOT", log.read_text(encoding="utf-8"))

    def test_live_eval_pid_skips_integrate_and_a_dead_pid_launches(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"aa-iopen": open_integrate("aa-iopen")})
            eval_dir = td / "state" / "eval"
            eval_dir.mkdir(parents=True)
            sleeper = subprocess.Popen(["sleep", "60"])
            try:
                raw = Path(f"/proc/{sleeper.pid}/stat").read_text(encoding="utf-8")
                start = raw[raw.rfind(")") + 1:].split()[19]
                (eval_dir / "aa-iopen.pid").write_text(
                    f"{sleeper.pid} {start}\n", encoding="utf-8",
                )
                proc, state, _wt, log = run_tick(td, clone)
                blob = proc.stdout + "\n" + proc.stderr
                self.assertEqual(proc.returncode, 0, blob[-4000:])
                status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
                self.assertNotIn("aa-iopen", status.get("launched") or [])
                reasons = status.get("skip_reasons") or []
                self.assertTrue(
                    any(row.get("slug") == "aa-iopen" and row.get("reason") == "dispatched" for row in reasons),
                    reasons,
                )
                text = log.read_text(encoding="utf-8") if log.is_file() else ""
                self.assertNotIn("dolios-lane-integrate-aa-iopen", text)
            finally:
                sleeper.kill()
                sleeper.wait()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"aa-iopen": open_integrate("aa-iopen")})
            eval_dir = td / "state" / "eval"
            eval_dir.mkdir(parents=True)
            dead = 1 << 22
            while Path(f"/proc/{dead}").exists():
                dead += 1
            (eval_dir / "aa-iopen.pid").write_text(f"{dead}\n", encoding="utf-8")
            proc, state, _wt, log = run_tick(td, clone)
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertIn("aa-iopen", status.get("launched") or [], blob[-2000:])
            text = log.read_text(encoding="utf-8") if log.is_file() else ""
            self.assertIn("dolios-lane-integrate-aa-iopen", text)

    def test_legacy_timer_active_holds_and_launches_nothing(self) -> None:
        """Fail: catalog-loop.timer is still active, and the tick launches a lane.
        Recovery: exit 0 with status=hold-legacy-timer and write no lane.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            log = td / "systemctl.log"
            launch = td / "systemd.log"
            stub = td / "bin" / "systemctl"
            write_stub(td / "bin" / "systemd-run", launch, 0)
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_text(
                """#!/bin/sh
printf '%%s\\n' "$*" >> '%s'
cmd=$2
unit=$3
case "$cmd" in
  list-unit-files)
    printf '%%s\\n' 'catalog-loop.timer disabled disabled'
    exit 0
    ;;
  is-enabled)
    printf '%%s\\n' disabled
    exit 1
    ;;
  is-active)
    if [ "$unit" = "catalog-loop.timer" ]; then
      printf '%%s\\n' active
      exit 0
    fi
    printf '%%s\\n' inactive
    exit 3
    ;;
  *)
    exit 0
    ;;
esac
"""
                % log,
                encoding="utf-8",
            )
            stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
            repo = td / "repo"
            repo.mkdir()
            env = os.environ.copy()
            env.update({
                "DOLIOS_SYSTEMCTL": str(stub),
                "DOLIOS_SYSTEMD_RUN": str(td / "bin" / "systemd-run"),
                "DOLIOS_LOOP_REPO": str(repo),
                "DOLIOS_LOOP_WT": str(td / "wt"),
                "DOLIOS_LOOP_STATE": str(td / "state"),
                "DOLIOS_LOOP_NO_PUSH": "1",
                "DOLIOS_DCG_DISABLE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            })
            proc = subprocess.run(
                ["bash", str(LOOP)],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
                timeout=25,
                check=False,
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            self.assertIn("status=hold-legacy-timer", proc.stdout.splitlines())
            self.assertFalse(launch.exists() and launch.read_text(encoding="utf-8").strip(), blob[-2000:])
            self.assertFalse(any(td.rglob("*.dispatched")))

    def test_no_legacy_units_still_launches(self) -> None:
        """Fail: a host with no legacy timer holds the tick and launches nothing.
        Recovery: the tick launches the lane.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {"aa-first": card("aa-first")})
            log = td / "systemctl.log"
            stub = td / "bin" / "systemctl-clean"
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_text(
                """#!/bin/sh
printf '%%s\\n' "$*" >> '%s'
cmd=$2
case "$cmd" in
  is-enabled)
    printf '%%s\\n' not-found
    exit 1
    ;;
  is-active)
    printf '%%s\\n' inactive
    exit 3
    ;;
  *)
    exit 0
    ;;
esac
"""
                % log,
                encoding="utf-8",
            )
            stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
            proc, state, _wt, launch = run_tick(
                td, clone, extra={"DOLIOS_SYSTEMCTL": str(stub)}
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            self.assertNotIn("status=hold-legacy-timer", blob)
            self.assertIn("--unit=", launch.read_text(encoding="utf-8"))
            status = json.loads((state / "loop.latest.json").read_text(encoding="utf-8"))
            self.assertNotEqual(status.get("launched"), [])


class PidAliveTest(unittest.TestCase):
    """pid_alive in catalog_loop.sh: start time must match; a bare pid must be a lane."""

    def _alive(self, content: str) -> bool:
        text = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
        start = text.index("# pid_alive-begin")
        end = text.index("# pid_alive-end")
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = Path(tmp) / "slug.pid"
            pidfile.write_text(content, encoding="utf-8")
            proc = subprocess.run(
                ["bash", "-c", text[start:end] + f'\npid_alive "{pidfile}"'],
                capture_output=True, text=True, timeout=20,
            )
        return proc.returncode == 0

    @staticmethod
    def _start(pid: int) -> str:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return raw[raw.rfind(")") + 1:].split()[19]

    def test_matching_start_time_is_alive_and_a_mismatch_is_not(self):
        sleeper = subprocess.Popen(["sleep", "60"])
        try:
            start = self._start(sleeper.pid)
            self.assertTrue(self._alive(f"{sleeper.pid} {start}\n"))
            self.assertFalse(self._alive(f"{sleeper.pid} {int(start) + 1}\n"))
            self.assertFalse(self._alive(f"{sleeper.pid} 1\n"))
        finally:
            sleeper.kill()
            sleeper.wait()

    def test_bare_pid_counts_only_when_the_cmdline_is_a_lane(self):
        plain = subprocess.Popen(["sleep", "60"])
        lane = subprocess.Popen(
            ["bash", "-c", "sleep 60; sleep 1", "eval_lane_fixture"], start_new_session=True,
        )
        try:
            self.assertFalse(self._alive(f"{plain.pid}\n"), "a bare pid matched an unrelated process")
            self.assertTrue(self._alive(f"{lane.pid}\n"))
        finally:
            plain.kill()
            plain.wait()
            os.killpg(lane.pid, 9)
            lane.wait()

    def test_dead_or_garbage_pid_is_not_alive(self):
        done = subprocess.Popen(["true"])
        done.wait()
        self.assertFalse(self._alive(f"{done.pid} 1\n"))
        self.assertFalse(self._alive("notapid\n"))
        self.assertFalse(self._alive(""))


class TickLegacyServiceTests(unittest.TestCase):
    """Tester follow-up 3: the tick must hold when a legacy catalog-loop.service,
    catalog-counts.service, catalog-counts.timer or old-prefixed *.service is
    active, not only when a legacy timer is. Fail: the tick launches lanes beside
    the old service. Recovery: status=hold-legacy-timer and no launch."""

    def _tick(self, active_unit: str | None, probe_error: bool = False) -> tuple[subprocess.CompletedProcess[str], Path]:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        td = Path(work.name)
        launch = td / "systemd.log"
        write_stub(td / "bin" / "systemd-run", launch, 0)
        stub = td / "bin" / "systemctl"
        active = active_unit or ""
        listed = active_unit if (active_unit and not active_unit.startswith("catalog-")) else ""
        stub.write_text(
            """#!/bin/sh
cmd=$2
unit=$3
if [ "%s" = "1" ] && [ "$cmd" = "list-unit-files" ]; then echo "Failed to connect to bus" >&2; exit 1; fi
case "$cmd" in
  list-unit-files)
    [ -n "%s" ] && printf '%%s\\n' "%s enabled enabled"
    exit 0 ;;
  is-enabled)
    printf '%%s\\n' disabled; exit 1 ;;
  is-active)
    if [ -n "%s" ] && [ "$unit" = "%s" ]; then printf '%%s\\n' active; exit 0; fi
    printf '%%s\\n' inactive; exit 3 ;;
esac
exit 0
"""
            % ("1" if probe_error else "0", listed, listed, active, active),
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        repo = td / "repo"
        repo.mkdir()
        env = os.environ.copy()
        env.update({
            "DOLIOS_SYSTEMCTL": str(stub),
            "DOLIOS_SYSTEMD_RUN": str(td / "bin" / "systemd-run"),
            "DOLIOS_LOOP_REPO": str(repo),
            "DOLIOS_LOOP_WT": str(td / "wt"),
            "DOLIOS_LOOP_STATE": str(td / "state"),
            "DOLIOS_LOOP_NO_PUSH": "1",
            "DOLIOS_DCG_DISABLE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        proc = subprocess.run(
            ["bash", str(LOOP)], cwd=td, env=env, capture_output=True, text=True, timeout=60, check=False,
        )
        return proc, launch

    def _assert_holds(self, unit: str | None, probe_error: bool = False) -> None:
        proc, launch = self._tick(unit, probe_error)
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob[-2000:])
        self.assertIn("status=hold-legacy-timer", proc.stdout.splitlines(), blob[-2000:])
        self.assertFalse(launch.exists() and launch.read_text(encoding="utf-8").strip(), blob[-2000:])

    def test_active_legacy_loop_service_holds(self) -> None:
        self._assert_holds("catalog-loop.service")

    def test_active_legacy_counts_service_holds(self) -> None:
        self._assert_holds("catalog-counts.service")

    def test_enabled_legacy_counts_timer_holds(self) -> None:
        self._assert_holds("catalog-counts.timer")

    def test_active_old_prefixed_service_holds(self) -> None:
        self._assert_holds(("p" + "fy") + "-loop.service")

    def test_probe_error_holds(self) -> None:
        self._assert_holds(None, probe_error=True)
