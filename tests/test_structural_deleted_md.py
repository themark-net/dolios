"""Structural checks skip files deleted in the diff.

How this fails: a change deletes a markdown file (for example the retired
site/README.md). The changed-file list still names it, and the md link check
reports it as "missing", so eval-structural goes red on a deletion.
Recovery: a changed path that no longer exists in the tree is skipped.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELECT = ROOT / "scripts" / "test_select.py"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args],
        cwd=repo, capture_output=True, text=True, check=True,
    ).stdout.strip()


class StructuralDeletedFileTests(unittest.TestCase):
    def test_deleted_markdown_is_skipped_not_reported_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q")
            (repo / "docs").mkdir()
            (repo / "docs" / "gone.md").write_text("# gone\n\n[readme](../README.md)\n", encoding="utf-8")
            (repo / "README.md").write_text("# readme\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "base")
            base = git(repo, "rev-parse", "HEAD")
            git(repo, "rm", "-q", "docs/gone.md")
            (repo / "README.md").write_text("# readme v2\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "delete docs/gone.md")
            proc = subprocess.run(
                [sys.executable, str(SELECT), "--structural-checks", "--base", base, "--head", "HEAD"],
                cwd=repo, capture_output=True, text=True, timeout=60, check=False,
            )
        out = proc.stdout + proc.stderr
        lines = proc.stdout.splitlines()
        self.assertFalse([l for l in lines if l.startswith("FAIL md links")], out)
        self.assertIn("SKIP deleted docs/gone.md", lines, out)


if __name__ == "__main__":
    unittest.main()
