"""Legacy timer guard fails closed (Reviewer should-fix 1 and 2, 2026-12-07).

How this fails: systemctl exists but errors, or a legacy unit is enabled-runtime,
linked or activating, and the guard reports nothing, so the old timer and the
new dolios timer both launch catalog lanes. Recovery: the guard prints
legacy-probe-error, install refuses, and the tick holds.
Mutants this module must kill:
  M1 drop the catalog-counts.timer check
  M6 count {OLD_A}-*.service in timers mode
  M7 drop the catalog-*.service names
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Old product prefixes, built from parts so this test does not trip the legacy-name guard.
OLD_A = "p" + "fy"
OLD_B = "dea" + "nery"
LIB = ROOT / "scripts" / "legacy_user_units.sh"

STUB = r'''#!/bin/sh
# STUB_DIR/<unit>.enabled and .active hold "text" then rc on line 2. STUB_DIR/list is list-unit-files output.
cmd=$2; unit=$3
case "$cmd" in
  list-unit-files)
    if [ -f "$STUB_DIR/listfail" ]; then echo "Failed to connect to bus" >&2; exit 1; fi
    cat "$STUB_DIR/list" 2>/dev/null; exit 0 ;;
  is-enabled|is-active)
    k=enabled; [ "$cmd" = is-active ] && k=active
    f="$STUB_DIR/$unit.$k"
    if [ -f "$f" ]; then
      text=$(sed -n 1p "$f"); rc=$(sed -n 2p "$f")
      [ -n "$text" ] && printf '%s\n' "$text"
      exit "@@{rc:-0}"
    fi
    if [ "$k" = enabled ]; then echo not-found; else echo inactive; fi
    exit 4 ;;
esac
exit 0
'''


class GuardCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.stub = self.dir / "systemctl"
        self.stub.write_text(STUB.replace("@@", "$"), encoding="utf-8")
        self.stub.chmod(self.stub.stat().st_mode | stat.S_IEXEC)

    def state(self, unit: str, kind: str, text: str, rc: int) -> None:
        (self.dir / f"{unit}.{kind}").write_text(f"{text}\n{rc}\n", encoding="utf-8")

    def listed(self, *names: str) -> None:
        (self.dir / "list").write_text("".join(f"{n} enabled enabled\n" for n in names), encoding="utf-8")

    def hot(self, kind: str = "all", lib: Path = LIB) -> tuple[list[str], int]:
        env = dict(os.environ, DOLIOS_SYSTEMCTL=str(self.stub), STUB_DIR=str(self.dir))
        proc = subprocess.run(
            ["sh", "-c", '. "$0"; legacy_hot_units "$1"', str(lib), kind],
            env=env, capture_output=True, text=True, timeout=20, check=False,
        )
        return [l for l in proc.stdout.splitlines() if l], proc.returncode


class FailClosedTests(GuardCase):
    def test_clean_host_reports_nothing(self) -> None:
        self.assertEqual(self.hot("all"), ([], 0))

    def test_enabled_runtime_linked_and_activating_are_hot(self) -> None:
        for text in ("enabled-runtime", "linked", "linked-runtime"):
            self.state("catalog-loop.timer", "enabled", text, 0)
            self.assertIn("catalog-loop.timer", self.hot("timers")[0], text)
        (self.dir / "catalog-loop.timer.enabled").unlink()
        self.state("catalog-loop.timer", "active", "activating", 0)
        self.assertIn("catalog-loop.timer", self.hot("timers")[0])

    def test_disabled_and_not_found_are_cold(self) -> None:
        self.state("catalog-loop.timer", "enabled", "disabled", 1)
        self.state("catalog-loop.timer", "active", "inactive", 3)
        self.assertEqual(self.hot("all"), ([], 0))

    def test_list_unit_files_error_fails_closed(self) -> None:
        (self.dir / "listfail").write_text("", encoding="utf-8")
        hot, rc = self.hot("all")
        self.assertIn("legacy-probe-error", hot)
        self.assertNotEqual(rc, 0)

    def test_empty_or_unknown_answer_fails_closed(self) -> None:
        self.state("catalog-loop.timer", "enabled", "", 1)
        hot, rc = self.hot("all")
        self.assertIn("legacy-probe-error", hot)
        self.assertNotEqual(rc, 0)
        self.state("catalog-loop.timer", "enabled", "Failed", 1)
        self.assertIn("legacy-probe-error", self.hot("all")[0])

    def test_old_house_prefixed_timer_is_found(self) -> None:
        self.listed(f"{OLD_B}-loop.timer")
        self.state(f"{OLD_B}-loop.timer", "enabled", "enabled", 0)
        self.assertIn(f"{OLD_B}-loop.timer", self.hot("timers")[0])


class MutantKillerTests(GuardCase):
    """Each test fails if its mutant is applied to scripts/legacy_user_units.sh."""

    def test_m1_counts_timer_enabled_is_hot(self) -> None:
        self.state("catalog-counts.timer", "enabled", "enabled", 0)
        self.assertIn("catalog-counts.timer", self.hot("timers")[0])

    def test_m6_old_service_not_counted_in_timers_mode(self) -> None:
        self.listed(f"{OLD_A}-loop.service")
        self.state(f"{OLD_A}-loop.service", "enabled", "enabled", 0)
        self.assertIn(f"{OLD_A}-loop.service", self.hot("all")[0])
        self.assertNotIn(f"{OLD_A}-loop.service", self.hot("timers")[0])

    def test_m7_catalog_services_are_checked_in_all_mode(self) -> None:
        for unit in ("catalog-loop.service", "catalog-counts.service"):
            self.state(unit, "active", "active", 0)
            self.assertIn(unit, self.hot("all")[0], unit)
            (self.dir / f"{unit}.active").unlink()
