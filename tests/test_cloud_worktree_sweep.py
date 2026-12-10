"""A finished test process removes doliosb-* worktrees its fixture no longer owns.

Fail: a gate rewrite keeps the build worktree outside the fixture, tearDown
deletes only the fixture, and the next interpreter leaves that directory.
Recover: importing tests sweeps a directory whose gitdir resolved under
tmp/<name>-tests and is gone. DOLIOS_TEST_KEEP_BUILD_WORKTREES=1 leaves it,
and this test deletes that directory itself.

A prefix check would also delete a gitdir under sweep-tests/../sweep-tests-evil
or under tmp/pg/.../cloud-build-tests, a directory whose fixture still exists,
or a symlink named doliosb-x. Those stay.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import unittest
from pathlib import Path

from tests._cloud_worktrees import default_parents, sweep_orphans
from tests.test_dolios_build_cloud import CLOUD, _init_repo, _run, _write_exe

ROOT = Path(__file__).resolve().parents[1]
SCRATCH_ROOT = ROOT / "tmp"
KEPT = "Worktree kept at "
KEPT_TAIL = ". Resume from that tree or pass --drop-worktree."
REVIEW_OK = (
    "blob = '\\n'.join(sys.argv)\n"
    "if 'DOLIOS-CLOUD-REVIEW' in blob:\n"
    "    print('verdict: accept')\n"
    "    raise SystemExit(0)\n"
)


def _gitdir(worktree: Path) -> Path | None:
    git_file = worktree / ".git"
    try:
        if git_file.is_symlink() or not git_file.is_file():
            return None
        line = git_file.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    if not line.startswith("gitdir:"):
        return None
    raw = line.split(":", 1)[1].strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = worktree / path
    return path


def _under(path: Path, root: Path) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(Path(os.path.realpath(root)))
    except (OSError, ValueError):
        return False
    return True


class CloudWorktreeSweepTests(unittest.TestCase):
    def setUp(self) -> None:
        leaf = "%s-%s-tests" % (self._testMethodName.replace("test_", "")[:48], uuid.uuid4().hex[:8])
        self.scratch = SCRATCH_ROOT / "sweep-tests" / leaf
        self.worktrees: list[Path] = []
        self.repo: Path | None = None
        # Registered before the scratch exists so a failed mkdir still cleans.
        self.addCleanup(self._cleanup)
        self.scratch.mkdir(parents=True)

    def _cleanup(self) -> None:
        # Only directories this test's fixture owned. A gitdir outside this
        # scratch is another lane, a pregate run, or the checkout itself.
        try:
            for path in list(self.worktrees):
                self._remove_if_ours(path)
        except Exception:
            pass
        if self.repo is not None:
            shutil.rmtree(self.repo, ignore_errors=True)
        shutil.rmtree(self.scratch, ignore_errors=True)
        try:
            self.scratch.parent.rmdir()
        except OSError:
            pass

    def _remove_if_ours(self, path: Path) -> None:
        try:
            if path.is_symlink() or not path.is_dir():
                return
            if not path.name.startswith("doliosb-"):
                return
            if _under(ROOT, path) or _under(SCRATCH_ROOT, path):
                return
            gitdir = _gitdir(path)
            if gitdir is None or not _under(gitdir, self.scratch):
                return
        except OSError:
            return
        shutil.rmtree(path, ignore_errors=True)

    def _wait_until_cwd(self, proc: subprocess.Popen, directory: Path) -> None:
        # Popen returns before the child has applied cwd. Sweeping in that
        # gap would delete the directory and hide a broken in-use check.
        want = os.path.realpath(directory)
        deadline = time.monotonic() + 5
        seen = ""
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail("holder exited before its cwd was %s" % want)
            try:
                seen = os.readlink("/proc/%s/cwd" % proc.pid)
            except OSError:
                seen = ""
            if seen == want:
                return
            time.sleep(0.02)
        self.fail("holder cwd stayed %s, wanted %s" % (seen, want))

    def _stop(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def _fresh(self, keep: bool) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        if keep:
            env["DOLIOS_TEST_KEEP_BUILD_WORKTREES"] = "1"
        else:
            env.pop("DOLIOS_TEST_KEEP_BUILD_WORKTREES", None)
        return subprocess.run(
            [sys.executable, "-c", "import tests"],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def _kept_worktree(self) -> Path:
        self.repo = _init_repo(self.scratch / "repo")
        side = self.scratch / "side"
        side.mkdir()
        grok = _write_exe(
            side / "grok.py",
            "#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n"
            + REVIEW_OK
            + "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n",
        )
        gate = _write_exe(
            side / "gate.py",
            "#!/usr/bin/env python3\nfrom pathlib import Path\n"
            "if Path('kept.py').exists():\n"
            "    Path('kept.py').write_text('value = 999\\n', encoding='utf-8')\n"
            "print('GATE-OK')\n",
        )
        argv = [
            sys.executable,
            str(CLOUD),
            "add kept value 1",
            "--repo",
            str(self.repo),
            "--retries",
            "0",
            "--timeout",
            "30",
            "--test-cmd",
            "%s %s" % (sys.executable, gate),
            "--grok-cmd",
            str(grok),
            "--receipt-dir",
            str(side / "r"),
        ]
        # TMPDIR is this scratch, which is too long for the harness2 socket, so
        # the kept worktree is created outside the fixture.
        proc = _run(argv, self.repo, env={"TMPDIR": str(self.scratch)}, timeout=120)
        text = (proc.stdout or "") + (proc.stderr or "")
        receipt_path = side / "r" / "receipt.json"
        self.assertTrue(receipt_path.is_file(), text)
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["reason"], "gate-rewrote", text)
        self.assertFalse(receipt["worktree_removed"], text)
        recovery = receipt["recovery"] or ""
        self.assertIn(KEPT, recovery, text)
        start = recovery.index(KEPT) + len(KEPT)
        end = recovery.index(KEPT_TAIL, start)
        worktree = Path(recovery[start:end])
        self.worktrees.append(worktree)
        self.assertTrue(worktree.is_dir(), worktree)
        self.assertTrue(worktree.name.startswith("doliosb-"), worktree.name)
        self.assertFalse(_under(worktree, self.repo), worktree)
        gitdir = _gitdir(worktree)
        self.assertIsNotNone(gitdir, worktree)
        assert gitdir is not None
        self.assertTrue(_under(gitdir, self.repo), gitdir)
        rel = Path(os.path.realpath(gitdir)).relative_to(SCRATCH_ROOT.resolve())
        self.assertTrue(rel.parts[0].endswith("-tests"), rel)
        scanned = {os.path.realpath(path) for path in default_parents()}
        self.assertIn(os.path.realpath(worktree.parent), scanned, worktree)
        # Same deletion tearDown uses. The worktree directory stays, and its
        # gitdir now points at a fixture that is gone.
        shutil.rmtree(self.repo, ignore_errors=True)
        self.assertFalse(gitdir.exists(), gitdir)
        self.assertTrue(worktree.is_dir(), worktree)
        return worktree

    def test_fresh_interpreter_removes_the_kept_worktree(self) -> None:
        # Fail: the kept doliosb-* directory is still there after a new
        # interpreter imports tests. Recover: that import runs the exit sweep
        # and the directory is gone. The opt-out is not set for this child.
        worktree = self._kept_worktree()
        proc = self._fresh(keep=False)
        detail = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, detail)
        self.assertFalse(worktree.exists(), worktree)

    def test_keep_flag_leaves_the_worktree_until_the_test_removes_it(self) -> None:
        # Fail: the exit sweep ignores DOLIOS_TEST_KEEP_BUILD_WORKTREES and
        # deletes a worktree the operator asked to keep. Recover: the child
        # leaves the directory, and this test removes it on the way out,
        # including when an assertion above fails.
        worktree = self._kept_worktree()
        # Do not chdir into the worktree here. A process standing in it makes
        # the sweep skip the directory, so this case would pass even if the
        # opt-out were ignored. The in-use skip is covered by the holder below.
        try:
            proc = self._fresh(keep=True)
            detail = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, detail)
            self.assertTrue(worktree.is_dir(), worktree)
            self.assertIsNotNone(_gitdir(worktree), worktree)
        finally:
            self._remove_if_ours(worktree)

    def test_sweep_leaves_live_fixtures_foreign_gitdirs_and_symlinks(self) -> None:
        # Fail: a string prefix, a missing stat, or a followed symlink removes
        # sweep-tests-evil, a pregate-shaped gitdir, a live fixture, or the
        # target of doliosb-x. Recover: only a real directory whose gitdir is
        # under scratch/<name>-tests and already gone is removed. A missing
        # parent and a file passed as a parent do not abort the sweep.
        parent = self.scratch / "parents"
        parent.mkdir()
        note = parent / "doliosb-file"
        note.write_text("not a directory\n", encoding="utf-8")
        missing = self.scratch / "gone-repo" / ".git" / "worktrees" / "wt"
        orphan = parent / "doliosb-orphan"
        orphan.mkdir()
        (orphan / ".git").write_text("gitdir: %s\n" % missing, encoding="utf-8")

        live_git = self.scratch / "live-repo" / ".git" / "worktrees" / "wt"
        live_git.mkdir(parents=True)
        (live_git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        live = parent / "doliosb-live"
        live.mkdir()
        (live / ".git").write_text("gitdir: %s\n" % live_git, encoding="utf-8")

        # The ".." is written literally. realpath collapses it to sweep-tests-evil,
        # which does not end in -tests. A startswith(scratch + "/sweep-tests")
        # check would delete it. The path is not created on disk.
        foreign = parent / "doliosb-foreign"
        foreign.mkdir()

        # Direct child is pg-sweep-keep, not *-tests, even though a deeper
        # component is named cloud-build-tests. Pregate leftovers look like this
        # under the main checkout tmp and must stay.
        pregate = (
            SCRATCH_ROOT
            / "pg-sweep-keep"
            / "run"
            / "tmp"
            / "cloud-build-tests"
            / "missing"
            / ".git"
            / "worktrees"
            / "x"
        )
        pregate_dir = parent / "doliosb-pregate"
        pregate_dir.mkdir()
        (pregate_dir / ".git").write_text("gitdir: %s\n" % pregate, encoding="utf-8")

        target = self.scratch / "symlink-target"
        target.mkdir()
        sentinel = target / "sentinel"
        sentinel.write_text("keep\n", encoding="utf-8")
        link = parent / "doliosb-x"
        link.symlink_to(target, target_is_directory=True)

        # escape-link points out of sweep-tests. The gitdir is lexically under
        # sweep-tests and does not exist, but the link resolves to pg-sweep-keep.
        # Following it and deleting would remove an orphan we do not own.
        escape_link = self.scratch / "escape-link"
        escape_link.symlink_to("../../pg-sweep-keep")
        escape = parent / "doliosb-escape"
        escape.mkdir()
        (escape / ".git").write_text(
            "gitdir: %s/missing/.git/worktrees/x\n" % escape_link,
            encoding="utf-8",
        )

        # Un-normalized on purpose. Path() would collapse the ".." and hide a
        # startswith(scratch + "/sweep-tests") bug.
        (foreign / ".git").write_text(
            "gitdir: %s/sweep-tests/../sweep-tests-evil/missing/.git/worktrees/x\n" % SCRATCH_ROOT,
            encoding="utf-8",
        )

        side_file = self.scratch / "not-a-parent"
        side_file.write_text("x\n", encoding="utf-8")
        # This process created the orphan: it is in this process's registry.
        mine = {os.path.realpath(orphan)}
        holder = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=orphan,
        )
        self.addCleanup(self._stop, holder)
        self._wait_until_cwd(holder, orphan)
        try:
            held = sweep_orphans(
                [parent, self.scratch / "no-such-parent", side_file],
                SCRATCH_ROOT,
                mine,
            )
            self.assertNotIn("doliosb-orphan", {path.name for path in held})
            self.assertTrue(orphan.is_dir(), orphan)
        finally:
            self._stop(holder)
        removed = sweep_orphans(
            [parent, self.scratch / "no-such-parent", side_file],
            SCRATCH_ROOT,
            mine,
        )
        removed_names = {path.name for path in removed}
        self.assertEqual(removed_names, {"doliosb-orphan"})
        self.assertFalse(orphan.exists())
        self.assertTrue(live.is_dir(), live)
        self.assertTrue((live_git / "HEAD").is_file(), live_git)
        self.assertTrue(foreign.is_dir(), foreign)
        self.assertTrue(pregate_dir.is_dir(), pregate_dir)
        self.assertTrue(escape.is_dir(), escape)
        self.assertTrue(escape_link.is_symlink(), escape_link)
        self.assertTrue(link.is_symlink(), link)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep\n")
        self.assertEqual(note.read_text(encoding="utf-8"), "not a directory\n")
        self.assertFalse((SCRATCH_ROOT / "sweep-tests-evil").exists())
        self.assertFalse((SCRATCH_ROOT / "pg-sweep-keep").exists())

    def _fake_orphan(self, parent: Path, name: str) -> Path:
        """A doliosb-* dir whose gitdir is under this scratch and already gone."""
        missing = self.scratch / ("gone-" + name) / ".git" / "worktrees" / "wt"
        path = parent / name
        path.mkdir()
        (path / ".git").write_text("gitdir: %s\n" % missing, encoding="utf-8")
        return path

    def test_sweep_leaves_a_pre_existing_orphan_from_an_earlier_run(self) -> None:
        # Fail: the sweep matches orphans by gitdir pattern only, so it deletes
        # doliosb-* dirs that earlier runs (pregate, older lanes) left in the
        # main checkout tmp. Lead decides about those. Recover: only worktrees
        # recorded in this process's registry are removed.
        parent = self.scratch / "parents"
        parent.mkdir()
        old = self._fake_orphan(parent, "doliosb-old")
        mine = self._fake_orphan(parent, "doliosb-mine")
        removed = sweep_orphans([parent], SCRATCH_ROOT, {os.path.realpath(mine)})
        self.assertEqual({p.name for p in removed}, {"doliosb-mine"})
        self.assertTrue(old.is_dir(), old)
        self.assertFalse(mine.exists(), mine)
        # No registry at all (sweep_orphans called without one) removes nothing.
        old2 = self._fake_orphan(parent, "doliosb-old2")
        self.assertEqual(sweep_orphans([parent], SCRATCH_ROOT), [])
        self.assertTrue(old2.is_dir(), old2)

    def test_fresh_interpreter_leaves_an_orphan_it_did_not_create(self) -> None:
        # Same guard through the real exit hook: a fresh interpreter that
        # imports tests and exits must leave an orphan made before it started,
        # even when that orphan's gitdir is under this checkout's tmp/*-tests.
        parent = self.scratch / "parents"
        parent.mkdir()
        old = self._fake_orphan(parent, "doliosb-old")
        proc = self._fresh(keep=False)
        detail = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, detail)
        self.assertTrue(old.is_dir(), old)


if __name__ == "__main__":
    unittest.main()
