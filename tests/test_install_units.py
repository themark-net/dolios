"""install_units.sh copies user unit templates and does not need sudo.

How this fails: the loop unit still names the old runtime script, the env file
is not under the new config dir, or a second run rewrites a matching unit.
Recovery: copy the template again, print wrote or unchanged, and leave enable
to the operator.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_units.sh"


class InstallUnitsTests(unittest.TestCase):
    def test_dest_gets_loop_unit_and_second_run_is_unchanged(self) -> None:
        """Fail: the copied unit points at the old runtime or config path, or a second run says wrote.
        Recovery: write the template bytes, then print unchanged."""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "user"
            env = os.environ.copy()
            first = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = first.stdout + first.stderr
            self.assertEqual(first.returncode, 0, blob)
            unit = dest / "dolios-catalog-loop.service"
            self.assertTrue(unit.is_file(), blob)
            text = unit.read_text(encoding="utf-8")
            self.assertIn("%t/dolios-loop-worktree.sh", text)
            self.assertIn("EnvironmentFile=-%h/.config/dolios/loop.env", text)
            self.assertIn("Environment=DOLIOS_LOOP_REPO=%h/DEVELOP/dolios", text)
            self.assertIn("Environment=DOLIOS_OPS_ROOT=%h/DEVELOP/dolios-ops", text)
            self.assertNotIn("sudo", text)
            self.assertNotIn("sudo", blob)
            self.assertIn("wrote %s" % unit, first.stdout)
            mode = SCRIPT.stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR)
            second = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("unchanged %s" % unit, second.stdout)
            self.assertNotIn("wrote ", second.stdout)
            counts = (dest / "dolios-catalog-counts.service").read_text(encoding="utf-8")
            self.assertIn("Environment=DOLIOS_TMP=%h/.cache/dolios/tmp", text)
            self.assertIn("Environment=DOLIOS_TMP=%h/.cache/dolios/tmp", counts)

    def test_doc_only_units_are_not_installed(self) -> None:
        """Fail: catalog-i3-recheck.service and .timer are copied into the user unit dir.
        Recovery: skip a unit whose header is marked doc-only, print skipped, and still copy the dolios units.
        A unit that was copied by an older run stays until the operator removes it.
        """
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "user"
            first = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=os.environ.copy(),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = first.stdout + first.stderr
            self.assertEqual(first.returncode, 0, blob)
            names = sorted(p.name for p in dest.iterdir())
            self.assertNotIn("catalog-i3-recheck.service", names, blob)
            self.assertNotIn("catalog-i3-recheck.timer", names, blob)
            for kept in (
                "dolios-catalog-loop.service",
                "dolios-catalog-loop.timer",
                "dolios-catalog-counts.service",
                "dolios-catalog-counts.timer",
            ):
                self.assertTrue((dest / kept).is_file(), blob)
            self.assertIn("skipped catalog-i3-recheck.service (doc-only)", first.stdout)
            self.assertIn("skipped catalog-i3-recheck.timer (doc-only)", first.stdout)


def write_systemctl(path: Path, log: Path, enabled: tuple[str, ...] = (), active: tuple[str, ...] = (), listed: tuple[str, ...] = ()) -> None:
    """Stub systemctl --user. Records every invocation. enabled/active names are hot."""
    path.parent.mkdir(parents=True, exist_ok=True)
    listed_text = "\n".join(listed)
    enabled_text = " ".join(enabled)
    active_text = " ".join(active)
    path.write_text(
        """#!/bin/sh
printf '%%s\\n' "$*" >> '%s'
cmd=$2
unit=$3
case "$cmd" in
  list-unit-files)
    cat <<'ENDLIST'
%s
ENDLIST
    exit 0
    ;;
  is-enabled)
    case " %s " in
      *" $unit "*) printf 'enabled\\n'; exit 0 ;;
    esac
    printf 'not-found\\n'
    exit 1
    ;;
  is-active)
    case " %s " in
      *" $unit "*) printf 'active\\n'; exit 0 ;;
    esac
    printf 'inactive\\n'
    exit 3
    ;;
  list-units|show)
    exit 0
    ;;
  disable)
    exit 0
    ;;
  *)
    exit 0
    ;;
esac
"""
        % (log, listed_text, enabled_text, active_text),
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class LegacyUnitGuardTests(unittest.TestCase):
    """How this fails: an old user timer stays enabled, install copies the new units,
    and both loops launch the same lanes. Recovery: refuse until --disable-legacy
    runs systemctl --user disable --now on the hot legacy units, then install.
    A host with no systemctl skips the check and still installs.
    """

    def test_legacy_unit_enabled_refuses_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "user"
            dest.mkdir()
            (dest / "KEEP").write_text("keep\n", encoding="utf-8")
            before = sorted(path.name for path in dest.iterdir())
            log = root / "systemctl.log"
            stub = root / "bin" / "systemctl"
            write_systemctl(
                stub,
                log,
                enabled=("catalog-loop.timer", "pfy-phoenix.timer"),
                listed=("pfy-phoenix.timer enabled enabled",),
            )
            env = os.environ.copy()
            env["DOLIOS_SYSTEMCTL"] = str(stub)
            proc = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = proc.stdout + proc.stderr
            self.assertNotEqual(proc.returncode, 0, blob)
            self.assertEqual(sorted(path.name for path in dest.iterdir()), before, blob)
            self.assertNotIn("wrote ", proc.stdout)
            self.assertIn("catalog-loop.timer", blob)
            self.assertIn("pfy-phoenix.timer", blob)
            self.assertIn("--disable-legacy", blob)

    def test_disable_legacy_disables_then_installs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "user"
            log = root / "systemctl.log"
            stub = root / "bin" / "systemctl"
            write_systemctl(
                stub,
                log,
                enabled=("catalog-loop.timer", "pfy-phoenix.timer"),
                listed=("pfy-phoenix.timer enabled enabled",),
            )
            env = os.environ.copy()
            env["DOLIOS_SYSTEMCTL"] = str(stub)
            proc = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest), "--disable-legacy"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            recorded = log.read_text(encoding="utf-8")
            self.assertIn("--user disable --now", recorded)
            self.assertIn("catalog-loop.timer", recorded)
            self.assertIn("pfy-phoenix.timer", recorded)
            self.assertTrue((dest / "dolios-catalog-loop.service").is_file(), blob)
            self.assertIn("wrote ", proc.stdout)

    def test_no_legacy_units_installs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "user"
            log = root / "systemctl.log"
            stub = root / "bin" / "systemctl"
            write_systemctl(stub, log)
            env = os.environ.copy()
            env["DOLIOS_SYSTEMCTL"] = str(stub)
            proc = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            self.assertTrue((dest / "dolios-catalog-loop.service").is_file(), blob)
            self.assertNotIn("legacy user units", blob)
            recorded = log.read_text(encoding="utf-8")
            self.assertNotIn("disable --now", recorded)

    def test_missing_systemctl_skips_the_check_and_installs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "user"
            env = os.environ.copy()
            env["DOLIOS_SYSTEMCTL"] = str(root / "missing" / "systemctl")
            proc = subprocess.run(
                ["sh", str(SCRIPT), "--dest", str(dest)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob)
            self.assertIn("skipping legacy unit check", blob)
            self.assertTrue((dest / "dolios-catalog-loop.service").is_file(), blob)
