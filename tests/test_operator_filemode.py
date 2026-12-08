"""The operator filemode list must match the git index.

How this fails: .github/operator-filemode.txt keeps a stale blob or says
100755 for a path git stores as 100644. Recovery: regenerate each line from
git ls-files -s. Nothing else in the tree reads this file. This test is the
check.
"""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / ".github" / "operator-filemode.txt"


def _parse(text: str) -> list[tuple[str, str, str, str]]:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        meta, path = line.split("\t", 1)
        mode, blob, stage = meta.split()
        rows.append((mode, blob, stage, path))
    return rows


class OperatorFilemodeTests(unittest.TestCase):
    def test_list_matches_git_ls_files(self) -> None:
        rows = _parse(LIST.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(rows), 1)
        for mode, blob, stage, path in rows:
            proc = subprocess.run(
                ["git", "ls-files", "-s", "--", path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            got = _parse(proc.stdout)
            self.assertEqual(got, [(mode, blob, stage, path)], path)
