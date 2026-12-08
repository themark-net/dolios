"""The legacy-name guard fails when a tracked file grows a new old-name line.

How this fails: a temp repo with one assignment using the old env prefix exits 0,
so a rename can land halfway. Or a word that merely contains the servant syllable
exits 1, so ordinary prose is rewritten. Or a path listed in the exceptions file
still fails.
Recovery: delete the new line, keep ordinary words, and honour the exception list.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "scripts" / "check_legacy_names.py"
TOKEN = "PF" + "Y_FOO"
SERVANT = "men" + "tat"


def _git(repo: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


class LegacyNameGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        _git(self.repo, "init", "-q", "-b", "main")
        self._write("README.md", "Dolios gets sent out.\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        _git(self.repo, "add", "-f", rel)

    def _run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(GUARD), "--root", str(self.repo)],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_old_env_line_fails_until_removed(self) -> None:
        """Fail: a new old-prefix assignment exits 0, or a clean tree exits 1.
        Recovery: list the hit, then pass once that line is gone."""
        self._write("scripts/new.sh", "export %s=1\n" % TOKEN)
        bad = self._run()
        self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
        self.assertIn("scripts/new.sh", bad.stdout)
        self.assertIn(TOKEN, bad.stdout)
        self._write("scripts/new.sh", "export DOLIOS_FOO=1\n")
        good = self._run()
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertIn("PASS", good.stdout)

    def test_servant_syllable_inside_ordinary_words_passes(self) -> None:
        """Fail: implementation, documentation, or commentator is reported.
        Recovery: match that token only when a letter does not precede it."""
        self._write(
            "docs/words.md",
            "implementation documentation commentator fragmentation augmentation\n",
        )
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self._write("docs/words.md", "ask the " + SERVANT + "\n")
        proc = self._run()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("docs/words.md", proc.stdout)

    def test_listed_exception_is_ignored(self) -> None:
        """Fail: a path listed in the machine-readable section still fails the guard.
        Recovery: skip that path and keep failing every other hit."""
        note = "docs/REBRAND-EXCEPTIONS.md"
        self._write(
            note,
            textwrap.dedent(
                """\
                # Exceptions

                ## Machine-readable

                kept.txt
                """
            ),
        )
        self._write("kept.txt", "export %s=1\n" % TOKEN)
        self._write("other.txt", "export %s=1\n" % TOKEN)
        proc = self._run()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("kept.txt", proc.stdout)
        self.assertIn("other.txt", proc.stdout)
