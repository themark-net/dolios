"""Follow-up batch 2026-12-08: legacy guard through the scripts themselves.

How this fails: a script is started by a shell other than bash (install_units.sh
was #!/bin/sh, and dash abandons the guard's subshell when a per-unit probe exits
non-zero), or dolios-catalog-counts publishes while a pre-Dolios counts timer is
still enabled. Recovery: every caller refuses or holds, prints why, and writes
nothing.
Mutants these tests must kill:
  N8 drop OLD_C-*.service from the old-prefix patterns
  N9 install_units --disable-legacy does not exit on a probe error
  dash fail-open in legacy_user_units.sh (probe error read as cold)
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "scripts" / "install_units.sh"
LOOP = ROOT / "scripts" / "loop_worktree.sh"
PUBLISH = ROOT / "scripts" / "catalog_counts_publish.sh"
TICK = ROOT / "scripts" / "catalog_loop.sh"
LIB = ROOT / "scripts" / "legacy_user_units.sh"
OLD_C = "men" + "tat"
SHELLS = ("direct", "dash", "sh", "bash")

# list-unit-files works. Per-unit probes fail, which is the dash fail-open case.
PROBE_ERROR_STUB = r'''#!/bin/sh
cmd=$2
case "$cmd" in
  list-unit-files) exit 0 ;;
  *) echo "Failed to connect to bus" >&2; exit 1 ;;
esac
'''

# STUB_HOT=<unit> is active. STUB_LISTED=<unit> is also listed (old-prefix units).
HOT_STUB = r'''#!/bin/sh
cmd=$2
unit=$3
case "$cmd" in
  list-unit-files)
    [ -n "@@{STUB_LISTED:-}" ] && printf '%s\n' "$STUB_LISTED enabled enabled"
    exit 0 ;;
  is-enabled)
    if [ -n "@@{STUB_LINKED:-}" ] && [ "$unit" = "$STUB_LINKED" ]; then printf 'linked\n'; exit 0; fi
    printf 'disabled\n'; exit 1 ;;
  is-active)
    if [ -n "@@{STUB_HOT:-}" ] && [ "$unit" = "$STUB_HOT" ]; then printf 'active\n'; exit 0; fi
    printf 'inactive\n'; exit 3 ;;
esac
exit 0
'''


def _exe(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("@@", "$"), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _argv(shell: str, script: Path) -> list[str]:
    return [str(script)] if shell == "direct" else [shell, str(script)]


class InstallThroughScriptTests(unittest.TestCase):
    """Runs scripts/install_units.sh by its own shebang and under dash, sh, bash."""

    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.td = Path(work.name)

    def _install(self, shell: str, stub: Path, *extra: str, script: Path = INSTALL) -> tuple[int, str, int]:
        dest = self.td / ("dest-%s-%s" % (shell, "-".join(extra) or "default"))
        shutil.rmtree(dest, ignore_errors=True)
        env = dict(os.environ, DOLIOS_SYSTEMCTL=str(stub))
        proc = subprocess.run(
            _argv(shell, script) + ["--dest", str(dest), *extra],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=False,
        )
        written = len(list(dest.iterdir())) if dest.is_dir() else 0
        return proc.returncode, proc.stdout + proc.stderr, written

    def test_shebang_is_bash(self) -> None:
        self.assertEqual(INSTALL.read_text(encoding="utf-8").splitlines()[0], "#!/bin/bash")

    def test_probe_error_refuses_under_every_shell_with_and_without_disable_legacy(self) -> None:
        # Runs scripts/install_units.sh itself (direct uses the shebang).
        # subTest keeps going so a dash failure still records the bash result.
        stub = _exe(self.td / "bin" / "probe-error", PROBE_ERROR_STUB)
        for shell in SHELLS:
            for extra in ((), ("--disable-legacy",)):
                with self.subTest(shell=shell, extra=extra):
                    rc, out, written = self._install(shell, stub, *extra)
                    self.assertEqual(rc, 1, out)
                    self.assertIn("cannot tell whether legacy user units are enabled", out)
                    self.assertEqual(written, 0, out)

    def test_linked_legacy_unit_refuses_under_every_shell(self) -> None:
        stub = _exe(self.td / "bin" / "linked", HOT_STUB)
        for shell in SHELLS:
            with self.subTest(shell=shell):
                os.environ["STUB_LINKED"] = "catalog-counts.timer"
                try:
                    rc, out, written = self._install(shell, stub)
                finally:
                    os.environ.pop("STUB_LINKED", None)
                self.assertEqual(rc, 1, out)
                self.assertIn("catalog-counts.timer", out)
                self.assertEqual(written, 0)

    def test_n9_disable_legacy_on_probe_error_does_not_disable_or_install(self) -> None:
        # list-unit-files works; per-unit probes fail; disable succeeds, so a
        # mutant that skips the refusal would go on and install with exit 0.
        # direct, dash, and bash each run scripts/install_units.sh itself.
        stub = _exe(self.td / "bin" / "probe-error-disable-ok", r'''#!/bin/sh
cmd=$2
case "$cmd" in
  list-unit-files|disable) exit 0 ;;
  *) echo "Failed to connect to bus" >&2; exit 1 ;;
esac
''')
        for shell in ("direct", "dash", "bash"):
            with self.subTest(shell=shell):
                rc, out, written = self._install(shell, stub, "--disable-legacy")
                self.assertEqual(rc, 1, out)
                self.assertIn("cannot tell whether legacy user units are enabled", out)
                self.assertEqual(written, 0, out)


class OldPrefixServiceTests(unittest.TestCase):
    """N8: an active OLD_C-*.service found by list-unit-files is hot in all mode."""

    def test_n8_old_prefix_service_is_hot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            stub = _exe(td / "systemctl", HOT_STUB)
            unit = OLD_C + "-loop.service"
            env = dict(os.environ, DOLIOS_SYSTEMCTL=str(stub), STUB_HOT=unit, STUB_LISTED=unit)
            proc = subprocess.run(
                ["sh", "-c", '. "$0"; legacy_hot_units all || true', str(LIB)],
                env=env, capture_output=True, text=True, timeout=20, check=False,
            )
            self.assertIn(unit, proc.stdout.splitlines(), proc.stdout + proc.stderr)


def _git(cwd: Path, *args: str) -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


COUNTS_CHANGE = (
    "from pathlib import Path\n"
    "Path('data/stages/_registry.json').write_text('{\"coverage\": 1}\\n')\n"
    "Path('pipelines/catalog/dashboard.latest.md').write_text('new\\n')\n"
    "Path('pipelines/catalog/counts.latest.json').write_text('{\"n\": 1}\\n')\n"
)


class CountsPublishGuardTests(unittest.TestCase):
    """Tester follow-up 3 (the important one): dolios-catalog-counts ran and pushed
    while a legacy counts timer was active. It must hold before regenerating."""

    def _publish(self, stub: Path | None, extra: dict | None = None) -> tuple[subprocess.CompletedProcess[str], bool, bool]:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        td = Path(work.name)
        origin = td / "origin.git"
        repo = td / "repo"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
        subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
        (repo / "scripts").mkdir()
        (repo / "data" / "stages").mkdir(parents=True)
        (repo / "pipelines" / "catalog").mkdir(parents=True)
        (repo / "data" / "stages" / "_registry.json").write_text("{}\n")
        (repo / "pipelines" / "catalog" / "dashboard.latest.md").write_text("old\n")
        (repo / "pipelines" / "catalog" / "counts.latest.json").write_text("{}\n")
        (repo / "scripts" / "catalog_counts.py").write_text(COUNTS_CHANGE)
        shutil.copy2(PUBLISH, repo / "scripts" / "catalog_counts_publish.sh")
        shutil.copy2(LIB, repo / "scripts" / "legacy_user_units.sh")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "fixture")
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-u", "origin", "main")
        before = subprocess.check_output(["git", "--git-dir", str(origin), "rev-parse", "main"], text=True).strip()
        env = dict(os.environ, DOLIOS_LOOP_REPO=str(repo))
        env["DOLIOS_SYSTEMCTL"] = str(stub) if stub else str(td / "no-systemctl")
        env.update(extra or {})
        wt = td / "wt"
        proc = subprocess.run(
            ["bash", str(LOOP), "--wt", str(wt), "--", "scripts/catalog_counts_publish.sh"],
            env=env, capture_output=True, text=True, timeout=90, check=False,
        )
        after = subprocess.check_output(["git", "--git-dir", str(origin), "rev-parse", "main"], text=True).strip()
        changed = (wt / "pipelines" / "catalog" / "counts.latest.json").read_text() != "{}\n"
        return proc, before != after, changed

    def test_active_legacy_counts_timer_holds_and_pushes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stub = _exe(Path(tmp) / "systemctl", HOT_STUB)
            proc, pushed, changed = self._publish(stub, {"STUB_HOT": "catalog-counts.timer"})
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        self.assertIn("status=hold-legacy-timer", proc.stdout.splitlines(), blob)
        self.assertFalse(pushed, blob)
        self.assertFalse(changed, "counts were regenerated while a legacy counts timer was active")

    def test_probe_error_holds_and_says_probe_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stub = _exe(Path(tmp) / "systemctl", PROBE_ERROR_STUB)
            proc, pushed, changed = self._publish(stub)
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        self.assertIn("legacy-probe=failed", proc.stdout.splitlines(), blob)
        self.assertIn("status=hold-legacy-timer", proc.stdout.splitlines(), blob)
        self.assertFalse(pushed, blob)
        self.assertFalse(changed, blob)

    def test_no_systemctl_still_publishes(self) -> None:
        proc, pushed, changed = self._publish(None)
        blob = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, blob)
        self.assertNotIn("status=hold-legacy-timer", blob)
        self.assertTrue(pushed, blob)


class TickProbeMessageTests(unittest.TestCase):
    """Tester follow-up 2: a fail-closed tick says the probe failed."""

    def test_probe_error_tick_prints_legacy_probe_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            stub = _exe(td / "bin" / "systemctl", PROBE_ERROR_STUB)
            launch = td / "systemd-run"
            _exe(launch, '#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(td / "launch.log") + '"\nexit 0\n')
            (td / "repo").mkdir()
            env = dict(os.environ, DOLIOS_SYSTEMCTL=str(stub), DOLIOS_SYSTEMD_RUN=str(launch),
                       DOLIOS_LOOP_REPO=str(td / "repo"), DOLIOS_LOOP_WT=str(td / "wt"),
                       DOLIOS_LOOP_STATE=str(td / "state"), DOLIOS_LOOP_NO_PUSH="1",
                       DOLIOS_DCG_DISABLE="1", PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.run(["bash", str(TICK)], cwd=td, env=env, capture_output=True,
                                  text=True, timeout=60, check=False)
        lines = proc.stdout.splitlines()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("legacy-probe=failed", lines, proc.stdout + proc.stderr)
        self.assertLess(lines.index("legacy-probe=failed"), lines.index("status=hold-legacy-timer"))
        self.assertFalse((td / "launch.log").exists())
