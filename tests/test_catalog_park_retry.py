"""catalog_park_retry.py: re-open fixable parks once main is green, capped and backed off."""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_park_retry.py"
HOUR = 3600.0


def git(cwd, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True, env=env, timeout=60)


def make_repo(td: Path) -> Path:
    repo = td / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", "base")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def park(state: Path, slug: str, reason: str, age_h: float, now: float) -> Path:
    state.mkdir(parents=True, exist_ok=True)
    marker = state / f"{slug}.parked"
    marker.write_text(reason + "\n", encoding="utf-8")
    (state / f"{slug}.dispatched").write_text("pid 1\n", encoding="utf-8")
    t = now - age_h * HOUR
    os.utime(marker, (t, t))
    return marker


def run(repo: Path, state: Path, now: float, green: str = "1", extra_env: dict | None = None) -> list[str]:
    env = dict(os.environ, DOLIOS_MAIN_GREEN=green)
    if extra_env:
        env.update(extra_env)
    out = subprocess.run(
        ["python3", str(SCRIPT), "--repo", str(repo), "--dir", f"eval={state}", "--now", str(now)],
        capture_output=True, text=True, env=env, timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.splitlines()


class ParkRetryTest(unittest.TestCase):
    def test_retry_cap_backoff_and_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            state = td / "loop" / "eval"
            now = time.time()
            park(state, "fixable", "run_tests failed", 3, now)
            park(state, "fresh", "run_tests failed", 1, now)
            park(state, "grok", "grok failed", 30, now)
            wt = state / "wt" / "fixable"
            git(repo, "worktree", "add", "-q", "-b", "bot/eval-fixable-0101", str(wt), "HEAD")
            lines = run(repo, state, now)
            self.assertEqual(lines, ["retry eval fixable 1", "hold eval fresh backoff", "hold eval grok not-retryable"])
            self.assertFalse((state / "fixable.parked").exists())
            self.assertTrue((state / "fixable.parked.1").is_file())
            self.assertFalse((state / "fixable.dispatched").exists())
            self.assertEqual((state / "fixable.retry-count").read_text(), "1\n")
            self.assertFalse(wt.exists())
            git(repo, "rev-parse", "--verify", "bot/eval-fixable-0101")  # branch and its commits stay
            self.assertTrue((state / "fresh.dispatched").exists())
            history = (td / "loop" / "park-history.tsv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(history[0].split("\t"), ["slug", "kind", "reason", "parked_at", "retries", "main_sha"])
            self.assertEqual(sorted(r.split("\t")[0] for r in history[1:]), ["fixable", "fresh", "grok"])
            self.assertIn("run_tests failed", history[2] + history[1])

            # Second park of the same lane: backoff doubles, then the cap holds.
            park(state, "fixable", "run_tests failed", 3.5, now)
            self.assertIn("hold eval fixable backoff", run(repo, state, now))
            park(state, "fixable", "run_tests failed", 5, now)
            self.assertIn("retry eval fixable 2", run(repo, state, now))
            park(state, "fixable", "run_tests failed", 100, now)
            self.assertIn("hold eval fixable cap", run(repo, state, now))
            rows = (td / "loop" / "park-history.tsv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len([r for r in rows if r.startswith("fixable\t")]), 4)
            again = run(repo, state, now)
            self.assertEqual((td / "loop" / "park-history.tsv").read_text(encoding="utf-8").splitlines(), rows)
            self.assertIn("hold eval fixable cap", again)

    def test_red_main_dirty_tree_and_todays_branch_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            state = td / "loop" / "eval"
            now = time.time()
            park(state, "red", "run_tests failed", 3, now)
            self.assertEqual(run(repo, state, now, green="0"), ["hold eval red main-not-green"])
            self.assertTrue((state / "red.parked").exists())
            today = time.strftime("%m%d", time.gmtime(now))
            prior = "0102" if today == "0101" else "0101"
            wt = state / "wt" / "red"
            git(repo, "worktree", "add", "-q", "-b", f"bot/eval-red-{prior}", str(wt), "HEAD")
            (wt / "junk").write_text("x", encoding="utf-8")
            self.assertEqual(run(repo, state, now), ["hold eval red dirty-worktree"])
            (wt / "junk").unlink()
            git(repo, "branch", f"bot/eval-red-{today}")
            self.assertEqual(run(repo, state, now), ["retry eval red 1"])
            self.assertFalse(wt.exists())
            git(repo, "rev-parse", "--verify", f"bot/eval-red-{today}")

    def _podman(self, path: Path) -> None:
        path.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = image ] && [ \"$2\" = exists ] && "
            "[ \"$3\" = localhost/dolios-test:3.12 ]; then\n"
            "  exit \"${DOLIOS_TEST_IMAGE_EXISTS:-1}\"\n"
            "fi\n"
            "exit 2\n",
            encoding="utf-8",
        )
        path.chmod(0o755)

    def _cage_env(self, podman: Path, image_exists: str) -> dict[str, str]:
        env = dict(os.environ, DOLIOS_MAIN_GREEN="1", DOLIOS_PODMAN=str(podman),
                   DOLIOS_TEST_IMAGE_EXISTS=image_exists)
        env.pop("DOLIOS_LANE_IMAGE", None)
        return env

    def test_cage_park_reopens_when_test_image_exists(self):
        """Fail: a lane parked because the test image was missing stays parked after the image is back.
        Recovery: reopen it (clear the park and the dispatch marker, keep a history row, bump the retry count,
        remove a clean worktree). The retry cap and backoff still apply once the image exists.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            state = td / "loop" / "eval"
            now = time.time()
            reason = "lane cage unavailable: image localhost/dolios-test:3.12 missing"
            park(state, "ready", reason, 3, now)
            wt = state / "wt" / "ready"
            git(repo, "worktree", "add", "-q", "-b", "bot/eval-ready-0101", str(wt), "HEAD")
            podman = td / "podman"
            self._podman(podman)
            lines = run(repo, state, now, extra_env=self._cage_env(podman, "0"))
            self.assertEqual(lines, ["retry eval ready 1"])
            self.assertFalse((state / "ready.parked").exists())
            self.assertTrue((state / "ready.parked.1").is_file())
            self.assertFalse((state / "ready.dispatched").exists())
            self.assertEqual((state / "ready.retry-count").read_text(encoding="utf-8"), "1\n")
            self.assertFalse(wt.exists())
            git(repo, "rev-parse", "--verify", "bot/eval-ready-0101")
            history = (td / "loop" / "park-history.tsv").read_text(encoding="utf-8")
            self.assertIn("ready\teval\t" + reason, history)
            park(state, "ready", reason, 1, now)
            self.assertIn("hold eval ready backoff", run(repo, state, now, extra_env=self._cage_env(podman, "0")))
            park(state, "ready", reason, 5, now)
            self.assertIn("retry eval ready 2", run(repo, state, now, extra_env=self._cage_env(podman, "0")))
            park(state, "ready", reason, 100, now)
            self.assertIn("hold eval ready cap", run(repo, state, now, extra_env=self._cage_env(podman, "0")))

    def test_cage_park_stays_held_when_test_image_is_absent(self):
        """Fail: the retry clears a cage park while `podman image exists` still fails.
        Recovery: hold cage-still-unavailable and leave the park, the dispatch marker, the count, and the worktree.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            state = td / "loop" / "eval"
            now = time.time()
            reason = "parked: lane cage unavailable (no unconfined fallback)"
            marker = park(state, "still", reason, 3, now)
            wt = state / "wt" / "still"
            git(repo, "worktree", "add", "-q", "-b", "bot/eval-still-0101", str(wt), "HEAD")
            podman = td / "podman"
            self._podman(podman)
            before = marker.read_text(encoding="utf-8")
            lines = run(repo, state, now, extra_env=self._cage_env(podman, "1"))
            self.assertEqual(lines, ["hold eval still cage-still-unavailable"])
            self.assertEqual(marker.read_text(encoding="utf-8"), before)
            self.assertTrue((state / "still.dispatched").is_file())
            self.assertFalse((state / "still.retry-count").exists())
            self.assertTrue(wt.is_dir())
            self.assertFalse(list(state.glob("still.parked.*")))

    def test_unrelated_park_is_not_retryable_when_image_exists(self):
        """Fail: a park whose reason is not a cage outage reopens because the test image exists.
        Recovery: hold not-retryable and leave the marker.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            state = td / "loop" / "eval"
            now = time.time()
            marker = park(state, "other", "grok failed", 30, now)
            podman = td / "podman"
            self._podman(podman)
            lines = run(repo, state, now, extra_env=self._cage_env(podman, "0"))
            self.assertEqual(lines, ["hold eval other not-retryable"])
            self.assertTrue(marker.is_file())
            self.assertTrue((state / "other.dispatched").is_file())
            self.assertFalse((state / "other.retry-count").exists())

    def test_no_parks_no_network_and_bad_dir_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = make_repo(td)
            env = {k: v for k, v in os.environ.items() if k != "DOLIOS_MAIN_GREEN"}
            out = subprocess.run(["python3", str(SCRIPT), "--repo", str(repo), "--dir", f"eval={td / 'none'}"], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual((out.returncode, out.stdout), (0, ""))
            bad = subprocess.run(["python3", str(SCRIPT), "--repo", str(repo), "--dir", "evq=/tmp"], capture_output=True, text=True, timeout=60)
            self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
