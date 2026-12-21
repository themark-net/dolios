import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "loop_worktree.sh"
REAL_GIT = shutil.which("git")


def git(cwd, *args):
    r = subprocess.run([REAL_GIT, *args], cwd=cwd, text=True, capture_output=True)
    if r.returncode != 0:
        raise AssertionError(f"git {args} failed: {r.stderr}")
    return r


def make_repo(td: Path) -> Path:
    origin = td / "origin.git"
    repo = td / "repo"
    subprocess.check_call([REAL_GIT, "init", "--bare", "-b", "main", str(origin)])
    subprocess.check_call([REAL_GIT, "init", "-b", "main", str(repo)])
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / "README").write_text("x\n")
    git(repo, "add", "README")
    git(repo, "commit", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-u", "origin", "main")
    return repo


class LoopWorktreeBehaviorTest(unittest.TestCase):
    def test_second_run_resets_edits_and_keeps_tmp(self):
        self.assertTrue(SCRIPT.is_file(), "loop_worktree.sh missing")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            (repo / "README").write_text("repo-dirty\n")
            (repo / "repo-stray").write_text("stay\n")
            wt = td / "wt"
            env = os.environ.copy()
            env["DOLIOS_LOOP_REPO"] = str(repo)
            first = subprocess.run(
                ["bash", str(SCRIPT), "--wt", str(wt), "--", "true"],
                env=env,
                text=True,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            (wt / "README").write_text("dirty\n")
            (wt / "stray.txt").write_text("gone\n")
            (wt / "tmp").mkdir()
            (wt / "tmp" / "keep").write_text("hold\n")
            second = subprocess.run(
                [
                    "bash",
                    str(SCRIPT),
                    "--wt",
                    str(wt),
                    "--",
                    "bash",
                    "-c",
                    "test ! -e stray.txt && test -f tmp/keep && grep -qx x README",
                ],
                env=env,
                text=True,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual((wt / "tmp" / "keep").read_text(), "hold\n")
            self.assertEqual((repo / "README").read_text(), "repo-dirty\n")
            self.assertEqual((repo / "repo-stray").read_text(), "stay\n")

    def test_refuses_when_dir_is_repo(self):
        self.assertTrue(SCRIPT.is_file(), "loop_worktree.sh missing")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            (repo / "README").write_text("repo-dirty\n")
            marker = td / "ran"
            env = os.environ.copy()
            env["DOLIOS_LOOP_REPO"] = str(repo)
            r = subprocess.run(
                ["bash", str(SCRIPT), "--wt", str(repo), "--", "touch", str(marker)],
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("refusing", (r.stdout + r.stderr).lower())
            self.assertFalse(marker.exists())
            self.assertEqual((repo / "README").read_text(), "repo-dirty\n")

    def test_refuses_dir_that_is_not_our_worktree(self):
        self.assertTrue(SCRIPT.is_file(), "loop_worktree.sh missing")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            other = td / "other"
            subprocess.check_call([REAL_GIT, "init", "-b", "main", str(other)])
            git(other, "config", "user.email", "t@example.com")
            git(other, "config", "user.name", "t")
            (other / "README").write_text("keep\n")
            git(other, "add", "README")
            git(other, "commit", "-m", "other")
            (other / "README").write_text("dirty-other\n")
            marker = td / "ran"
            env = os.environ.copy()
            env["DOLIOS_LOOP_REPO"] = str(repo)
            r = subprocess.run(
                ["bash", str(SCRIPT), "--wt", str(other), "--", "touch", str(marker)],
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("not a worktree", (r.stdout + r.stderr).lower())
            self.assertFalse(marker.exists())
            self.assertEqual((other / "README").read_text(), "dirty-other\n")

    def test_lock_is_held_while_the_command_runs(self):
        self.assertTrue(SCRIPT.is_file(), "loop_worktree.sh missing")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            env = os.environ.copy()
            env["DOLIOS_LOOP_REPO"] = str(repo)
            r = subprocess.run(
                [
                    "bash",
                    str(SCRIPT),
                    "--wt",
                    str(td / "wt"),
                    "--",
                    "flock",
                    "-n",
                    "../loop-worktree.lock",
                    "true",
                ],
                env=env,
                text=True,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


def _fake_systemctl(td: Path, wt: Path, active: bool, monotonic=None) -> Path:
    sc = td / "systemctl"
    unit = "dolios-lane-integrate-demo.service" if active else ""
    # monotonic=None keeps the legacy behaviour: every "show" returns the
    # worktree path, so the age is unknown (non-numeric) and no ALERT fires.
    # When set, "show -p ActiveEnterTimestampMonotonic" returns it while
    # "show -p WorkingDirectory" still returns the path.
    mono = "" if monotonic is None else str(monotonic)
    sc.write_text(
        "#!/bin/sh\n"
        "is_show=0; is_mono=0\n"
        "for a in \"$@\"; do case \"$a\" in list-units) "
        f"[ -n '{unit}' ] && echo '{unit} loaded active running demo'; exit 0;; "
        "show) is_show=1;; "
        "ActiveEnterTimestampMonotonic) is_mono=1;; esac; done\n"
        "if [ \"$is_show\" -eq 1 ]; then "
        f"if [ \"$is_mono\" -eq 1 ]; then echo '{mono}'; else echo '{wt}'; fi; exit 0; fi\n"
        "exit 1\n"
    )
    sc.chmod(0o755)
    return sc


class LaneUnitResetHoldTest(unittest.TestCase):
    """FU4/T7 stopgap: no reset under an active integrate lane on this wt."""

    def _run(self, td, repo, wt, sc, extra_env=None):
        env = dict(os.environ, DOLIOS_LOOP_REPO=str(repo), DOLIOS_SYSTEMCTL=str(sc))
        if extra_env:
            env.update(extra_env)
        return subprocess.run(["bash", str(SCRIPT), "--wt", str(wt), "--", "true"],
                              env=env, text=True, capture_output=True, timeout=60)

    def _setup_held(self, td, repo, wt):
        first = self._run(td, repo, wt, _fake_systemctl(td, wt, active=False))
        self.assertEqual(first.returncode, 0, first.stderr)
        old = git(wt, "rev-parse", "HEAD").stdout.strip()
        (repo / "README").write_text("y\n")
        git(repo, "commit", "-qam", "next")
        git(repo, "push", "-q", "origin", "main")
        (wt / "scripts-helper.txt").write_text("lane in flight\n")
        return old

    def test_an_active_lane_on_the_wt_holds_the_reset_and_a_gone_one_releases_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            wt = td / "wt"
            old = self._setup_held(td, repo, wt)
            held = self._run(td, repo, wt, _fake_systemctl(td, wt, active=True))
            self.assertEqual(held.returncode, 0, held.stderr)
            self.assertIn("reset held: dolios-lane-integrate-demo.service", held.stderr)
            self.assertNotIn("ALERT", held.stderr)
            self.assertEqual(git(wt, "rev-parse", "HEAD").stdout.strip(), old)
            self.assertTrue((wt / "scripts-helper.txt").exists(), "the clean ran under the lane")
            other = self._run(td, repo, wt, _fake_systemctl(td, td / "elsewhere", active=True))
            self.assertNotIn("reset held", other.stderr, "a lane on another worktree held this one")
            self.assertNotEqual(git(wt, "rev-parse", "HEAD").stdout.strip(), old)
            self.assertFalse((wt / "scripts-helper.txt").exists())

    def test_hold_longer_than_limit_still_holds_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            wt = td / "wt"
            old = self._setup_held(td, repo, wt)
            held = self._run(td, repo, wt, _fake_systemctl(td, wt, active=True, monotonic=1),
                             extra_env={"DOLIOS_LOOP_HOLD_MAX_SEC": "0"})
            self.assertEqual(held.returncode, 0, held.stderr)
            self.assertIn("reset held: dolios-lane-integrate-demo.service", held.stderr)
            self.assertIn("ALERT loop worktree reset held too long: "
                          "dolios-lane-integrate-demo.service active ", held.stderr)
            self.assertIn(" limit 0s", held.stderr)
            self.assertEqual(git(wt, "rev-parse", "HEAD").stdout.strip(), old)
            self.assertTrue((wt / "scripts-helper.txt").exists(), "the clean ran under the lane")

    def test_recent_hold_with_default_limit_does_not_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            wt = td / "wt"
            old = self._setup_held(td, repo, wt)
            uptime = float(Path("/proc/uptime").read_text().split()[0])
            monotonic = int((uptime - 10) * 1_000_000)
            held = self._run(td, repo, wt, _fake_systemctl(td, wt, active=True, monotonic=monotonic))
            self.assertEqual(held.returncode, 0, held.stderr)
            self.assertIn("reset held: dolios-lane-integrate-demo.service", held.stderr)
            self.assertNotIn("ALERT", held.stderr)
            self.assertEqual(git(wt, "rev-parse", "HEAD").stdout.strip(), old)
            self.assertTrue((wt / "scripts-helper.txt").exists())

    def test_invalid_hold_max_sec_falls_back_to_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            wt = td / "wt"
            old = self._setup_held(td, repo, wt)
            uptime = float(Path("/proc/uptime").read_text().split()[0])
            monotonic = int((uptime - 10) * 1_000_000)
            for bad in ("bogus", "-1", "1.5", ""):
                held = self._run(td, repo, wt,
                                 _fake_systemctl(td, wt, active=True, monotonic=monotonic),
                                 extra_env={"DOLIOS_LOOP_HOLD_MAX_SEC": bad})
                self.assertEqual(held.returncode, 0, held.stderr)
                self.assertIn("reset held: dolios-lane-integrate-demo.service", held.stderr)
                self.assertNotIn("ALERT", held.stderr)
                self.assertEqual(git(wt, "rev-parse", "HEAD").stdout.strip(), old)
                self.assertTrue((wt / "scripts-helper.txt").exists())
