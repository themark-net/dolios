"""Pasta re-run for pregate when the caller cannot exec pasta.

How this fails: a shell with NoNewPrivs=1 skips the loopback tests, and
forcing the must-run flag in that same shell turns the skip into a failure
even though a user unit can run pasta. Recovery: the helper starts the
modules in a transient systemd-run --user unit with the must-run flag set,
and passes the pregate scratch variables with --setenv.

How the bus-down path fails: a missing user bus fails the whole check.
Recovery: the helper prints the fallback line and runs the modules without
the must-run flag, so a skip stays a skip.

How a broken pasta fails: inside the unit the must-run flag is set, so the
three loopback tests fail and the helper exits non-zero. The real-module
test is the operate-or-fail check for that path.

How the hidden-bwrap path fails: ubuntu-parity sets DOLIOS_TEST_HIDE_SANDBOX=1
and the helper used to drop that switch and force the must-run flag. The
loopback tests then fail instead of skipping the way the ubuntu shards skip.
Recovery: forward the switch, do not set the must-run flag, and require the
bwrap skip. A skip for pasta is still a failure. Where bwrap is on PATH and
the caller did not hide it, all three must pass and no skip is allowed.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "scripts" / "pregate_pasta_rerun.sh"
SUCCESS = (
    "pasta re-run: via systemd-run --user (caller has no_new_privs=1); "
    "DOLIOS_SANDBOX_MUST_RUN=1"
)
FALLBACK = "pasta re-run: systemd-run --user unavailable; keeping skip-with-reason behavior"
DIRECT = "pasta re-run: direct (caller has no_new_privs=0)"
GHA = "pasta re-run: GHA-runner conditions (bwrap hidden)"
LOOPBACK = (
    "test_fu_net_loopback_reaches_only_the_declared_port",
    "test_f1_f2_host_sockets_and_loopback_are_unreachable",
    "test_fu2_a_listener_inside_is_not_reachable_from_the_host",
)

STUB = """#!/usr/bin/env python3
import json, os, sys
log = os.environ["PREGATE_STUB_LOG"]
args = sys.argv[1:]
cmd = args[args.index("--") + 1:] if "--" in args else []
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"argv": args, "cmd": cmd}))
    handle.write("\\n")
if cmd == ["true"]:
    raise SystemExit(0 if os.environ.get("PREGATE_STUB_PROBE", "ok") == "ok" else 1)
if not cmd:
    raise SystemExit(2)
# systemd-run applies --setenv before exec. The module must see that env,
# not the caller's, or a dropped hide switch would still look forwarded.
env = os.environ.copy()
for arg in args:
    if arg.startswith("--setenv="):
        key, _, val = arg[len("--setenv="):].partition("=")
        env[key] = val
os.execvpe(cmd[0], cmd, env)
"""

FAIL_MODULE = """import unittest
class T(unittest.TestCase):
    def test_planned(self):
        self.fail("planned-pasta-failure")
"""

ALSO_MODULE = """import unittest
class T(unittest.TestCase):
    def test_also(self):
        self.assertEqual(1, 1)
"""

MARKER_MODULE = """import os, pathlib, unittest
class T(unittest.TestCase):
    def test_must_run_stays_unset(self):
        path = pathlib.Path(os.environ["PREGATE_PASTA_MARKER"])
        path.write_text(os.environ.get("DOLIOS_SANDBOX_MUST_RUN", ""), encoding="utf-8")
"""

ENV_MODULE = """import os, pathlib, unittest
class T(unittest.TestCase):
    def test_records_sandbox_env(self):
        path = pathlib.Path(os.environ["PREGATE_PASTA_MARKER"])
        hide = os.environ.get("DOLIOS_TEST_HIDE_SANDBOX")
        must = os.environ.get("DOLIOS_SANDBOX_MUST_RUN")
        path.write_text("hide=" + repr(hide) + "\\nmust=" + repr(must) + "\\n", encoding="utf-8")
"""


def _no_new_privs() -> str:
    text = Path("/proc/self/status").read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.startswith("NoNewPrivs:"):
            return line.split()[1]
    return "0"


def _unit_files() -> set[str]:
    root = Path.home() / ".config" / "systemd"
    if not root.is_dir():
        return set()
    found = set()
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            found.add(str(path.relative_to(root)))
    return found


def _invocations(log: Path) -> list[dict]:
    if not log.is_file():
        return []
    rows = []
    for line in log.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _assert_ok_line(test: unittest.TestCase, blob: str, name: str) -> None:
    """Unittest -v prints '... ok' on the test line, or on the docstring line under it."""
    lines = blob.splitlines()
    starts = [
        i for i, line in enumerate(lines)
        if line.startswith(name + " ") or line.startswith(name + "(")
    ]
    test.assertTrue(starts, f"{name} did not report a result\n" + "\n".join(lines[-30:]))
    window = "\n".join(lines[starts[0]:starts[0] + 6])
    test.assertIn("... ok", window, window)
    test.assertNotIn("... skipped", window)
    test.assertNotIn("... FAIL", window)
    test.assertNotIn("... ERROR", window)




def _skipped_for_bwrap(blob: str, name: str) -> bool:
    """True when this loopback test was skipped because bwrap is absent."""
    lines = blob.splitlines()
    starts = [i for i, line in enumerate(lines)
              if line.startswith(name + " ") or line.startswith(name + "(")]
    if not starts:
        return False
    window = "\n".join(lines[starts[0]:starts[0] + 6])
    return "... skipped" in window and "bwrap sandbox unavailable" in window

class PregatePastaRerunTest(unittest.TestCase):
    def _scratch(self, root: Path) -> Path:
        scratch = root / "scratch"
        for name in ("tmpdir", "apport", "state"):
            (scratch / name).mkdir(parents=True, exist_ok=True)
        os.chmod(scratch / "apport", 0o700)
        return scratch

    def _env(self, scratch: Path, **extra: str) -> dict[str, str]:
        env = os.environ.copy()
        for key in (
            "DOLIOS_SANDBOX_MUST_RUN",
            "DOLIOS_TEST_HIDE_SANDBOX",
            "PREGATE_FORCE_NNP",
            "PREGATE_STUB_LOG",
            "PREGATE_STUB_PROBE",
            "PREGATE_PASTA_MARKER",
        ):
            env.pop(key, None)
        env["TMPDIR"] = str(scratch / "tmpdir")
        env["APPORT_REPORT_DIR"] = str(scratch / "apport")
        env["DOLIOS_STATE_DIR"] = str(scratch / "state")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.update(extra)
        return env

    def _install_stub(self, root: Path) -> Path:
        bindir = root / "bin"
        bindir.mkdir()
        stub = bindir / "systemd-run"
        stub.write_text(STUB, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        return bindir

    def _project(self, root: Path) -> Path:
        project = root / "proj"
        tests = project / "tests"
        tests.mkdir(parents=True)
        (tests / "__init__.py").write_text("", encoding="utf-8")
        (tests / "test_planned_fail.py").write_text(FAIL_MODULE, encoding="utf-8")
        (tests / "test_also.py").write_text(ALSO_MODULE, encoding="utf-8")
        (tests / "test_marker.py").write_text(MARKER_MODULE, encoding="utf-8")
        (tests / "test_env_seen.py").write_text(ENV_MODULE, encoding="utf-8")
        return project

    def _run(self, cwd: Path, env: dict[str, str], *modules: str, timeout: int = 60):
        return subprocess.run(
            ["bash", str(HELPER), *modules],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def test_no_modules_is_a_quiet_continue(self) -> None:
        proc = self._run(ROOT, os.environ.copy())
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        self.assertIn("no pasta-dependent modules in the selection", proc.stdout)

    def test_user_unit_sets_must_run_and_returns_the_failure(self) -> None:
        """Fail: the helper skips systemd-run, or drops the unit's exit code.
        Recovery: the recorded argv carries the must-run flag and the module
        names, and a failing module exits non-zero."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-stub-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="ok",
                PREGATE_FORCE_NNP="1",
            )
            proc = self._run(
                project,
                env,
                "tests.test_planned_fail",
                "tests.test_also",
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, blob)
            self.assertIn("planned-pasta-failure", blob)
            self.assertIn(SUCCESS, proc.stdout)
            self.assertNotIn(FALLBACK, blob)
            rows = _invocations(log)
            self.assertGreaterEqual(len(rows), 2, rows)
            self.assertEqual(rows[0]["cmd"], ["true"])
            real = rows[-1]
            argv = real["argv"]
            self.assertEqual(real["cmd"][:4], ["python3", "-m", "unittest", "-v"])
            self.assertIn("tests.test_planned_fail", real["cmd"])
            self.assertIn("tests.test_also", real["cmd"])
            self.assertIn("--user", argv)
            self.assertIn("--pipe", argv)
            self.assertIn("--collect", argv)
            self.assertIn("--setenv=DOLIOS_SANDBOX_MUST_RUN=1", argv)
            self.assertIn(f"--working-directory={project}", argv)
            self.assertIn(f"--setenv=TMPDIR={scratch / 'tmpdir'}", argv)
            self.assertIn(f"--setenv=APPORT_REPORT_DIR={scratch / 'apport'}", argv)
            self.assertIn(f"--setenv=DOLIOS_STATE_DIR={scratch / 'state'}", argv)
            self.assertTrue(any(item.startswith("--setenv=PATH=") for item in argv), argv)

    def test_bus_down_runs_without_must_run(self) -> None:
        """Fail: a dead user bus fails the check, or the fallback still sets
        the must-run flag. Recovery: print the fallback line and run the
        module in this process with the flag unset."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-down-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            marker = root / "marker"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="fail",
                PREGATE_FORCE_NNP="1",
                PREGATE_PASTA_MARKER=str(marker),
            )
            proc = self._run(project, env, "tests.test_marker", "tests.test_planned_fail")
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, blob)
            self.assertIn(FALLBACK, proc.stdout)
            self.assertNotIn(SUCCESS, blob)
            self.assertIn("planned-pasta-failure", blob)
            self.assertIn("test_must_run_stays_unset", blob)
            self.assertIn(" ... ok", blob)
            rows = _invocations(log)
            self.assertEqual(len(rows), 1, rows)
            self.assertEqual(rows[0]["cmd"], ["true"])
            self.assertNotIn("DOLIOS_SANDBOX_MUST_RUN", " ".join(rows[0]["argv"]))
            self.assertEqual(marker.read_text(encoding="utf-8"), "")

    def test_direct_when_privs_are_allowed(self) -> None:
        """Fail: a caller with NoNewPrivs=0 is forced through the unit and
        the must-run flag. Recovery: run the module directly and do not call
        systemd-run."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-direct-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            marker = root / "marker"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="fail",
                PREGATE_FORCE_NNP="0",
                PREGATE_PASTA_MARKER=str(marker),
            )
            proc = self._run(project, env, "tests.test_marker")
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            self.assertIn(DIRECT, proc.stdout)
            self.assertNotIn(SUCCESS, blob)
            self.assertNotIn(FALLBACK, blob)
            self.assertEqual(_invocations(log), [])
            self.assertEqual(marker.read_text(encoding="utf-8"), "")

    def test_direct_failure_exits_nonzero(self) -> None:
        """Fail: the direct path prints the unittest failure and then exits 0.
        Recovery: the helper's exit code is the unittest exit code."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-direct-fail-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="fail",
                PREGATE_FORCE_NNP="0",
            )
            proc = self._run(project, env, "tests.test_planned_fail")
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 1, blob)
            self.assertIn("planned-pasta-failure", blob)
            self.assertIn(DIRECT, proc.stdout)
            self.assertEqual(_invocations(log), [])

    def test_print_pasta_keeps_only_the_loopback_module(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "run_tests.py"),
                "--print-pasta",
                "tests.test_integrate_main_check_fu",
                "tests.test_integrate_hardening2",
                "tests.test_pregate_pasta",
                "tests.test_run_tests",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        self.assertEqual(
            [line for line in proc.stdout.splitlines() if line.strip()],
            ["tests.test_integrate_main_check_fu"],
        )

    def test_pregate_still_runs_pasta_when_no_sandbox_modules(self) -> None:
        text = (ROOT / "scripts" / "pregate.sh").read_text(encoding="utf-8")
        start = text.index("mapfile -t BWRAP_MODS")
        call = text.index('bash "$SCRIPT_DIR/pregate_pasta_rerun.sh"', start)
        section = text[start:call]
        self.assertLess(start, call)
        self.assertNotIn("return 0", section)
        self.assertIn("no pasta-dependent modules in the selection", section)
        host = "b" + "wrap-sensitive re-run"
        self.assertLess(text.index(host), call)
        self.assertIn(host, section)

    def test_ubuntu_parity_reruns_pasta_after_bwrap_is_hidden(self) -> None:
        """Fail: ubuntu-parity hides bwrap and never re-runs pasta modules on
        that path, so a miss that only shows up under the systemd-run unit
        stays green. Recovery: after nobwrap_env the check calls
        pregate_pasta_rerun.sh, and a detector failure fails the check."""
        text = (ROOT / "scripts" / "pregate.sh").read_text(encoding="utf-8")
        start = text.index("check_ubuntu_parity()")
        end = text.index("\ncheck_eval_structural()")
        body = text[start:end]
        hide = body.index("\n  nobwrap_env\n")
        call = body.index('bash "$SCRIPT_DIR/pregate_pasta_rerun.sh"')
        self.assertLess(hide, call)
        between = body[hide:call]
        self.assertIn("--print-pasta", between)
        self.assertIn("pasta module detection failed", body)
        self.assertNotIn("return 0", between)

    def test_hide_switch_is_forwarded_without_must_run(self) -> None:
        """Fail: hide=1 is forced empty and MUST_RUN=1 is set, so the loopback
        tests fail for the wrong reason. Recovery: the unit gets hide=1, no
        MUST_RUN, and the module sees that."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-hide-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            marker = root / "marker"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="ok",
                PREGATE_FORCE_NNP="1",
                PREGATE_PASTA_MARKER=str(marker),
                DOLIOS_TEST_HIDE_SANDBOX="1",
            )
            proc = self._run(project, env, "tests.test_env_seen")
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            self.assertIn(GHA, proc.stdout)
            self.assertNotIn(SUCCESS, blob)
            rows = _invocations(log)
            self.assertGreaterEqual(len(rows), 2, rows)
            argv = rows[-1]["argv"]
            self.assertIn("--setenv=DOLIOS_TEST_HIDE_SANDBOX=1", argv)
            self.assertFalse(
                any(item.startswith("--setenv=DOLIOS_SANDBOX_MUST_RUN") for item in argv),
                argv,
            )
            self.assertEqual(marker.read_text(encoding="utf-8"), "hide='1'\nmust=None\n")

    def test_unhidden_unit_still_sets_must_run_and_clears_hide(self) -> None:
        """Fail: the host path stops forcing MUST_RUN or stops clearing hide.
        Recovery: the unit argv is MUST_RUN=1 and hide empty, and the module
        sees those values."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-host-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            marker = root / "marker"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="ok",
                PREGATE_FORCE_NNP="1",
                PREGATE_PASTA_MARKER=str(marker),
            )
            proc = self._run(project, env, "tests.test_env_seen")
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            self.assertIn(SUCCESS, proc.stdout)
            self.assertNotIn(GHA, blob)
            argv = _invocations(log)[-1]["argv"]
            self.assertIn("--setenv=DOLIOS_SANDBOX_MUST_RUN=1", argv)
            self.assertIn("--setenv=DOLIOS_TEST_HIDE_SANDBOX=", argv)
            self.assertEqual(marker.read_text(encoding="utf-8"), "hide=''\nmust='1'\n")

    def test_direct_hide_switch_leaves_must_run_unset(self) -> None:
        """Fail: NoNewPrivs=0 with hide=1 still runs under MUST_RUN.
        Recovery: the direct run inherits hide and leaves MUST_RUN unset."""
        with tempfile.TemporaryDirectory(prefix="dolios-pasta-direct-hide-") as tmp:
            root = Path(tmp)
            scratch = self._scratch(root)
            project = self._project(root)
            bindir = self._install_stub(root)
            log = root / "stub.jsonl"
            marker = root / "marker"
            env = self._env(
                scratch,
                PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""),
                PREGATE_STUB_LOG=str(log),
                PREGATE_STUB_PROBE="fail",
                PREGATE_FORCE_NNP="0",
                PREGATE_PASTA_MARKER=str(marker),
                DOLIOS_TEST_HIDE_SANDBOX="1",
                DOLIOS_SANDBOX_MUST_RUN="1",
            )
            proc = self._run(project, env, "tests.test_env_seen")
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            self.assertIn(GHA, proc.stdout)
            self.assertNotIn(DIRECT, blob)
            self.assertNotIn(SUCCESS, blob)
            self.assertEqual(_invocations(log), [])
            self.assertEqual(marker.read_text(encoding="utf-8"), "hide='1'\nmust=None\n")

    def test_real_module_runs_the_three_loopback_tests(self) -> None:
        """Operate-or-fail: under the caller's hide switch the three loopback
        tests either all pass or all skip for bwrap, and this process must not
        gain a unit file under ~/.config/systemd."""
        parent = ROOT / "tmp"
        parent.mkdir(parents=True, exist_ok=True)
        scratch_root = Path(tempfile.mkdtemp(prefix="pregate-pasta-operate-", dir=parent))
        scratch = self._scratch(scratch_root)
        extra = {}
        if os.environ.get("DOLIOS_TEST_HIDE_SANDBOX") == "1":
            extra["DOLIOS_TEST_HIDE_SANDBOX"] = os.environ["DOLIOS_TEST_HIDE_SANDBOX"]
        env = self._env(scratch, **extra)
        before = _unit_files()
        try:
            proc = self._run(
                ROOT,
                env,
                "tests.test_integrate_main_check_fu",
                timeout=1200,
            )
        finally:
            after = _unit_files()
            shutil.rmtree(scratch_root, ignore_errors=True)
        blob = proc.stdout + proc.stderr
        self.assertEqual(before, after, sorted(after - before))
        self.assertEqual(proc.returncode, 0, blob[-6000:])
        if os.environ.get("DOLIOS_TEST_HIDE_SANDBOX") == "1":
            self.assertIn(GHA, proc.stdout)
            self.assertNotIn(SUCCESS, blob)
        elif _no_new_privs() == "1":
            self.assertIn(SUCCESS, proc.stdout)
        else:
            self.assertIn(DIRECT, proc.stdout)
        # bwrap present and not hidden (nimo, the G0 sandbox job): all three
        # must be ok and no skip is allowed. Ubuntu shards have no bwrap and
        # do not set the hide switch. A skip for pasta is a failure everywhere.
        self.assertNotIn("pasta cannot exec", blob)
        bwrap_here = (
            shutil.which("bwrap") is not None
            and os.environ.get("DOLIOS_TEST_HIDE_SANDBOX") != "1"
        )
        if bwrap_here:
            self.assertNotIn("... skipped", blob)
            for name in LOOPBACK:
                _assert_ok_line(self, blob, name)
        else:
            for name in LOOPBACK:
                self.assertTrue(
                    _skipped_for_bwrap(blob, name),
                    f"{name} was not skipped because bwrap is unavailable\n" + blob[-4000:],
                )
        self.assertNotIn("FAILED (", blob)


if __name__ == "__main__":
    unittest.main()
