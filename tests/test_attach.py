"""dolioslib.attach: one harness-parameterised Attach vs. the pre-refactor clones (T-0121).

``EXPECTED`` was captured from ``scripts/dolios_attach_usable_{196,202,220,221}.py``
at commit de0da83 (before they became shims) by driving each
``open_enterable_<x>_session`` offline: missing binary, no local engine, and
terminal-cannot-start with ``spawn_terminal_opencode`` stubbed. These values are
the contract the shared body must keep -- do not regenerate them from the new
code.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib import _legacy, attach, registry  # noqa: E402

BASE = "http://127.0.0.1:1919/v1"
NEXT_UP = "Launch env or ./dolios up"


def _alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


def _running(pid: int) -> bool:
    """True when the pid is running or sleeping, not a zombie and not gone."""
    try:
        text = Path("/proc/%s/status" % int(pid)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        if line.startswith("State:"):
            parts = line.split()
            return len(parts) >= 2 and parts[1] in ("R", "S", "D")
    return False


def _wait_dead(pid: int, timeout: float = 1.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.02)
    return False


def _sure_kill(pid: int) -> None:
    if not _alive(pid):
        return
    try:
        os.killpg(int(pid), signal.SIGKILL)
    except OSError:
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass


def _child_pids() -> set[int]:
    found = set()
    me = os.getpid()
    proc = Path("/proc")
    try:
        names = list(proc.iterdir())
    except OSError:
        return found
    for entry in names:
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if line.startswith("PPid:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) == me:
                    found.add(int(entry.name))
                break
    return found

# harness id -> pre-refactor observations (verbatim).
EXPECTED = {
    "hermes": {
        "script": "dolios_attach_usable_196",
        "session_id": "hermes",
        "which_bin_calls": [["hermes", "hermes-agent"]],
        "SESSION_FILE": "hermes-session-reach",
        "TERMINAL_PID_FILE": "hermes-terminal.pid",
        "ATTACH_BASE_FILE": "hermes-attach-base",
        "SESSION_REACH_OK": "terminal \u00b7 Hermes \u00b7 models \u00b7 smoke",
        "NEXT_INSTALL": "curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash",
        "stub_default": "./dolios start hermes",
        "missing": {"copy": "./dolios start hermes", "error": "hermes missing", "id": "hermes", "live": "FAIL", "next_step": "curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash", "ok": False, "session_reach": "FAIL", "usable": False},
        "log_name": "sidecar-hermes.log",
        "no_start_error": "Hermes terminal cannot start (captured)",
    },
    "grok": {
        "script": "dolios_attach_usable_202",
        "session_id": "grok",
        "which_bin_calls": [["grok"]],
        "SESSION_FILE": "grok-session-reach",
        "TERMINAL_PID_FILE": "grok-terminal.pid",
        "ATTACH_BASE_FILE": "grok-attach-base",
        "SESSION_REACH_OK": "terminal \u00b7 Grok \u00b7 models \u00b7 smoke",
        "NEXT_INSTALL": None,
        "stub_default": "./dolios start grok",
        "missing": {"copy": "./dolios start grok", "error": "grok missing", "id": "grok", "live": "FAIL", "ok": False, "session_reach": "FAIL", "usable": False},
        "log_name": "sidecar-grok.log",
        "no_start_error": "Grok terminal cannot start (captured)",
    },
    "codex": {
        "script": "dolios_attach_usable_220",
        "session_id": "codex",
        "which_bin_calls": [["codex"]],
        "SESSION_FILE": "codex-session-reach",
        "TERMINAL_PID_FILE": "codex-terminal.pid",
        "ATTACH_BASE_FILE": "codex-attach-base",
        "SESSION_REACH_OK": "terminal \u00b7 Codex \u00b7 models \u00b7 smoke",
        "NEXT_INSTALL": "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
        "stub_default": "./dolios start codex",
        "missing": {"copy": "./dolios start codex", "error": "codex missing", "id": "codex", "live": "FAIL", "next_step": "curl -fsSL https://chatgpt.com/codex/install.sh | sh", "ok": False, "session_reach": "FAIL", "usable": False},
        "log_name": "sidecar-codex.log",
        "no_start_error": "Codex terminal cannot start (captured)",
    },
    "claude-code": {
        "script": "dolios_attach_usable_221",
        "session_id": "claude",
        "which_bin_calls": [["claude"]],
        "SESSION_FILE": "claude-session-reach",
        "TERMINAL_PID_FILE": "claude-terminal.pid",
        "ATTACH_BASE_FILE": "claude-attach-base",
        "SESSION_REACH_OK": "terminal \u00b7 Claude \u00b7 models \u00b7 smoke",
        "NEXT_INSTALL": "curl -fsSL https://claude.ai/install.sh | bash",
        "stub_default": "./dolios start claude",
        "missing": {"copy": "./dolios start claude", "error": "claude missing", "id": "claude", "live": "FAIL", "next_step": "curl -fsSL https://claude.ai/install.sh | bash", "ok": False, "session_reach": "FAIL", "usable": False},
        "log_name": "sidecar-claude.log",
        "no_start_error": "Claude terminal cannot start (captured)",
    },
}
# Same for every harness (captured identical four times).
NO_ENGINE = {"copy": "FAIL attach -- no local engine \u00b7 Launch env or ./dolios up", "detect_status": "missing", "engine": "none", "error": "no local engine", "next_step": NEXT_UP}
ENV_ADDED = {"LOCAL_OPENAI_BASE_URL": BASE, "OPENAI_API_KEY": "local", "OPENAI_BASE_URL": BASE, "DOLIOS_ATTACH_MODE": "bare"}
SPAWN_CWD_IS_ROOT = True


def _deps(state):
    return dict(
        ROOT=ROOT, STATE=state, inspect_models=lambda b: [],
        record_sidecar_pid=lambda *a: None, record_last_verb=lambda *a: None,
        pid_alive=lambda p: False,
    )


def _load_shim(script):
    spec = importlib.util.spec_from_file_location("shim_" + script, ROOT / "scripts" / (script + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ("DOLIOS_STATE_DIR", "LOCAL_OPENAI_BASE_URL", "OPENAI_API_KEY", "PATH")}
        self.tmp = Path(tempfile.mkdtemp(prefix="dolioslib-attach-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / "state"
        self.state.mkdir()
        os.environ["DOLIOS_STATE_DIR"] = str(self.state)
        os.environ.pop("LOCAL_OPENAI_BASE_URL", None)
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ["PATH"] = str(self.tmp / "empty-bin")  # no oc / axon / harness binaries

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class ProfileTests(unittest.TestCase):
    def test_registry_has_the_captured_profiles_plus_opencode(self):
        self.assertEqual(sorted(registry.attach_harness_ids(ROOT)), sorted([*EXPECTED, "opencode"]))

    def test_profile_matches_pre_refactor_constants(self):
        for hid, exp in EXPECTED.items():
            prof = attach.profile(hid, ROOT)
            self.assertIsNotNone(prof, hid)
            self.assertEqual(prof["session_id"], exp["session_id"], hid)
            self.assertEqual(prof["script"], exp["script"], hid)
            self.assertEqual(list(prof["binaries"]), exp["which_bin_calls"][0], hid)
            self.assertEqual(prof["session_file"], exp["SESSION_FILE"], hid)
            self.assertEqual(prof["terminal_pid_file"], exp["TERMINAL_PID_FILE"], hid)
            self.assertEqual(prof["attach_base_file"], exp["ATTACH_BASE_FILE"], hid)
            self.assertEqual(prof["session_reach_ok"], exp["SESSION_REACH_OK"], hid)
            self.assertEqual(prof["next_install"], exp["NEXT_INSTALL"], hid)
            self.assertEqual(prof["stub_line"], exp["stub_default"], hid)
            self.assertEqual(prof["log_file"], exp["log_name"], hid)

    def test_profile_accepts_session_id_alias(self):
        self.assertEqual(attach.profile("claude", ROOT)["id"], "claude-code")
        self.assertIsNone(attach.profile("gemini", ROOT))
        with self.assertRaises(KeyError):
            attach.prepare("gemini", root_dir=ROOT)

    def test_codex_fallback_is_in_registry_not_code(self):
        self.assertEqual(list(attach.profile("codex", ROOT)["bin_fallbacks"]), ["~/.local/bin/codex"])
        self.assertEqual(attach.profile("hermes", ROOT)["bin_fallbacks"], ())

    def test_shim_modules_expose_board_names_and_constants(self):
        for hid, exp in EXPECTED.items():
            mod = _load_shim(exp["script"])
            self.assertTrue(hasattr(mod, "open_enterable_%s_session" % exp["session_id"]), hid)
            self.assertTrue(callable(mod.live_session_reach), hid)
            self.assertEqual(mod.SESSION_FILE, exp["SESSION_FILE"])
            self.assertEqual(mod.SESSION_REACH_OK, exp["SESSION_REACH_OK"])
            if exp["NEXT_INSTALL"]:
                self.assertEqual(mod.NEXT_INSTALL, exp["NEXT_INSTALL"])
            lines = (ROOT / "scripts" / (exp["script"] + ".py")).read_text().splitlines()
            self.assertLessEqual(len(lines), 45, "%s shim grew past a thin shim" % exp["script"])


class PrepareTests(_Tmp):
    def test_prepare_env_keys_and_binary_match_pre_refactor(self):
        for hid, exp in EXPECTED.items():
            plan = attach.prepare(hid, env={}, base=BASE, state=self.state, root_dir=ROOT)
            self.assertTrue(plan.ok, hid)
            self.assertEqual(plan.env, ENV_ADDED, hid)
            self.assertEqual(list(plan.binaries), exp["which_bin_calls"][0], hid)
            self.assertEqual(plan.hid, exp["session_id"])
            self.assertEqual(plan.log_file, str(self.state / exp["log_name"]))
            self.assertEqual(plan.session_reach_ok, exp["SESSION_REACH_OK"])
            self.assertEqual(plan.mode, "bare")
            self.assertEqual(plan.lane, "local")
            self.assertIsNone(plan.brief)  # no attach-agents.md until 208 --prepare ran
            self.assertFalse(list(self.state.iterdir()), "prepare must not write")

    def test_prepare_brief_is_attach_agents_when_present(self):
        agents = self.state / attach.AGENTS_FILE
        agents.write_text("# brief\n")
        plan = attach.prepare("grok", env={}, base=BASE, state=self.state, root_dir=ROOT)
        self.assertEqual(plan.brief, str(agents))
        self.assertEqual(plan.env["DOLIOS_ATTACH_AGENTS"], str(agents))

    def test_prepare_does_not_override_parent_api_key(self):
        plan = attach.prepare("codex", env={"OPENAI_API_KEY": "keep"}, base=BASE, state=self.state, root_dir=ROOT)
        self.assertNotIn("OPENAI_API_KEY", plan.env)

    def test_prepare_rejects_cloud_lane_and_unprepared_mode(self):
        p = attach.prepare("grok", lane="cloud", state=self.state, root_dir=ROOT)
        self.assertFalse(p.ok)
        self.assertIn("gab", p.next_step)
        p = attach.prepare("grok", mode="orchestration", state=self.state, root_dir=ROOT)
        self.assertFalse(p.ok)
        self.assertIn("--prepare grok orchestration", p.next_step)
        p = attach.prepare("grok", mode="quantum", state=self.state, root_dir=ROOT)
        self.assertFalse(p.ok)
        self.assertIn("unknown mode", p.error)
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(attach.run(p), 1)

    def test_as_dict_is_json_shaped(self):
        d = attach.prepare("hermes", env={}, base=BASE, state=self.state, root_dir=ROOT).as_dict()
        self.assertIsInstance(d["binaries"], list)
        self.assertEqual(d["harness"], "hermes")


class OpenSessionTests(_Tmp):
    def test_missing_binary_dict_is_verbatim(self):
        for hid, exp in EXPECTED.items():
            calls = []

            def which(*names):
                calls.append(list(names))
                return ""

            out = attach.open_session(hid, which_bin=which, live_openai_base=lambda: ("", {}), root_dir=ROOT, **_deps(self.state))
            self.assertEqual(out, exp["missing"], hid)
            self.assertEqual(calls, exp["which_bin_calls"], hid)

    def test_no_engine_dict_is_verbatim(self):
        for hid, exp in EXPECTED.items():
            out = attach.open_session(
                hid, which_bin=lambda *a: "/tmp/fake-" + hid,
                live_openai_base=lambda: ("", {"engine": "none", "status": "missing"}),
                root_dir=ROOT, **_deps(self.state),
            )
            self.assertEqual({k: out[k] for k in NO_ENGINE}, NO_ENGINE, hid)
            self.assertEqual(out["id"], exp["session_id"])
            self.assertFalse(out["ok"])
            self.assertFalse(out["usable"])
            self.assertEqual(out["session_reach"], "FAIL")

    def test_spawn_env_bin_log_and_no_start_dict_are_verbatim(self):
        term = _legacy.enterable_helpers(ROOT)
        real_spawn = term.spawn_terminal_opencode
        try:
            for hid, exp in EXPECTED.items():
                captured = {}

                def fake_spawn(bin_path, cwd, env, log, pid_alive):
                    captured.update(bin=bin_path, cwd=cwd, env=dict(env), log=str(log))
                    return False, 0, "OpenCode terminal cannot start (captured)"

                term.spawn_terminal_opencode = fake_spawn
                before = dict(os.environ)
                out = attach.open_session(
                    hid, which_bin=lambda *a: "/tmp/fake-" + hid,
                    live_openai_base=lambda: (BASE, {"engine": "freetoken", "status": "ready"}),
                    root_dir=ROOT, **_deps(self.state),
                )
                self.assertEqual(captured["bin"], "/tmp/fake-" + hid, hid)
                self.assertEqual(captured["cwd"], str(ROOT), hid)
                self.assertEqual(captured["log"], str(self.state / exp["log_name"]), hid)
                added = {k: v for k, v in captured["env"].items() if before.get(k) != v}
                self.assertEqual(added, ENV_ADDED, hid)
                self.assertEqual(out["error"], exp["no_start_error"], hid)
                self.assertEqual(out["copy"], "FAIL open session -- " + exp["no_start_error"], hid)
                self.assertEqual(out["log"], str(self.state / exp["log_name"]))
                self.assertEqual(out["base_url"], BASE)
                self.assertEqual(out["next_step"], NEXT_UP)
                self.assertEqual(out["pid"], "")
                self.assertFalse(out["ok"])
        finally:
            term.spawn_terminal_opencode = real_spawn

    def test_live_session_reach_clears_when_pid_dead(self):
        attach.write_session_reach("codex", self.state, EXPECTED["codex"]["SESSION_REACH_OK"])
        attach.write_terminal_pid("codex", self.state, 4242)
        self.assertEqual(attach.live_session_reach("codex", self.state, lambda p: True), EXPECTED["codex"]["SESSION_REACH_OK"])
        self.assertEqual(attach.live_session_reach("codex", self.state, lambda p: False), "")
        self.assertFalse((self.state / "codex-session-reach").exists())
        self.assertFalse((self.state / "codex-terminal.pid").exists())

    def test_failed_terminal_reaps_open_session_child(self):
        """A4/A3 on the four-harness path: a child left by a failed terminal is reaped."""
        proc = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(proc.wait, 2)
        self.addCleanup(_sure_kill, proc.pid)
        term = _legacy.enterable_helpers(ROOT)
        real_spawn = term.spawn_terminal_opencode
        try:
            def fake_spawn(bin_path, cwd, env, log, pid_alive):
                return False, proc.pid, "terminal cannot start"

            term.spawn_terminal_opencode = fake_spawn
            out = attach.open_session(
                "codex",
                which_bin=lambda *a: "/bin/sleep",
                live_openai_base=lambda: (BASE, {"engine": "freetoken", "status": "ready"}),
                root_dir=ROOT,
                **_deps(self.state),
            )
            self.assertFalse(out["ok"])
            self.assertEqual(out["live"], "FAIL")
            self.assertTrue(_wait_dead(proc.pid), "spawned child still alive")
        finally:
            term.spawn_terminal_opencode = real_spawn

    def test_selftest_passes_for_every_harness(self):
        import contextlib
        import io

        for hid in EXPECTED:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = attach.selftest(hid, ROOT)
            self.assertEqual(rc, 0, buf.getvalue())
            self.assertTrue(buf.getvalue().startswith("PASS selftest \u00b7 Attach "), buf.getvalue())


class ProveCliTests(_Tmp):
    def test_prove_without_base_prints_fail_next(self):
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = attach.main("grok", ["--prove"])
        self.assertEqual(rc, 1)
        self.assertEqual(buf.getvalue(), "FAIL attach -- no live local endpoint \u00b7 Launch env or ./dolios up\n  equiv: ./dolios models\n")

    def test_usage_exit_2(self):
        import contextlib
        import io

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = attach.main("grok", ["--bogus"], prog="dolios_attach_usable_202.py")
        self.assertEqual(rc, 2)
        self.assertTrue(err.getvalue().startswith("usage: dolios_attach_usable_202.py --prove [BASE]"))


class OpenCodeEnterableTests(_Tmp):
    """OpenCode open path lives in attach.open_opencode_session (T-0124).

    urlopen is patched so the FreeToken probe does not touch a local server.
    """

    def setUp(self):
        super().setUp()
        import urllib.request

        self._url = urllib.request
        self.term = _legacy.enterable_helpers()
        self.prove = _legacy.attach_prove()
        self._spawn = self.term.spawn_terminal_opencode
        self._resolve = self.term.resolve_enterable_pid
        self._prove_fn = self.prove.prove_developer_usable
        self._urlopen = urllib.request.urlopen
        self.spawned = []
        urllib.request.urlopen = self._refuse_probe
        self.term.resolve_enterable_pid = lambda bin_path, candidate, pid_alive: int(candidate or 0)
        self.term.spawn_terminal_opencode = self._record_spawn
        self._spawn_result = (False, 0, "terminal cannot start")
        self.prove.prove_developer_usable = lambda base, inspect: (True, "stub-model", "")
        self.shim = _load_shim("dolios_enterable_162_b")

    def tearDown(self):
        self.term.spawn_terminal_opencode = self._spawn
        self.term.resolve_enterable_pid = self._resolve
        self.prove.prove_developer_usable = self._prove_fn
        self._url.urlopen = self._urlopen
        super().tearDown()

    def _refuse_probe(self, *args, **kwargs):
        raise OSError("local probe blocked in this test")

    def _record_spawn(self, bin_path, cwd, env, log, pid_alive):
        self.spawned.append({"bin": bin_path, "cwd": cwd, "env": dict(env), "log": str(log)})
        self.reach_at_spawn = (self.state / "opencode-session-reach").exists()
        self.base_at_spawn = (self.state / "opencode-attach-base").exists()
        return self._spawn_result

    def _deps(self, **over):
        tools = self.tmp / "tools.env"
        deps = dict(
            ROOT=ROOT,
            STATE=self.state,
            which_bin=lambda *names: str(self.tmp / "opencode"),
            live_openai_base=lambda: ("http://127.0.0.1:9/v1", {"engine": "stub", "status": "ready"}),
            inspect_models=lambda base: ["stub-model"],
            write_opencode_config=lambda base, models: (self.state / "opencode.json", "cfg-model"),
            load_tools_state=lambda: {},
            apply_skills_dir=lambda tst: (None, []),
            grok_home=lambda: self.tmp / "grok-home",
            TOOLS_ENV=str(tools),
            record_sidecar_pid=lambda *a: None,
            record_last_verb=lambda *a: None,
            pid_alive=lambda pid: True,
        )
        deps.update(over)
        return deps

    def _open(self, **over):
        return self.shim.open_enterable_opencode_session(**self._deps(**over))

    def test_missing_binary_fails_closed_and_does_not_spawn(self):
        out = self._open(which_bin=lambda *names: "")
        direct = attach.open_opencode_session(**self._deps(which_bin=lambda *names: ""))
        self.assertEqual(out, direct)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "opencode missing")
        self.assertEqual(out["session_reach"], "FAIL")
        self.assertEqual(self.spawned, [])
        board = _load_shim("dolios_enterable_162")
        via_board = board.open_enterable_opencode_session(**self._deps(which_bin=lambda *names: ""))
        self.assertEqual(via_board["error"], "opencode missing")
        armed = board.arm_launch_env_session({"ok": False, "live": "FAIL"}, lambda: {"ok": True})
        self.assertEqual(armed["session_reach"], "FAIL")
        self.assertFalse(armed["enterable"])

    def test_terminal_cannot_start_fails_closed(self):
        self._spawn_result = (False, 0, "terminal cannot start")
        # A file that was never created cannot prove the failure path cleared it.
        (self.state / "opencode-session-reach").write_text("stale\n", encoding="utf-8")
        (self.state / "opencode-attach-base").write_text("http://127.0.0.1:9/v1\n", encoding="utf-8")
        out = self._open()
        self.assertFalse(out["ok"])
        self.assertFalse(out["usable"])
        self.assertEqual(out["error"], "terminal cannot start")
        self.assertNotEqual(out["live"], "READY")
        self.assertFalse((self.state / "opencode-session-reach").exists())
        self.assertFalse((self.state / "opencode-attach-base").exists())
        self.assertEqual(len(self.spawned), 1)

    def _record_live_sleep(self):
        """A real process plus the start time launch now requires before reuse."""
        proc = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(proc.wait, 2)
        self.addCleanup(_sure_kill, proc.pid)
        start = self.term.proc_starttime(proc.pid)
        self.assertTrue(start, "sleep has no /proc start time")
        (self.state / "opencode-terminal.pid").write_text("%s\n" % proc.pid, encoding="utf-8")
        (self.state / "opencode-terminal.start").write_text(start + "\n", encoding="utf-8")
        return proc.pid

    def test_reuse_prove_does_not_spawn_when_the_base_matches(self):
        pid = self._record_live_sleep()
        (self.state / "opencode-attach-base").write_text("http://127.0.0.1:9/v1\n", encoding="utf-8")
        seen = []

        def prove(base, inspect):
            seen.append(base)
            return (True, "stub-model", "")

        self.prove.prove_developer_usable = prove
        out = self._open()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["pid"], pid)
        self.assertTrue(out["usable"])
        self.assertEqual(self.spawned, [])
        self.assertEqual(seen, ["http://127.0.0.1:9/v1"])

    def test_reuse_prove_failure_does_not_spawn(self):
        pid = self._record_live_sleep()
        (self.state / "opencode-attach-base").write_text("http://127.0.0.1:9/v1\n", encoding="utf-8")
        (self.state / "opencode-session-reach").write_text("stale\n", encoding="utf-8")
        self.prove.prove_developer_usable = lambda base, inspect: (False, "", "reuse smoke failed")
        out = self._open()
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "reuse smoke failed")
        self.assertEqual(out["session_reach"], "FAIL")
        self.assertEqual(self.spawned, [])
        self.assertFalse((self.state / "opencode-session-reach").exists())
        self.assertFalse((self.state / "opencode-attach-base").exists())
        self.assertTrue(_alive(pid), "reuse prove failure signalled the existing session")

    def test_no_engine_fails_closed_and_clears_the_session(self):
        (self.state / "opencode-session-reach").write_text("stale\n", encoding="utf-8")
        out = self._open(
            live_openai_base=lambda: ("", {"engine": "none", "status": "missing"})
        )
        self.assertFalse(out["ok"])
        self.assertIsNot(out.get("usable"), True)
        self.assertEqual(out["error"], "no local engine")
        self.assertIn("Launch env", out.get("next_step") or "")
        self.assertEqual(out["session_reach"], "FAIL")
        self.assertEqual(self.spawned, [])
        self.assertFalse((self.state / "opencode-session-reach").exists())

    def test_base_drift_clears_the_old_session_before_spawn(self):
        (self.state / "opencode-terminal.pid").write_text("4242\n", encoding="utf-8")
        (self.state / "opencode-attach-base").write_text(
            "http://127.0.0.1:11434/v1\n", encoding="utf-8"
        )
        (self.state / "opencode-session-reach").write_text("stale\n", encoding="utf-8")
        self._spawn_result = (True, 5151, "")
        out = self._open()
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(self.spawned), 1)
        self.assertFalse(self.reach_at_spawn)
        self.assertFalse(self.base_at_spawn)
        child = self.spawned[0]["env"]
        self.assertEqual(child["LOCAL_OPENAI_BASE_URL"], "http://127.0.0.1:9/v1")
        self.assertNotIn("11434", child["LOCAL_OPENAI_BASE_URL"])

    def test_attach_mode_reaches_the_child_env(self):
        (self.state / "attach-mode").write_text("orchestration\n", encoding="utf-8")
        self._spawn_result = (True, 4242, "")
        out = self._open()
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.spawned[0]["env"].get("DOLIOS_ATTACH_MODE"), "orchestration")

    def test_opencontext_env_reaches_the_child_when_oc_is_on_path(self):
        keys = ("OPENCONTEXT_BIN", "OPENCONTEXT_CONTEXTS_ROOT", "OPENCONTEXT_DB_PATH")
        saved = {key: os.environ.get(key) for key in keys}
        bindir = self.tmp / "bin"
        bindir.mkdir()
        oc = bindir / "oc"
        oc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        oc.chmod(0o755)
        try:
            for key in keys:
                os.environ.pop(key, None)
            os.environ["PATH"] = str(bindir)
            self._spawn_result = (True, 4242, "")
            out = self._open()
            self.assertTrue(out["ok"], out)
            child = self.spawned[0]["env"]
            self.assertEqual(child.get("OPENCONTEXT_BIN"), str(oc))
            self.assertTrue(child.get("OPENCONTEXT_CONTEXTS_ROOT"))
            self.assertTrue(child.get("OPENCONTEXT_DB_PATH"))
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_prove_failure_does_not_paint_ready(self):
        self._spawn_result = (True, 4242, "")
        self.prove.prove_developer_usable = lambda base, inspect: (False, "", "smoke failed")
        out = self._open()
        self.assertFalse(out["ok"])
        self.assertFalse(out["usable"])
        self.assertEqual(out["error"], "smoke failed")
        self.assertEqual(out["live"], "FAIL")
        self.assertNotEqual(out.get("session_reach"), self.prove.SESSION_REACH_USABLE)

    def test_tools_env_pin_does_not_override_the_probed_base(self):
        (self.tmp / "tools.env").write_text(
            "LOCAL_OPENAI_BASE_URL=http://127.0.0.1:11434/v1\n", encoding="utf-8"
        )
        self._spawn_result = (True, 4242, "")
        out = self._open()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["live"], "READY")
        self.assertTrue(out["usable"])
        child = self.spawned[0]["env"]
        self.assertEqual(child["LOCAL_OPENAI_BASE_URL"], "http://127.0.0.1:9/v1")
        self.assertEqual(child["OPENAI_BASE_URL"], "http://127.0.0.1:9/v1")
        self.assertEqual(child["OPENCODE_CONFIG"], str(self.state / "opencode.json"))
        self.assertNotIn("11434", child["LOCAL_OPENAI_BASE_URL"])

    def test_freetoken_probe_wins_over_the_injected_base(self):
        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        self._url.urlopen = lambda *args, **kwargs: _Resp()
        (self.tmp / "tools.env").write_text(
            "LOCAL_OPENAI_BASE_URL=http://127.0.0.1:11434/v1\n", encoding="utf-8"
        )
        self._spawn_result = (True, 4242, "")
        out = self._open()
        self.assertTrue(out["ok"], out)
        child = self.spawned[0]["env"]
        self.assertEqual(child["LOCAL_OPENAI_BASE_URL"], BASE)
        self.assertNotIn("11434", child["LOCAL_OPENAI_BASE_URL"])

    def _spawn_pid(self, pid: int, err: str = "terminal exited"):
        def spawn(bin_path, cwd, env, log, pid_alive):
            self.spawned.append({"bin": bin_path})
            return False, pid, err

        self.term.spawn_terminal_opencode = spawn

    def test_failed_terminal_reaps_the_spawned_child(self):
        """A3: skipping the reap leaves the spawned process running."""
        proc = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        self.addCleanup(proc.wait, 2)
        self.addCleanup(_sure_kill, proc.pid)
        self.assertTrue(_alive(proc.pid), "spawned child was not alive before the call")
        self._spawn_pid(proc.pid)
        out = self._open()
        self.assertFalse(out["ok"])
        self.assertEqual(out["live"], "FAIL")
        self.assertTrue(_wait_dead(proc.pid), "spawned child still alive")

    def test_failed_terminal_reaps_the_process_group(self):
        """A4: killing only the leader leaves the grandchildren running."""
        work = self.tmp / "grp"
        work.mkdir()
        script = work / "run.sh"
        script.write_text(
            "echo $$ > leader.pid\n"
            "/bin/sleep 60 &\n"
            "echo $! > c1.pid\n"
            "/bin/sleep 60 &\n"
            "echo $! > c2.pid\n"
            "wait\n",
            encoding="utf-8",
        )
        proc = subprocess.Popen(
            ["/bin/bash", str(script)],
            cwd=str(work),
            start_new_session=True,
        )
        self.addCleanup(proc.wait, 2)
        self.addCleanup(_sure_kill, proc.pid)
        def pid_ready(name: str) -> bool:
            path = work / name
            return path.is_file() and path.read_text(encoding="utf-8").strip().isdigit()

        deadline = time.monotonic() + 5
        while not all(pid_ready(n) for n in ("leader.pid", "c1.pid", "c2.pid")):
            if proc.poll() is not None:
                self.fail("leader exited before the children were recorded: %s" % proc.returncode)
            if time.monotonic() > deadline:
                self.fail("process group did not record its children")
            time.sleep(0.02)
        pids = [int((work / name).read_text(encoding="utf-8").strip()) for name in ("leader.pid", "c1.pid", "c2.pid")]
        for pid in pids:
            self.addCleanup(_sure_kill, pid)
            self.assertTrue(_running(pid), "pid %s was not running before the call" % pid)
        self._spawn_pid(proc.pid)
        out = self._open()
        self.assertFalse(out["ok"])
        self.assertEqual(out["live"], "FAIL")
        for pid in pids:
            self.assertTrue(_wait_dead(pid), "pid %s still alive" % pid)

    def _exit_7(self) -> subprocess.Popen:
        """Child exits 7. The caller must keep this Popen until the attach call returns.

        Dropping it lets Popen.__del__ waitpid the zombie, and the status is gone
        before attach can read it.
        """
        flag = self.tmp / "exited-7"
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('x'); raise SystemExit(7)",
                str(flag),
            ],
            start_new_session=True,
        )
        self.addCleanup(proc.wait, 2)
        self.addCleanup(_sure_kill, proc.pid)
        deadline = time.monotonic() + 5
        while not flag.is_file():
            if time.monotonic() > deadline:
                self.fail("child did not exit")
            time.sleep(0.01)
        self._spawn_pid(proc.pid)
        return proc

    def test_failed_terminal_exit_code_reaches_the_caller(self):
        """A5: a constant exit code hides the child's real status from the caller."""
        proc = self._exit_7()
        out = self._open()
        self.assertFalse(out["ok"])
        self.assertEqual(out.get("exit_code"), 7)
        proc.poll()

    def test_failed_terminal_exit_code_reaches_the_receipt(self):
        """A7: the receipt must record the same child status the caller sees."""
        proc = self._exit_7()
        out = self._open()
        self.assertFalse(out["ok"])
        proc.poll()
        receipt_path = self.state / "opencode-attach-receipt.json"
        self.assertTrue(receipt_path.is_file(), "receipt was not written")
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt.get("exit_code"), 7)
        self.assertEqual(receipt.get("live"), "FAIL")

    def test_missing_opencode_prints_install_hint_and_does_not_spawn(self):
        """A8 drops the printed hint. A10 drops the hint the caller receives, or spawns anyway."""
        import contextlib
        import io

        before = _child_pids()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = self._open(which_bin=lambda *names: "")
        self.assertFalse(out["ok"])
        self.assertEqual(out["live"], "FAIL")
        self.assertEqual(out["error"], "opencode missing")
        self.assertIn("install opencode", out.get("next_step") or "")
        self.assertIn("install opencode", buf.getvalue())
        self.assertEqual(self.spawned, [])
        self.assertEqual(_child_pids(), before)


if __name__ == "__main__":
    unittest.main()
