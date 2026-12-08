"""The launcher restore must not write pre-Dolios bytes into scripts/dolios.

How this fails: a truncated scripts/dolios is replaced from the old raw URL
(scripts/pfy at the pre-rebrand pin) and the old names come back.
Recovery: fetch scripts/dolios from a dolios commit that has that path, and
refuse to write the bytes when they still contain a legacy name.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "restore-operator-launcher.py"
PIN = "4cdb82420647adde825ce66fa499435fbd41aa11"


def _load():
    spec = importlib.util.spec_from_file_location("restore_operator_launcher", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOD = _load()
SHELL_HEAD = """#!/bin/sh
print_live_models
cmd_status() { :; }
main "$@"
"""
CLEAN = SHELL_HEAD + "".join(current for _label, _previous, current in MOD.NATIVE_WINDOW)
DIRTY = CLEAN + "exec pfy \"$@\"\n"
BARE = SHELL_HEAD + "echo documentation\n"


class RestoreLauncherTests(unittest.TestCase):
    def test_pin_is_scripts_dolios_at_a_dolios_commit(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(PIN, text)
        self.assertIn("/scripts/dolios", text)
        self.assertNotIn("/scripts/pfy", text)

    def _run(self, payload: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        dest_dir = root / "scripts"
        dest_dir.mkdir()
        dest = dest_dir / "dolios"
        dest.write_text("truncated\n", encoding="utf-8")
        blob = root / "payload.sh"
        blob.write_text(payload, encoding="utf-8")
        env = os.environ.copy()
        env["DOLIOS_RESTORE_TEST"] = "1"; env["DOLIOS_RESTORE_BYTES_FILE"] = str(blob)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return proc, dest

    def test_legacy_bytes_are_refused_and_dest_stays(self) -> None:
        proc, dest = self._run(DIRTY)
        blob = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, blob)
        self.assertEqual(dest.read_text(encoding="utf-8"), "truncated\n")
        self.assertIn("legacy name", blob.lower())

    def test_clean_dolios_bytes_are_written(self) -> None:
        proc, dest = self._run(CLEAN)
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        text = dest.read_text(encoding="utf-8")
        self.assertIn("print_live_models", text)
        self.assertNotIn("pfy", text.lower())
        self.assertNotIn("deanery", text.lower())
        for _label, _previous, current in MOD.NATIVE_WINDOW:
            self.assertIn(current, text)

    def test_repo_launcher_already_has_the_dolios_wording(self) -> None:
        text = (ROOT / "scripts" / "dolios").read_text(encoding="utf-8")
        for label, previous, current in MOD.NATIVE_WINDOW:
            self.assertIn(current, text, label)
            for old in previous:
                self.assertNotIn(old, text, label)

    def test_previous_native_window_wording_is_rewritten(self) -> None:
        body = SHELL_HEAD
        for _label, previous, _current in MOD.NATIVE_WINDOW:
            body += previous[0]
        proc, dest = self._run(body)
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        text = dest.read_text(encoding="utf-8")
        for _label, previous, current in MOD.NATIVE_WINDOW:
            self.assertIn(current, text)
            self.assertNotIn(previous[0], text)

    def test_missing_both_native_window_forms_exits_nonzero(self) -> None:
        proc, dest = self._run(BARE)
        blob = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, blob)
        self.assertIn("neither the previous native-window wording", blob)
        self.assertEqual(dest.read_text(encoding="utf-8"), "truncated\n")


class RestoreKeepsOldFileTests(unittest.TestCase):
    """Tester follow-up 5: a failed fetch, or broken fetched bytes, must not
    empty or truncate scripts/dolios. Fail: dest becomes empty. Recovery: exit
    non-zero and keep the old bytes (atomic temp-file + rename)."""

    def _case(self, payload: str | None) -> tuple[subprocess.CompletedProcess[str], Path, str]:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        (root / "scripts").mkdir()
        dest = root / "scripts" / "dolios"
        dest.write_text("truncated\n", encoding="utf-8")
        env = os.environ.copy()
        if payload is None:
            env["DOLIOS_RESTORE_TEST"] = "1"; env["DOLIOS_RESTORE_BYTES_FILE"] = str(root / "missing-payload.sh")
        else:
            blob = root / "payload.sh"
            blob.write_text(payload, encoding="utf-8")
            env["DOLIOS_RESTORE_TEST"] = "1"; env["DOLIOS_RESTORE_BYTES_FILE"] = str(blob)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)], cwd=root, env=env,
            capture_output=True, text=True, timeout=15, check=False,
        )
        return proc, dest, "truncated\n"

    def test_failed_fetch_keeps_old_file(self) -> None:
        proc, dest, old = self._case(None)
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(dest.read_text(encoding="utf-8"), old)
        self.assertIn("left unchanged", proc.stdout + proc.stderr)

    def test_broken_fetched_bytes_keep_old_file(self) -> None:
        proc, dest, old = self._case("#!/bin/sh\necho nothing useful\n")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(dest.read_text(encoding="utf-8"), old)

    def test_no_temp_files_left_behind(self) -> None:
        _proc, dest, _old = self._case("#!/bin/sh\necho nothing useful\n")
        leftovers = [p.name for p in dest.parent.iterdir() if p.name.startswith(".dolios-restore.")]
        self.assertEqual(leftovers, [])


class RestoreHardeningTests(unittest.TestCase):
    """Follow-up batch 2026-12-08: hash check on the network fetch, fsync in the
    atomic write, a clean error on an unwritable dir, and the test hook gated."""

    def _root(self) -> Path:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        (root / "scripts").mkdir()
        (root / "scripts" / "dolios").write_text("truncated\n", encoding="utf-8")
        return root

    def _run(self, root: Path, extra_env: dict) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.pop("DOLIOS_RESTORE_BYTES_FILE", None)
        env.pop("DOLIOS_RESTORE_TEST", None)
        env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT)], cwd=root, env=env,
            capture_output=True, text=True, timeout=20, check=False,
        )

    def test_pinned_blob_constant_matches_git(self) -> None:
        blob = subprocess.run(
            ["git", "rev-parse", PIN + ":scripts/dolios"], cwd=ROOT,
            capture_output=True, text=True, timeout=20, check=False,
        )
        if blob.returncode != 0:
            self.skipTest("pinned commit not in this clone")
        self.assertEqual(MOD.PIN_BLOB, blob.stdout.strip())

    def test_network_fetch_with_wrong_hash_keeps_old_file(self) -> None:
        import io
        root = self._root()
        real = MOD.urllib.request.urlopen
        MOD.urllib.request.urlopen = lambda *a, **k: io.BytesIO(b"#!/bin/sh\nprint_live_models\ncmd_status() { :; }\nmain \"$@\"\n")
        old_env = dict(os.environ)
        try:
            os.environ.pop("DOLIOS_RESTORE_BYTES_FILE", None)
            cwd = os.getcwd()
            os.chdir(root)
            with self.assertRaises(SystemExit) as cm:
                MOD.fetch_bytes()
        finally:
            os.chdir(cwd)
            MOD.urllib.request.urlopen = real
            os.environ.clear()
            os.environ.update(old_env)
        self.assertIn("does not match the pinned blob", str(cm.exception))

    def test_test_hook_without_gate_is_refused(self) -> None:
        root = self._root()
        blob = root / "payload.sh"
        blob.write_text(CLEAN, encoding="utf-8")
        proc = self._run(root, {"DOLIOS_RESTORE_BYTES_FILE": str(blob)})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("needs DOLIOS_RESTORE_TEST=1", proc.stdout + proc.stderr)
        self.assertEqual((root / "scripts" / "dolios").read_text(encoding="utf-8"), "truncated\n")

    def test_unwritable_dir_gives_clean_error(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root ignores directory write bits")
        root = self._root()
        blob = root / "payload.sh"
        blob.write_text(CLEAN, encoding="utf-8")
        sdir = root / "scripts"
        sdir.chmod(0o555)
        self.addCleanup(sdir.chmod, 0o755)
        proc = self._run(root, {"DOLIOS_RESTORE_BYTES_FILE": str(blob), "DOLIOS_RESTORE_TEST": "1"})
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertNotIn("Traceback", out)
        self.assertIn("cannot write", out)
        self.assertEqual((sdir / "dolios").read_text(encoding="utf-8"), "truncated\n")

    def test_write_is_atomic_when_it_fails_before_rename(self) -> None:
        """Atomicity behavior, replacing the old mock-call count of os.fsync.

        fsync durability (surviving power loss) is not observable in-process, so
        this checks the observable part: a failure injected before the rename
        leaves the original file byte-for-byte intact, with no partial new
        content and no temp file left; a successful write rereads the new
        content. A direct (non-atomic) write fails this test.
        """
        root = self._root()
        target = root / "scripts" / "dolios"
        original = target.read_bytes()
        real_replace = MOD.os.replace

        def fail_replace(src, dst):
            raise OSError(5, "injected failure before rename")

        MOD.os.replace = fail_replace
        try:
            with self.assertRaises(OSError):
                MOD.write_atomic(target, "new content that must not land\n")
        finally:
            MOD.os.replace = real_replace
        self.assertEqual(target.read_bytes(), original)
        leftovers = sorted(p.name for p in target.parent.iterdir() if p.name != "dolios")
        self.assertEqual(leftovers, [], leftovers)
        MOD.write_atomic(target, "new\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "new\n")
        leftovers = sorted(p.name for p in target.parent.iterdir() if p.name != "dolios")
        self.assertEqual(leftovers, [], leftovers)

