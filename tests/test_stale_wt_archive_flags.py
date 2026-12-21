import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "stale_wt_archive.py"
sys.path.insert(0, str(ROOT / "scripts"))
import stale_wt_archive  # noqa: E402


def run(*args, cwd=None, check=True):
    r = subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd,
                       capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"git {args} failed: {r.stdout} {r.stderr}")
    return r


class TestStaleWtArchiveFlags(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.wt = base / "wt"
        self.repo.mkdir()
        run("-C", str(self.repo), "init", "-b", "main")
        run("-C", str(self.repo), "config", "user.email", "test@example.com")
        run("-C", str(self.repo), "config", "user.name", "Test")
        (self.repo / "f.txt").write_text("original\n")
        (self.repo / ".gitignore").write_text("tmp/\n")
        run("-C", str(self.repo), "add", ".")
        run("-C", str(self.repo), "commit", "-m", "initial")
        run("-C", str(self.repo), "worktree", "add", "-b", "bot/test-0101", str(self.wt))

    def cli_classify(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "--wt", str(self.wt), "--classify"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_baseline_clean(self):
        self.assertEqual(stale_wt_archive.classify(self.wt), "clean")
        self.assertEqual(self.cli_classify(), "clean")

    def test_ignored_only(self):
        (self.wt / "tmp").mkdir()
        (self.wt / "tmp" / "note").write_text("note\n")
        self.assertEqual(stale_wt_archive.classify(self.wt), "ignored")
        self.assertEqual(self.cli_classify(), "ignored")

    def test_assume_unchanged_modified_is_dirty(self):
        run("-C", str(self.wt), "update-index", "--assume-unchanged", "f.txt")
        (self.wt / "f.txt").write_text("modified\n")
        self.assertEqual(stale_wt_archive.classify(self.wt), "dirty")
        self.assertEqual(self.cli_classify(), "dirty")

    def test_skip_worktree_deleted_is_dirty(self):
        run("-C", str(self.wt), "update-index", "--skip-worktree", "f.txt")
        (self.wt / "f.txt").unlink()
        self.assertEqual(stale_wt_archive.classify(self.wt), "dirty")
        self.assertEqual(self.cli_classify(), "dirty")


if __name__ == "__main__":
    unittest.main()
