"""Behavior tests for secure key storage.

Failures covered: exposed permissions, symlinks, keys inside a git checkout,
path traversal, precedence mistakes, and secret leakage through output.
Recovery: doctor --fix repairs safe permission problems and reports the exact
command when manual action is required; unsafe cases stay refused.
"""
from __future__ import annotations

import io
import json
import os
import stat
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dolioslib import free_tier_providers as free
from dolioslib import key_store as ks
from scripts import free_tier as cli
from tests._outside_repo_tmp import _make_outside_repo_tempdir

SENTINEL = "sentinel-secret-value-9f8e7d6c"


class KeyStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _make_outside_repo_tempdir(self, prefix="dolios-key-store-")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.home = self.tmp / "home"
        self.home.mkdir(mode=0o700)
        self.stack.enter_context(mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))
        self.store = self.tmp / "store"

    def run_cli(self, args, stdin: str | None = None, tty: bool = False):
        out, err = io.StringIO(), io.StringIO()
        stdin_mock = io.StringIO(stdin or "")
        stdin_mock.isatty = lambda: tty
        with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", stdin_mock):
            code = cli.main(args)
        return code, out.getvalue(), err.getvalue()

    def mode(self, path: Path) -> int:
        return stat.S_IMODE(os.lstat(path).st_mode)

    def kd(self):
        return ["--key-dir", str(self.store)]

    # --- directory and file modes ---

    def test_init_creates_private_directory(self):
        code, out, err = self.run_cli(["keys", "init", *self.kd()])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.mode(self.store), 0o700)
        self.assertIn("ready", out)

    def test_loose_directory_modes_are_refused_on_read(self):
        ks.set_key("cohere", SENTINEL, self.store)
        for mode in (0o755, 0o770):
            self.store.chmod(mode)
            with self.assertRaisesRegex(ks.KeyStoreError, "0700"):
                ks.load_key("cohere", self.store)
        self.store.chmod(0o700)
        self.assertEqual(ks.load_key("cohere", self.store), SENTINEL)

    def test_set_creates_0600_file_and_replaces_atomically(self):
        path = ks.set_key("tavily", SENTINEL + "\n", self.store)
        self.assertEqual(self.mode(path), 0o600)
        self.assertEqual(self.mode(self.store), 0o700)
        ks.set_key("tavily", "replacement-key", self.store)
        self.assertEqual(ks.load_key("tavily", self.store), "replacement-key")
        self.assertEqual(self.mode(path), 0o600)
        leftovers = [p.name for p in self.store.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_loose_file_modes_are_refused(self):
        path = ks.set_key("openrouter", SENTINEL, self.store)
        for mode in (0o644, 0o640, 0o700):
            path.chmod(mode)
            with self.assertRaisesRegex(ks.KeyStoreError, "0600"):
                ks.load_key("openrouter", self.store)

    def test_set_tightens_owned_loose_directory(self):
        self.store.mkdir(mode=0o755)
        self.store.chmod(0o755)
        ks.set_key("cohere", SENTINEL, self.store)
        self.assertEqual(self.mode(self.store), 0o700)

    # --- symlinks ---

    def test_symlinked_directory_is_refused(self):
        real = self.tmp / "real"
        ks.set_key("cohere", SENTINEL, real)
        self.store.symlink_to(real)
        with self.assertRaisesRegex(ks.KeyStoreError, "symlink"):
            ks.load_key("cohere", self.store)
        with self.assertRaisesRegex(ks.KeyStoreError, "symlink"):
            ks.set_key("cohere", "other", self.store)
        report = ks.doctor(["cohere"], self.store, fix=True)
        self.assertFalse(report["ok"])

    def test_symlinked_key_file_is_refused(self):
        real = self.tmp / "real"
        target = ks.set_key("cohere", SENTINEL, real)
        self.store.mkdir(mode=0o700)
        (self.store / "cohere.key").symlink_to(target)
        with self.assertRaisesRegex(ks.KeyStoreError, "symlink"):
            ks.load_key("cohere", self.store)
        with self.assertRaisesRegex(ks.KeyStoreError, "symlink"):
            ks.set_key("cohere", "other", self.store)
        self.assertEqual(target.read_text().strip(), SENTINEL)
        report = ks.doctor(["cohere"], self.store, fix=True)
        self.assertFalse(report["ok"])
        self.assertTrue((self.store / "cohere.key").is_symlink())

    def test_symlinked_explicit_key_file_env_is_refused(self):
        target = ks.set_key("cohere", SENTINEL, self.store)
        link = self.tmp / "link.key"
        link.symlink_to(target)
        os.environ["COHERE_API_KEY_FILE"] = str(link)
        with self.assertRaisesRegex(free.ProviderError, "symlink"):
            free.load_key("cohere")

    def test_explicit_key_file_requires_0600_and_regular_file(self):
        target = ks.set_key("cohere", SENTINEL, self.store)
        os.environ["COHERE_API_KEY_FILE"] = str(target)
        self.assertEqual(free.load_key("cohere"), SENTINEL)
        target.chmod(0o644)
        with self.assertRaisesRegex(free.ProviderError, "chmod 600"):
            free.load_key("cohere")

    # --- git checkout refusal ---

    def test_git_checkout_is_refused_for_reads_and_writes(self):
        for marker in ("dir", "file"):
            repo = self.tmp / f"repo-{marker}"
            keys = repo / "keys"
            keys.mkdir(parents=True, mode=0o700)
            keys.chmod(0o700)
            if marker == "dir":
                (repo / ".git").mkdir()
            else:
                (repo / ".git").write_text("gitdir: elsewhere\n")
            with self.assertRaisesRegex(ks.KeyStoreError, "git checkout"):
                ks.set_key("cohere", SENTINEL, keys)
            self.assertFalse((keys / "cohere.key").exists())
            path = keys / "cohere.key"
            path.write_text(SENTINEL + "\n")
            path.chmod(0o600)
            with self.assertRaisesRegex(ks.KeyStoreError, "git checkout"):
                ks.load_key("cohere", keys)
            report = ks.doctor(["cohere"], keys, fix=True)
            self.assertFalse(report["ok"])

    # --- provider names and key content ---

    def test_invalid_provider_names_are_refused(self):
        for name in ("../escape", "Cohere", "", "a/b", ".hidden", "x" * 65, "a b"):
            with self.assertRaises(ks.KeyStoreError):
                ks.set_key(name, SENTINEL, self.store)
            with self.assertRaises(ks.KeyStoreError):
                ks.load_key(name, self.store)
        self.assertFalse((self.tmp / "escape.key").exists())

    def test_invalid_key_material_is_refused_without_echo(self):
        for bad in ("", "   \n", "has space", "nul\x00byte", "tab\there"):
            with self.assertRaises(ks.KeyStoreError) as ctx:
                ks.set_key("cohere", bad, self.store)
            if bad.strip():
                self.assertNotIn(bad.strip(), str(ctx.exception))
        self.assertEqual(ks.normalize_key(SENTINEL + "\r\n"), SENTINEL)

    # --- precedence ---

    def test_precedence_env_then_file_then_store_then_legacy(self):
        legacy = self.home / ".config" / "free-tier-keys"
        legacy.mkdir(parents=True)
        legacy.chmod(0o700)
        (legacy / "cohere.key").write_text("legacy-key\n")
        (legacy / "cohere.key").chmod(0o600)
        self.assertEqual(free.load_key("cohere"), "legacy-key")
        self.assertEqual(ks.locate_key("cohere")["source"], "legacy key store")

        primary = self.home / ".config" / "dolios" / "keys"
        ks.set_key("cohere", "primary-key")
        self.assertEqual(primary.stat().st_mode & 0o777, 0o700)
        self.assertEqual(free.load_key("cohere"), "primary-key")

        custom = self.tmp / "custom"
        ks.set_key("cohere", "custom-key", custom)
        os.environ["DOLIOS_FREE_TIER_KEYS_DIR"] = str(custom)
        self.assertEqual(free.load_key("cohere"), "custom-key")
        newer = self.tmp / "newer"
        ks.set_key("cohere", "newer-key", newer)
        os.environ["DOLIOS_KEY_DIR"] = str(newer)
        self.assertEqual(free.load_key("cohere"), "newer-key")
        self.assertEqual(ks.load_key("cohere", custom), "custom-key")

        explicit = ks.set_key("cohere", "file-key", self.tmp / "explicit-dir")
        os.environ["COHERE_API_KEY_FILE"] = str(explicit)
        self.assertEqual(free.load_key("cohere"), "file-key")
        os.environ["COHERE_API_KEY"] = "env-key"
        self.assertEqual(free.load_key("cohere"), "env-key")

    def test_explicit_directory_does_not_fall_back_to_legacy(self):
        legacy = self.home / ".config" / "free-tier-keys"
        legacy.mkdir(parents=True)
        legacy.chmod(0o700)
        (legacy / "cohere.key").write_text("legacy-key\n")
        (legacy / "cohere.key").chmod(0o600)
        os.environ["DOLIOS_KEY_DIR"] = str(self.store)
        with self.assertRaises(ks.KeyStoreError) as ctx:
            ks.load_key("cohere")
        self.assertTrue(ctx.exception.missing)

    def test_broken_explicit_source_fails_closed(self):
        ks.set_key("cohere", "stored-key", self.store)
        os.environ["DOLIOS_KEY_DIR"] = str(self.store)
        os.environ["COHERE_API_KEY_FILE"] = str(self.tmp / "missing.key")
        with self.assertRaises(free.ProviderError):
            free.load_key("cohere")

    # --- CLI ---

    def test_cli_set_from_stdin_and_file_status_unset(self):
        code, out, err = self.run_cli(["keys", "set", "openrouter", "--from-stdin", *self.kd()], SENTINEL + "\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.mode(self.store / "openrouter.key"), 0o600)
        src = self.tmp / "cohere.txt"
        src.write_text(SENTINEL + "-cohere\n")
        code, out2, err2 = self.run_cli(["keys", "set", "cohere", "--from-file", str(src), *self.kd()])
        self.assertEqual(code, 0, err2)
        code, status, err3 = self.run_cli(["keys", "status", *self.kd()])
        self.assertEqual(code, 0, err3)
        self.assertIn("openrouter", status)
        self.assertIn("set", status)
        self.assertIn("tavily", status)
        code, js, _ = self.run_cli(["keys", "status", "--json", *self.kd()])
        data = json.loads(js)
        self.assertTrue(data["providers"]["openrouter"]["configured"])
        self.assertFalse(data["providers"]["tavily"]["configured"])
        code, out4, err4 = self.run_cli(["keys", "unset", "openrouter", *self.kd()])
        self.assertEqual(code, 0, err4)
        self.assertFalse((self.store / "openrouter.key").exists())
        for text in (out, err, out2, err2, status, err3, js, out4, err4):
            self.assertNotIn(SENTINEL, text)

    def test_cli_set_uses_masked_prompt_by_default(self):
        with mock.patch("sys.stdin") as fake_stdin, mock.patch.object(
                cli.getpass, "getpass", return_value=SENTINEL) as prompt:
            fake_stdin.isatty.return_value = True
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["keys", "set", "tavily", *self.kd()])
        self.assertEqual(code, 0, err.getvalue())
        prompt.assert_called_once()
        self.assertEqual(ks.load_key("tavily", self.store), SENTINEL)
        self.assertNotIn(SENTINEL, out.getvalue() + err.getvalue())

    def test_cli_set_without_terminal_asks_for_stdin(self):
        with mock.patch("sys.stdin") as fake_stdin:
            fake_stdin.isatty.return_value = False
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["keys", "set", "tavily", *self.kd()])
        self.assertEqual(code, 1)
        self.assertIn("--from-stdin", err.getvalue())

    def test_cli_rejects_secret_passed_as_argument_without_echoing_it(self):
        code, out, err = self.run_cli(["keys", "set", "cohere", SENTINEL, *self.kd()])
        self.assertEqual(code, 2)
        self.assertNotIn(SENTINEL, out + err)
        self.assertFalse((self.store / "cohere.key").exists())

    def test_setup_guided_flow_skip_keep_and_set(self):
        ks.set_key("cohere", "existing-cohere", self.store)
        answers = iter([SENTINEL, "", ""])
        prompts = []

        def fake_getpass(prompt=""):
            prompts.append(prompt)
            return next(answers)

        with mock.patch.object(cli.getpass, "getpass", side_effect=fake_getpass), \
                mock.patch("sys.stdin.isatty", return_value=True):
            code, out, err = self.run_cli(["keys", "setup", *self.kd()], tty=True)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(prompts), 3)
        self.assertIn("already set", prompts[1])
        self.assertEqual(ks.load_key("openrouter", self.store), SENTINEL)
        self.assertEqual(ks.load_key("cohere", self.store), "existing-cohere")
        self.assertFalse((self.store / "tavily.key").exists())
        self.assertEqual(self.mode(self.store), 0o700)
        self.assertIn("skipped", out)
        self.assertNotIn(SENTINEL, out + err)

    def test_setup_verify_runs_live_checks(self):
        with mock.patch.object(cli.getpass, "getpass", return_value=""), \
                mock.patch.object(cli, "_health", return_value=(0, {p: {"ok": True} for p in free.PROVIDERS})) as health:
            code, out, err = self.run_cli(["keys", "setup", "--verify", *self.kd()], tty=True)
        self.assertEqual(code, 0, err)
        health.assert_called_once()
        self.assertIn("live check ok", out)

    def test_doctor_reports_and_fixes_loose_permissions(self):
        path = ks.set_key("cohere", SENTINEL, self.store)
        path.chmod(0o644)
        self.store.chmod(0o755)
        code, out, err = self.run_cli(["keys", "doctor", *self.kd()])
        self.assertEqual(code, 1)
        self.assertIn("0700", out)
        self.assertIn("keys doctor --fix", out)
        code, out, err = self.run_cli(["keys", "doctor", "--fix", *self.kd()])
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.mode(self.store), 0o700)
        self.assertEqual(self.mode(path), 0o600)
        self.assertEqual(ks.load_key("cohere", self.store), SENTINEL)
        self.assertNotIn(SENTINEL, out + err)
        code, js, _ = self.run_cli(["keys", "doctor", "--json", *self.kd()])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(js)["ok"])

    def test_doctor_fix_refuses_symlink_and_repo(self):
        self.store.mkdir(mode=0o700)
        outside = self.tmp / "outside.key"
        outside.write_text(SENTINEL)
        outside.chmod(0o644)
        (self.store / "cohere.key").symlink_to(outside)
        code, out, err = self.run_cli(["keys", "doctor", "--fix", *self.kd()])
        self.assertEqual(code, 1)
        self.assertEqual(self.mode(outside), 0o644)
        self.assertNotIn(SENTINEL, out + err)

    def test_zero_leak_in_exceptions_and_reports(self):
        path = ks.set_key("cohere", SENTINEL, self.store)
        path.chmod(0o644)
        with self.assertRaises(ks.KeyStoreError) as ctx:
            ks.load_key("cohere", self.store)
        self.assertNotIn(SENTINEL, str(ctx.exception) + repr(ctx.exception))
        for args in (["keys", "status", "--json", *self.kd()], ["keys", "doctor", "--json", *self.kd()],
                     ["keys", "status", *self.kd()], ["status"]):
            _, out, err = self.run_cli(args)
            self.assertNotIn(SENTINEL, out + err)
        report = ks.status(["cohere"], self.store)
        self.assertNotIn(SENTINEL, json.dumps(report) + repr(report))


if __name__ == "__main__":
    unittest.main()
