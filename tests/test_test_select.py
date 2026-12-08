#!/usr/bin/env python3
"""Selection modes on a real temp git repo.

How this fails: a docs edit runs the suite, a leaf edit misses an importer,
or a kalshi/trading/deploy/secret path (or .github, or an unknown file) is
allowed to skip tests. Recovery: mode full for risky, core, and unknown
paths; the nightly full suite is the backstop for a missed dynamic import.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELECT = ROOT / "scripts" / "test_select.py"

PAD = 3


def _git(cwd: Path, *args: str) -> None:
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "select-test"
    env["GIT_AUTHOR_EMAIL"] = "select-test@example.com"
    env["GIT_COMMITTER_NAME"] = "select-test"
    env["GIT_COMMITTER_EMAIL"] = "select-test@example.com"
    proc = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {args[0]} failed: {proc.stderr or proc.stdout}")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _base_repo(tmp: Path) -> None:
    _git(tmp, "init", "-b", "main")
    _git(tmp, "config", "user.email", "select-test@example.com")
    _git(tmp, "config", "user.name", "select-test")
    _write(tmp / "dolioslib" / "__init__.py", '"""pkg"""\n')
    _write(tmp / "dolioslib" / "leaf.py", "VALUE = 1\n")
    _write(tmp / "dolioslib" / "mid.py", "from dolioslib.leaf import VALUE\n")
    _write(
        tmp / "tests" / "__init__.py",
        "",
    )
    _write(
        tmp / "tests" / "test_leaf.py",
        "from dolioslib.leaf import VALUE\n\ndef test_leaf():\n    assert VALUE == 1\n",
    )
    _write(
        tmp / "tests" / "test_mid.py",
        "from dolioslib.mid import VALUE\n\ndef test_mid():\n    assert VALUE == 1\n",
    )
    _write(
        tmp / "tests" / "test_other.py",
        "def test_other():\n    assert True\n",
    )
    for index in range(PAD):
        _write(
            tmp / "tests" / f"test_pad{index}.py",
            f"def test_pad_{index}():\n    assert True\n",
        )
    _write(tmp / "docs" / "readme.md", "# readme\n")
    _git(tmp, "add", "-A")
    _git(tmp, "commit", "-m", "base")


def _select(tmp: Path, base: str = "HEAD~1", head: str = "HEAD") -> dict:
    proc = subprocess.run(
        [os.sys.executable, str(SELECT), "--root", str(tmp), "--base", base, "--head", head],
        cwd=tmp,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stderr or proc.stdout)
    return json.loads(proc.stdout)


def _commit_all(tmp: Path, message: str) -> None:
    _git(tmp, "add", "-A")
    _git(tmp, "commit", "-m", message)


class TestSelectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="dolios-sel-"))
        _base_repo(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_nothing_changed_is_none(self) -> None:
        data = _select(self.tmp, "HEAD", "HEAD")
        self.assertEqual(data["mode"], "none")
        self.assertEqual(data["modules"], [])
        self.assertEqual(data["source"], "ast")

    def test_docs_only_is_structural_with_no_modules(self) -> None:
        readme = self.tmp / "docs" / "readme.md"
        readme.write_text("# readme\n\nA sentence.\n", encoding="utf-8")
        _commit_all(self.tmp, "docs")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "structural", data["reason"])
        self.assertEqual(data["modules"], [])
        self.assertIn("docs/readme.md", data["changed"])

    def test_leaf_change_selects_only_importing_tests(self) -> None:
        leaf = self.tmp / "dolioslib" / "leaf.py"
        leaf.write_text("VALUE = 1\n# touched\n", encoding="utf-8")
        _commit_all(self.tmp, "leaf")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(set(data["modules"]), {"tests.test_leaf", "tests.test_mid"})
        self.assertNotIn("tests.test_other", data["modules"])
        self.assertNotIn("tests.test_pad0", data["modules"])

    def test_risky_paths_are_full(self) -> None:
        # These names sit under docs/ so a missing risky glob would be structural.
        for rel in (
            "docs/kalshi-note.md",
            "docs/trading-note.md",
            "docs/deploy-note.md",
            "docs/secret-note.md",
        ):
            with self.subTest(rel=rel):
                _git(self.tmp, "reset", "--hard", "HEAD")
                _write(self.tmp / rel, "# note\n")
                _commit_all(self.tmp, rel)
                data = _select(self.tmp)
                self.assertEqual(data["mode"], "full", data["reason"])
                self.assertIn("risky glob", data["reason"])
                self.assertGreaterEqual(len(data["modules"]), 6)

    def test_github_workflow_is_full(self) -> None:
        _write(self.tmp / ".github" / "workflows" / "ci.yml", "name: ci\n")
        _commit_all(self.tmp, "workflow")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "full", data["reason"])
        self.assertIn("core glob", data["reason"])
        self.assertIn(".github/workflows/ci.yml", data["changed"])

    def test_paths_keeps_a_leading_dot_directory(self) -> None:
        # --paths must not strip the dot. .github without it is not a core glob,
        # and the reason would be "no test reference" instead of "core glob".
        _write(self.tmp / ".github" / "workflows" / "ci.yml", "name: ci\n")
        proc = subprocess.run(
            [
                os.sys.executable,
                str(SELECT),
                "--root",
                str(self.tmp),
                "--paths",
                ".github/workflows/ci.yml",
            ],
            cwd=self.tmp,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertEqual(data["mode"], "full", data["reason"])
        self.assertIn("core glob", data["reason"])
        self.assertIn(".github/workflows/ci.yml", data["changed"])

    def test_unknown_file_is_full(self) -> None:
        _write(self.tmp / "blob.dat", "xyz\n")
        _commit_all(self.tmp, "blob")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "full", data["reason"])
        self.assertIn("unknown file", data["reason"])

    def test_changed_test_selects_itself(self) -> None:
        path = self.tmp / "tests" / "test_other.py"
        path.write_text("def test_other():\n    assert 1 == 1\n", encoding="utf-8")
        _commit_all(self.tmp, "test")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertIn("tests.test_other", data["modules"])
        self.assertNotIn("tests.test_leaf", data["modules"])

    def test_stage_card_selects_the_assembly_test_only(self) -> None:
        # The assembly test does not embed the card path. A card edit must
        # still run that module, and must not run the rest of the suite.
        # The names are split so this file is not a string hit for the real
        # assembler module.
        card = "widget" + ".json"
        assembly = "test_stage_" + "registry.py"
        _write(
            self.tmp / "dolioslib" / ("stage_" + "registry.py"),
            "def load_stages(root):\n    return {}\n",
        )
        _write(
            self.tmp / "tests" / assembly,
            "def test_load():\n    assert True\n",
        )
        _write(
            self.tmp / "data" / "stages" / card,
            '{"name": "Widget", "integration_stage": "I1"}\n',
        )
        _write(self.tmp / "data" / "notes.json", '{"ok": true}\n')
        _commit_all(self.tmp, "cards")
        _write(
            self.tmp / "data" / "stages" / card,
            '{"name": "Widget", "integration_stage": "I2"}\n',
        )
        _commit_all(self.tmp, "edit card")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(data["modules"], ["tests." + "test_stage_registry"])
        _write(self.tmp / "data" / "notes.json", '{"ok": false}\n')
        _commit_all(self.tmp, "notes")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "structural", data["reason"])
        self.assertEqual(data["modules"], [])

    def test_new_verdict_does_not_select_other_tools(self) -> None:
        # Fail: a new eval/evals/gum/VERDICT.json selects every test that
        # contains the basename, so the eval lane runs unrelated verdict
        # tests and parks. Recovery: the basename is generic. A test that
        # names this path still runs. A verdict nobody names does not force
        # the full suite. Same for receipt.json.
        _write(
            self.tmp / "tests" / "test_any_verdict.py",
            'PATH = "VERDICT.json"\n\ndef test_any():\n    assert PATH\n',
        )
        _write(
            self.tmp / "tests" / "test_gum_verdict.py",
            'PATH = "eval/evals/gum/VERDICT.json"\n\ndef test_gum():\n    assert PATH\n',
        )
        _write(
            self.tmp / "tests" / "test_any_receipt.py",
            'PATH = "receipt.json"\n\ndef test_any():\n    assert PATH\n',
        )
        _write(
            self.tmp / "tests" / "test_gum_receipt.py",
            'PATH = "eval/integrate/gum/receipt.json"\n\ndef test_gum():\n    assert PATH\n',
        )
        _commit_all(self.tmp, "artifact tests")
        _write(self.tmp / "eval" / "evals" / "gum" / "VERDICT.json", "{}\n")
        _commit_all(self.tmp, "gum verdict")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(data["modules"], ["tests.test_gum_verdict"])
        _write(self.tmp / "eval" / "evals" / "other" / "VERDICT.json", "{}\n")
        _commit_all(self.tmp, "other verdict")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "structural", data["reason"])
        self.assertEqual(data["modules"], [])
        _write(self.tmp / "eval" / "integrate" / "gum" / "receipt.json", "{}\n")
        _commit_all(self.tmp, "gum receipt")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(data["modules"], ["tests.test_gum_receipt"])
        _write(self.tmp / "eval" / "integrate" / "other" / "receipt.json", "{}\n")
        _commit_all(self.tmp, "other receipt")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "structural", data["reason"])
        self.assertEqual(data["modules"], [])


    def test_lane_data_records_select_only_tests_naming_the_full_path(self) -> None:
        # Fail (dry run 2026-12-05): a commit-check eval lane committed
        # results.json and fixtures/path-mirror.toml next to VERDICT.json. The
        # unnamed fixture forced mode full (476 modules), so the lane parked.
        # Data records under eval/evals/<slug>/ and eval/integrate/<slug>/ stay
        # structural unless a test names the full path. Runnable files keep
        # the ordinary rules (see the probe.py and run-on-main.sh tests).
        _write(
            self.tmp / "tests" / "test_gum_results.py",
            'PATH = "eval/evals/gum/results.json"\n\ndef test_gum():\n    assert PATH\n',
        )
        _commit_all(self.tmp, "results tests")
        for rel in ("eval/evals/zed/VERDICT.json", "eval/evals/zed/results.json",
                    "eval/evals/zed/fixtures/path-mirror.toml", "eval/evals/zed/trace.json"):
            _write(self.tmp / rel, "{}\n")
        _commit_all(self.tmp, "zed records")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "structural", data["reason"])
        self.assertEqual(data["modules"], [])
        _write(self.tmp / "eval" / "evals" / "gum" / "results.json", '{"ok": 1}\n')
        _commit_all(self.tmp, "gum results")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(data["modules"], ["tests.test_gum_results"])
        # Shared eval code outside a tool dir keeps the old rules.
        _write(self.tmp / "eval" / "results.json", "{}\n")
        _commit_all(self.tmp, "shared eval file")
        data = _select(self.tmp)
        self.assertNotEqual(data["mode"], "structural", data["reason"])

    def test_edited_probe_py_selects_the_same_modules_main_would(self) -> None:
        # probe.py is runnable, so basename hits still apply. Sibling data
        # records must not bump the run to mode full.
        _write(
            self.tmp / "tests" / "test_other_probe.py",
            'PATH = "eval/evals/other/probe.py"\nBASE = "probe.py results.json path-mirror.toml"\n\ndef test_other():\n    assert PATH\n',
        )
        _write(
            self.tmp / "tests" / "test_gum_probe.py",
            'PATH = "eval/evals/gum/probe.py"\n\ndef test_gum():\n    assert PATH\n',
        )
        _commit_all(self.tmp, "probe tests")
        for rel in ("eval/evals/zed/probe.py", "eval/evals/zed/results.json",
                    "eval/evals/zed/fixtures/path-mirror.toml"):
            _write(self.tmp / rel, "x = 1\n")
        _commit_all(self.tmp, "zed probe and records")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(set(data["modules"]), {"tests.test_other_probe", "tests.test_gum_probe"})
        _write(self.tmp / "eval" / "evals" / "gum" / "probe.py", "x = 2\n")
        _commit_all(self.tmp, "gum probe")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertEqual(set(data["modules"]), {"tests.test_other_probe", "tests.test_gum_probe"})

    def test_unknown_type_under_a_tool_dir_keeps_mode_full(self) -> None:
        _write(self.tmp / "eval" / "integrate" / "zed" / "notes.bin", "x\n")
        _commit_all(self.tmp, "unknown type")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "full", data["reason"])
        self.assertIn("unknown file", data["reason"])

    def test_hiroute_style_run_on_main_sh_selects_path_joined_tests(self) -> None:
        # Reviewer B1: tests build the path from parts, so the full path is
        # never one literal. The runner must still be selected.
        _write(
            self.tmp / "tests" / "test_hiroute_run.py",
            "from pathlib import Path\n"
            "ROOT = Path('.')\n"
            'SCRIPT = ROOT / "eval" / "integrate" / "hiroute" / "run-on-main.sh"\n'
            "def test_it():\n"
            "    assert SCRIPT.is_file()\n",
        )
        _write(self.tmp / "eval" / "integrate" / "hiroute" / "run-on-main.sh", "#!/bin/sh\nexit 1\n")
        _commit_all(self.tmp, "hiroute runner")
        _write(self.tmp / "eval" / "integrate" / "hiroute" / "run-on-main.sh", "#!/bin/sh\nexit 0\nexit 1\n")
        _commit_all(self.tmp, "edit hiroute runner")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertIn("tests.test_hiroute_run", data["modules"])
        self.assertNotEqual(data["mode"], "structural")

    def test_ollama_run_on_main_fail_style_is_selected(self) -> None:
        _write(
            self.tmp / "tests" / "test_ollama_run_on_main_fail.py",
            "from pathlib import Path\n"
            "ROOT = Path('.')\n"
            'SCRIPT = ROOT / "eval" / "integrate" / "ollama" / "run-on-main.sh"\n'
            "def test_it():\n"
            "    assert SCRIPT.is_file()\n",
        )
        _write(self.tmp / "eval" / "integrate" / "ollama" / "run-on-main.sh", "#!/bin/sh\nexit 1\n")
        _commit_all(self.tmp, "ollama runner")
        _write(self.tmp / "eval" / "integrate" / "ollama" / "run-on-main.sh", "#!/bin/sh\nexit 0\n")
        _commit_all(self.tmp, "edit ollama runner")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertIn("tests.test_ollama_run_on_main_fail", data["modules"])

    def test_arize_probe_py_edit_selects_basename_matches(self) -> None:
        _write(
            self.tmp / "tests" / "test_arize_probe.py",
            'PATH = "eval/evals/arize-phoenix/probe.py"\nBASE = "probe.py"\n\ndef test_it():\n    assert PATH\n',
        )
        _write(self.tmp / "eval" / "evals" / "arize-phoenix" / "probe.py", "VALUE = 1\n")
        _commit_all(self.tmp, "arize probe")
        _write(self.tmp / "eval" / "evals" / "arize-phoenix" / "probe.py", "VALUE = 2\n")
        _commit_all(self.tmp, "edit arize probe")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertIn("tests.test_arize_probe", data["modules"])

    def test_autoloop_stub_lane_py_selects_path_joined_tests(self) -> None:
        # Reviewer B1: same path-joined reference for a runnable .py file.
        _write(
            self.tmp / "tests" / "test_autoloop_trial.py",
            "from pathlib import Path\n"
            "ROOT = Path('.')\n"
            'STUB = ROOT / "eval" / "integrate" / "agent-autoloop" / "stub_lane.py"\n'
            "def test_it():\n"
            "    assert STUB.is_file()\n",
        )
        _write(self.tmp / "eval" / "integrate" / "agent-autoloop" / "stub_lane.py", "VALUE = 1\n")
        _commit_all(self.tmp, "autoloop stub")
        _write(self.tmp / "eval" / "integrate" / "agent-autoloop" / "stub_lane.py", "VALUE = 2\n")
        _commit_all(self.tmp, "edit autoloop stub")
        data = _select(self.tmp)
        self.assertEqual(data["mode"], "affected", data["reason"])
        self.assertIn("tests.test_autoloop_trial", data["modules"])


if __name__ == "__main__":
    unittest.main()
