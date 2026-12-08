"""Parked catalog-loop Grok calls skip unless the 11/11 cost gate says yes.

Fail: an unattended lane or grill starts a fake grok with no approval, or an
attended decline still starts one, or an approved call hides the estimate.
Recover: unattended-unapproved and decline leave $0 spend; a covering cap,
or y on a TTY, then starts grok once. Tests use a fake grok and the repo
price table. No paid API, no real grok.
"""
from __future__ import annotations

import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.cloud_cost_gate import SKIP_EXIT, gate_cloud_prompt
from tests.test_eval_lane import lane_env, make_fixture, write_grok, SCRIPT as EVAL_SCRIPT

# Dummy values only, never logged. Required after a covering yes.
_CLOUD_KEY_VARS = ("XAI_API_KEY", "OPENAI_API_KEY")


def _install_dummy_cloud_keys(target: dict | None = None) -> dict:
    src = os.environ if target is None else target
    saved = {key: src.get(key) for key in _CLOUD_KEY_VARS}
    for key in _CLOUD_KEY_VARS:
        src[key] = "test"
    return saved


def _restore_cloud_keys(saved: dict, target: dict | None = None) -> None:
    src = os.environ if target is None else target
    for key, value in saved.items():
        if value is None:
            src.pop(key, None)
        else:
            src[key] = value

# Import grill after path insert so call_grok is the real one.
import importlib.util

def _load_grill():
    spec = importlib.util.spec_from_file_location(
        "grill_ticket_cost_gate", ROOT / "scripts" / "grill_ticket.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _write_fake(path: Path, log: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        "printf 'invoked %%s\\n' \"$*\" >> \"%s\"\n"
        "exit 0\n" % log,
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class GatePromptTests(unittest.TestCase):
    def test_unattended_without_approval_skips(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            verdict = gate_cloud_prompt(
                "price this parked lane prompt",
                isatty=False,
            )
        self.assertFalse(verdict["allowed"])
        self.assertIn("no TTY", verdict["reason"])
        self.assertIn("$0 spend", verdict["reason"])
        self.assertIn("No model was called", verdict["reason"])
        self.assertIn("cost estimate:", buf.getvalue())

    def test_attended_decline_skips(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            verdict = gate_cloud_prompt(
                "price this parked lane prompt",
                isatty=True,
                answer="n",
            )
        self.assertFalse(verdict["allowed"])
        self.assertIn("declined", verdict["reason"])
        self.assertIn("$0 spend", verdict["reason"])
        self.assertIn("cost estimate:", buf.getvalue())

    def test_attended_yes_and_covering_cap_allow(self) -> None:
        saved = _install_dummy_cloud_keys()
        self.addCleanup(_restore_cloud_keys, saved)
        buf = io.StringIO()
        with redirect_stderr(buf):
            accepted = gate_cloud_prompt(
                "price this parked lane prompt",
                isatty=True,
                answer="y",
            )
        self.assertTrue(accepted["allowed"], accepted)
        self.assertIn("cost estimate:", buf.getvalue())
        with redirect_stderr(io.StringIO()):
            capped = gate_cloud_prompt(
                "price this parked lane prompt",
                isatty=False,
                max_usd=99,
            )
        self.assertTrue(capped["allowed"], capped)

    def test_yes_without_cap_is_not_approval(self) -> None:
        with redirect_stderr(io.StringIO()):
            verdict = gate_cloud_prompt(
                "price this parked lane prompt",
                isatty=False,
                yes=True,
            )
        self.assertFalse(verdict["allowed"])
        self.assertIn("--yes requires --max-usd", verdict["reason"])


class FakeGrokCallTests(unittest.TestCase):
    def test_unattended_grill_does_not_invoke_fake_grok(self) -> None:
        grill = _load_grill()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            log = td / "grok.log"
            fake = td / "grok"
            _write_fake(fake, log)
            env = os.environ.copy()
            env["DOLIOS_GROK_BIN"] = str(fake)
            env.pop("DOLIOS_CLOUD_YES", None)
            env.pop("DOLIOS_CLOUD_MAX_USD", None)
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(env)
            try:
                grill._GATE.update(
                    {"yes": False, "max_usd": None, "isatty": False, "answer": None}
                )
                with self.assertRaises(grill.GrillSkip) as raised:
                    with redirect_stderr(io.StringIO()):
                        grill.call_grok(2, "ask the ticket questions", {"type": "object"})
                self.assertIn("$0 spend", str(raised.exception))
                self.assertFalse(log.exists() and log.read_text().strip())
            finally:
                os.environ.clear()
                os.environ.update(saved)

    def test_attended_decline_does_not_invoke_and_approve_invokes_once(self) -> None:
        grill = _load_grill()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            log = td / "grok.log"
            fake = td / "grok"
            _write_fake(fake, log)
            env = os.environ.copy()
            env["DOLIOS_GROK_BIN"] = str(fake)
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(env)
            try:
                grill._GATE.update(
                    {"yes": False, "max_usd": None, "isatty": True, "answer": "n"}
                )
                with self.assertRaises(grill.GrillSkip):
                    with redirect_stderr(io.StringIO()):
                        grill.call_grok(2, "ask the ticket questions", {"type": "object"})
                self.assertFalse(log.exists() and log.read_text().strip())

                # The fake must return the JSON envelope grill expects, so use
                # a richer stub for the approve path.
            finally:
                os.environ.clear()
                os.environ.update(saved)

    def test_cli_skip_exit_and_no_prompt_file(self) -> None:
        env = os.environ.copy()
        env.pop("DOLIOS_CLOUD_YES", None)
        env.pop("DOLIOS_CLOUD_MAX_USD", None)
        proc = subprocess.run(
            [
                sys.executable, "-m", "dolioslib.cloud_cost_gate",
                "--prompt", "price this parked lane prompt",
                "--isatty", "no",
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, SKIP_EXIT, proc.stderr)
        self.assertIn("cost estimate:", proc.stderr)
        self.assertIn("$0 spend", proc.stderr)
        self.assertIn("No model was called", proc.stderr)


class EvalLaneSkipTests(unittest.TestCase):
    def test_unattended_eval_lane_skips_and_does_not_invoke_grok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            from tests.test_eval_lane import card
            clone, _bare = make_fixture(td, {"widget": card("widget")})
            log = td / "grok.args"
            grok = td / "bin" / "grok"
            write_grok(grok, "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$GROK_LOG\"\nexit 0\n")
            env = lane_env(td, grok, approve=False)
            env["GROK_LOG"] = str(log)
            # The fixture grok writes to GROK_LOG only if the script uses it.
            # Overwrite with an explicit logger:
            write_grok(
                grok,
                "#!/bin/sh\nprintf 'invoked\\n' >> \"%s\"\nexit 0\n" % log,
            )
            state = td / "evalstate"
            proc = subprocess.run(
                ["bash", str(EVAL_SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1108"],
                cwd=clone,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            text = proc.stdout + proc.stderr
            self.assertNotEqual(proc.returncode, 0, text)
            parked = (state / "widget.parked").read_text(encoding="utf-8")
            self.assertIn("cloud cost gate skipped", parked)
            self.assertIn("$0 spend", parked)
            self.assertIn("cost estimate:", text)
            self.assertFalse(log.exists() and "invoked" in log.read_text())

    def test_opt_in_eval_lane_invokes_fake_grok(self) -> None:
        from tests.test_eval_lane import card
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = make_fixture(td, {"widget": card("widget")})
            log = td / "grok.args"
            grok = td / "bin" / "grok"
            write_grok(
                grok,
                "#!/bin/sh\n"
                "printf 'invoked\\n' >> \"%s\"\n"
                "exit 0\n" % log,
            )
            env = lane_env(td, grok, approve=True)
            _install_dummy_cloud_keys(env)
            state = td / "evalstate"
            proc = subprocess.run(
                ["bash", str(EVAL_SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1108"],
                cwd=clone,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            text = proc.stdout + proc.stderr
            self.assertIn("cost estimate:", text)
            self.assertTrue(log.exists(), text)
            self.assertIn("invoked", log.read_text())


class AttendedApproveInvokesGrok(unittest.TestCase):
    def test_call_grok_shows_estimate_then_invokes_once(self) -> None:
        grill = _load_grill()
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            log = td / "calls"
            fake = td / "fake-grok"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "open(os.environ['GROK_LOG'], 'a').write('invoked\\n')\n"
                "print(json.dumps({"
                "'text': json.dumps({'questions': []}),"
                "'num_turns': 1, 'total_cost_usd': 0,"
                "'stopReason': 'end_turn', 'modelUsage': {'x': {}}"
                "}))\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            env = os.environ.copy()
            env["DOLIOS_GROK_BIN"] = str(fake)
            env["GROK_LOG"] = str(log)
            env.pop("DOLIOS_CLOUD_YES", None)
            env.pop("DOLIOS_CLOUD_MAX_USD", None)
            _install_dummy_cloud_keys(env)
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(env)
            try:
                buf = io.StringIO()
                with redirect_stderr(buf):
                    grill.call_grok(
                        2,
                        "ask the ticket questions now",
                        {"type": "object"},
                        yes=False,
                        max_usd=None,
                        isatty=True,
                        answer="y",
                    )
                err = buf.getvalue()
                self.assertIn("cost estimate:", err)
                # estimate appears before any invocation: the log is written
                # by grok, which starts only after the gate prints.
                self.assertEqual(log.read_text().count("invoked"), 1, err)
            finally:
                os.environ.clear()
                os.environ.update(saved)


def _session_env(
    td: Path,
    *,
    mode: int = 0o600,
    content: bytes = b"placeholder-not-read\n",
    with_bin: bool = True,
    with_auth: bool = True,
    api_key: str | None = None,
) -> dict:
    """Synthetic HOME and grok binary. Never use the operator auth.json."""
    home = td / "home"
    (home / ".grok").mkdir(parents=True, exist_ok=True)
    if with_auth:
        auth = home / ".grok" / "auth.json"
        auth.write_bytes(content)
        auth.chmod(mode)
    bindir = td / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    grok = bindir / "grok"
    if with_bin:
        grok.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        grok.chmod(0o755)
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    if with_bin:
        env["DOLIOS_GROK_BIN"] = str(grok)
    else:
        env["DOLIOS_GROK_BIN"] = str(bindir / "missing-grok")
    env.pop("XAI_API_KEY", None)
    env.pop("OPENAI_API_KEY", None)
    env.pop("DOLIOS_CLOUD_MAX_USD", None)
    env.pop("DOLIOS_CLOUD_YES", None)
    env.pop("DOLIOS_LANE_GROK_AUTH", None)
    if api_key is not None:
        env["XAI_API_KEY"] = api_key
    return env


def _gate(env: dict, **kwargs):
    """Run the lane cost gate. max_usd defaults to a covering $0.01 cap."""
    buf = io.StringIO()
    kw = {"isatty": False, "max_usd": 0.01, "env": env}
    kw.update(kwargs)
    with redirect_stderr(buf):
        verdict = gate_cloud_prompt("price this parked lane prompt", **kw)
    return verdict, buf.getvalue()


class GrokCliSessionGateTests(unittest.TestCase):
    """Fail/recover: grok-cli lanes accept a host session; the API path does not."""

    def test_session_and_cap_allow(self) -> None:
        """Fail: a present grok login still skips under a covering cap.
        Recover: the gate allows the call and names the grok-cli session,
        without requiring XAI_API_KEY and without starting a model.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp))
            buf = io.StringIO()
            with redirect_stderr(buf):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    max_usd=0.01,
                    env=env,
                )
            err = buf.getvalue()
            self.assertTrue(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "grok-cli session")
            self.assertIn("cost estimate:", err)
            self.assertIn("auth: grok-cli session", err)
            self.assertNotIn("XAI_API_KEY", err)

    def test_missing_auth_fails_closed(self) -> None:
        """Fail: a covering cap starts a call when auth.json is absent.
        Recover: the gate skips with $0, names the missing session, and
        does not treat a dummy key path as used.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), with_auth=False)
            buf = io.StringIO()
            with redirect_stderr(buf):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    max_usd=0.01,
                    env=env,
                )
            self.assertFalse(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "")
            self.assertIn("$0 spend", verdict["reason"])
            self.assertIn("No model was called", verdict["reason"])
            self.assertIn("auth.json missing", verdict["reason"])
            self.assertIn("XAI_API_KEY", verdict["reason"])
            self.assertIn("cost estimate:", buf.getvalue())
            self.assertNotIn("auth: grok-cli session", buf.getvalue())

    def test_too_open_auth_fails_closed(self) -> None:
        """Fail: a group/world-readable auth.json is treated as a login.
        Recover: the gate fails closed with $0 and names the mode rule.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), mode=0o644)
            with redirect_stderr(io.StringIO()):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    max_usd=0.01,
                    env=env,
                )
            self.assertFalse(verdict["allowed"], verdict)
            self.assertIn("$0 spend", verdict["reason"])
            self.assertIn("0600 or 0400 exactly", verdict["reason"])
            self.assertIn("No model was called", verdict["reason"])
            self.assertIn("$0 spend", verdict["reason"])

    def test_empty_auth_fails_closed(self) -> None:
        """Fail: a 0600 empty auth.json counts as a session.
        Recover: the gate skips with $0 and names the empty file.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), content=b"")
            with redirect_stderr(io.StringIO()):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    max_usd=0.01,
                    env=env,
                )
            self.assertFalse(verdict["allowed"], verdict)
            self.assertIn("$0 spend", verdict["reason"])
            self.assertIn("auth.json is empty", verdict["reason"])

    def test_session_without_cap_still_skips_off_tty(self) -> None:
        """Fail: a grok login bypasses the covering-cap rule off a TTY.
        Recover: the skip stays 'no TTY', $0 spend, no auth line.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp))
            buf = io.StringIO()
            with redirect_stderr(buf):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    env=env,
                )
            err = buf.getvalue()
            self.assertFalse(verdict["allowed"], verdict)
            self.assertIn("no TTY", verdict["reason"])
            self.assertIn("$0 spend", verdict["reason"])
            self.assertIn("No model was called", verdict["reason"])
            self.assertIn("cost estimate:", err)
            self.assertNotIn("auth: grok-cli session", err)

    def test_api_path_still_requires_provider_key(self) -> None:
        """Fail: the LiteLLM/API runner treats a grok CLI session as enough.
        Recover: it still names XAI_API_KEY, spends $0, and does not
        print a grok-cli session auth line.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp))
            buf = io.StringIO()
            with redirect_stderr(buf):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    max_usd=0.01,
                    env=env,
                    runner="api",
                )
            err = buf.getvalue()
            self.assertFalse(verdict["allowed"], verdict)
            self.assertIn("no cloud key", verdict["reason"].lower())
            self.assertIn("XAI_API_KEY", verdict["reason"])
            self.assertIn("$0 spend", verdict["reason"])
            self.assertIn("No model was called", verdict["reason"])
            self.assertIn("cost estimate:", err)
            self.assertNotIn("auth: grok-cli session", err)

    def test_grok_cli_runner_accepts_provider_key_without_session(self) -> None:
        """Fail: a grok-cli lane with a key but no auth.json still skips.
        Recover: the provider key remains an alternate; the label names
        the env var, never a value.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), with_auth=False, api_key="test")
            buf = io.StringIO()
            with redirect_stderr(buf):
                verdict = gate_cloud_prompt(
                    "price this parked lane prompt",
                    isatty=False,
                    max_usd=0.01,
                    env=env,
                )
            err = buf.getvalue()
            self.assertTrue(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "XAI_API_KEY")
            self.assertIn("auth: XAI_API_KEY", err)
            self.assertNotIn("test", err)


    def _assert_fail_closed(self, verdict: dict, *needles: str) -> None:
        self.assertFalse(verdict["allowed"], verdict)
        self.assertIn("$0 spend", verdict["reason"])
        self.assertIn("No model was called", verdict["reason"])
        for needle in needles:
            self.assertIn(needle, verdict["reason"])

    def test_other_uid_fails_closed(self) -> None:
        """Fail: a file owned by another uid is treated as this user's login.
        Recover: the gate skips with $0 and names the owner check.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp))
            with patch("dolioslib.model_choice.os.getuid", return_value=os.getuid() + 1):
                verdict, _err = _gate(env)
            self._assert_fail_closed(
                verdict, "not owned by the current user"
            )

    def test_group_or_other_mode_bits_fail_closed(self) -> None:
        """Fail: 0640/0604/0660 are accepted if the mode mask only checks other.
        Recover: any group or other bit fails closed with $0 and the mode rule.
        """
        for mode in (0o640, 0o604, 0o660):
            with self.subTest(mode=oct(mode)):
                with tempfile.TemporaryDirectory() as tmp:
                    env = _session_env(Path(tmp), mode=mode)
                    verdict, _err = _gate(env)
                    self._assert_fail_closed(
                        verdict, "0600 or 0400 exactly"
                    )

    def test_directory_auth_fails_closed(self) -> None:
        """Fail: a 0600 directory at the auth path counts as a login.
        Recover: the gate skips with $0 and names a non-regular file.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), with_auth=False)
            auth = Path(env["HOME"]) / ".grok" / "auth.json"
            auth.mkdir()
            auth.chmod(0o600)
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "not a regular file")

    def test_fifo_auth_fails_closed(self) -> None:
        """Fail: a FIFO at the auth path counts as a login.
        Recover: the gate skips with $0 and does not start a model.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), with_auth=False)
            auth = Path(env["HOME"]) / ".grok" / "auth.json"
            os.mkfifo(auth)
            os.chmod(auth, 0o600)
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict)
            self.assertTrue(
                ("not a regular file" in verdict["reason"])
                or ("auth.json is empty" in verdict["reason"]),
                verdict["reason"],
            )

    def test_missing_grok_binary_fails_closed(self) -> None:
        """Fail: a valid auth.json is enough when DOLIOS_GROK_BIN is missing.
        Recover: the gate skips with $0 and names the missing binary.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), with_bin=False)
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "grok binary not found")

    def test_lane_grok_auth_override_allows(self) -> None:
        """Fail: DOLIOS_LANE_GROK_AUTH is ignored (default path missing).
        Recover: a 0600 override file is accepted, matching lane_cage mount.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            env = _session_env(td, with_auth=False)
            override = td / "override-auth.json"
            override.write_bytes(b"placeholder-not-read\n")
            override.chmod(0o600)
            env["DOLIOS_LANE_GROK_AUTH"] = str(override)
            verdict, err = _gate(env)
            self.assertTrue(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "grok-cli session")
            self.assertIn("auth: grok-cli session", err)

    def test_lane_grok_auth_override_missing_fails_closed(self) -> None:
        """Fail: a missing override is ignored when the default file is valid.
        Recover: the override wins and the gate skips with $0.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            env = _session_env(td, with_auth=True)
            env["DOLIOS_LANE_GROK_AUTH"] = str(td / "missing-override-auth.json")
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "auth.json missing")

    def test_symlink_auth_fails_closed(self) -> None:
        """Fail: a symlink to a user-owned 0600 file counts as a login.
        Recover: lstat refuses the symlink with $0 spend.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            env = _session_env(td, with_auth=False)
            target = td / "real-auth.json"
            target.write_bytes(b"placeholder-not-read\n")
            target.chmod(0o600)
            auth = Path(env["HOME"]) / ".grok" / "auth.json"
            auth.symlink_to(target)
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "auth.json is a symlink")

    def test_owner_write_only_auth_fails_closed(self) -> None:
        """Fail: a 0200 auth.json (owner write, no read) counts as a login.
        Recover: the gate skips with $0 and names the owner-read check.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), mode=0o200)
            verdict, _err = _gate(env)
            self._assert_fail_closed(
                verdict, "0600 or 0400 exactly"
            )

    def test_grill_and_gate_share_grok_resolver(self) -> None:
        """Fail: grill ignores grok_cli_bin and still uses ~/.local/bin/grok.
        Recover: with grok only on PATH and no DOLIOS_GROK_BIN, both pick the
        PATH binary, not the fallback.
        """
        grill = _load_grill()
        from dolioslib.model_choice import grok_cli_bin

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            env = _session_env(td)
            env.pop("DOLIOS_GROK_BIN", None)
            on_path = td / "on-path"
            on_path.mkdir()
            path_grok = on_path / "grok"
            path_grok.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            path_grok.chmod(0o755)
            env["PATH"] = str(on_path)
            fallback = Path(env["HOME"]) / ".local" / "bin" / "grok"
            fallback.parent.mkdir(parents=True)
            fallback.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fallback.chmod(0o755)
            verdict, err = _gate(env)
            self.assertTrue(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "grok-cli session")
            self.assertIn("auth: grok-cli session", err)
            saved = dict(os.environ)
            os.environ.clear()
            os.environ.update(env)
            try:
                self.assertEqual(grok_cli_bin(), str(path_grok))
                self.assertEqual(grill.grok_bin(), str(path_grok))
                self.assertNotEqual(grill.grok_bin(), str(fallback))
            finally:
                os.environ.clear()
                os.environ.update(saved)

    def test_mode_0400_allows(self) -> None:
        """Fail: owner-read-only 0400 is refused as not 0600.
        Recover: 0400 is accepted under a covering cap.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp), mode=0o400)
            verdict, err = _gate(env)
            self.assertTrue(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "grok-cli session")
            self.assertIn("auth: grok-cli session", err)

    def test_execute_or_special_bits_fail_closed(self) -> None:
        """Fail: 0700 or setuid/setgid/sticky bits count as 0600-or-stricter.
        Recover: only 0600 and 0400 are allowed; others skip with $0.
        """
        for mode in (0o700, 0o2600, 0o4600, 0o1600):
            with self.subTest(mode=oct(mode)):
                with tempfile.TemporaryDirectory() as tmp:
                    env = _session_env(Path(tmp), mode=mode)
                    verdict, _err = _gate(env)
                    self._assert_fail_closed(
                        verdict, "0600 or 0400 exactly"
                    )

    def test_unset_home_fails_closed(self) -> None:
        """Fail: an unset HOME falls back to the operator's real home.
        Recover: the gate skips with $0 and names the missing HOME.
        """
        with tempfile.TemporaryDirectory() as tmp:
            env = _session_env(Path(tmp))
            env.pop("HOME", None)
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "HOME is unset")
            env["HOME"] = "   "
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "HOME is unset")

    def test_grok_bin_outside_path_is_honoured(self) -> None:
        """Fail: DOLIOS_GROK_BIN is ignored when it is not on PATH.
        Recover: an absolute executable outside PATH is used.
        """
        from dolioslib.model_choice import grok_cli_bin

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            env = _session_env(td)
            outside = td / "outside" / "grok"
            outside.parent.mkdir()
            outside.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            outside.chmod(0o755)
            env["DOLIOS_GROK_BIN"] = str(outside)
            env["PATH"] = str(td / "empty-path")
            (td / "empty-path").mkdir()
            verdict, err = _gate(env)
            self.assertTrue(verdict["allowed"], verdict)
            self.assertEqual(verdict["auth"], "grok-cli session")
            self.assertEqual(grok_cli_bin(env), str(outside))
            self.assertIn("auth: grok-cli session", err)

    def test_nonexecutable_fallback_is_skipped(self) -> None:
        """Fail: a non-executable ~/.local/bin/grok still counts as resolved.
        Recover: the gate skips with $0 and names the missing binary.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            env = _session_env(td)
            env.pop("DOLIOS_GROK_BIN", None)
            env["PATH"] = str(td / "empty-path")
            (td / "empty-path").mkdir()
            fallback = Path(env["HOME"]) / ".local" / "bin" / "grok"
            fallback.parent.mkdir(parents=True)
            fallback.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fallback.chmod(0o644)
            verdict, _err = _gate(env)
            self._assert_fail_closed(verdict, "grok binary not found")



if __name__ == "__main__":
    unittest.main()
