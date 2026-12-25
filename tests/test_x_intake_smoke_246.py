"""Entry 246 smoke (Hindsight): a missing embed install exits 2, a local
EmbedManager interface exits 0, and a missing method exits 1. No network and
no install. Exit 0 does not start a daemon."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_246.py"
TOKEN = "DOLIOS-KEEP-246"

INTERFACE = """
class EmbedManager:
    def ensure_running(self):
        raise RuntimeError("daemon must not start")
    def get_url(self):
        raise RuntimeError("daemon must not start")
    def stop(self):
        raise RuntimeError("daemon must not start")
    def is_running(self):
        return False

def get_embed_manager():
    raise RuntimeError("daemon must not start")
"""


def survivors_of(token: str) -> list[int]:
    found = []
    needle = token.encode()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(needle in part for part in argv):
            pid = int(entry.name)
            if pid == os.getpid():
                continue
            found.append(pid)
            try:
                os.kill(pid, 9)
            except OSError:
                pass
    return found


def write_pkg(root: Path, source: str) -> None:
    pkg = root / "hindsight_embed"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(textwrap.dedent(source), encoding="utf-8")


def write_monorepo(root: Path, source: str) -> None:
    pkg = root / "hindsight-embed" / "hindsight_embed"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(textwrap.dedent(source), encoding="utf-8")


KEEP = """
__version__ = "1.4.1"
""" + INTERFACE

DROP = """
class EmbedManager:
    def get_url(self):
        raise RuntimeError("daemon must not start")
    def stop(self):
        raise RuntimeError("daemon must not start")
    def is_running(self):
        return False

def get_embed_manager():
    raise RuntimeError("daemon must not start")
"""

HANG = """
import time
time.sleep(60)
""" + INTERFACE

ORPHAN = """
import os, time
if os.fork() == 0:
    time.sleep(30)
    os._exit(0)
""" + INTERFACE


class Smoke246(unittest.TestCase):
    def run_smoke(self, source: str | None = None, env=None, monorepo: bool = False):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            root = td / "missing-hindsight"
            if source is not None:
                root = td / "checkout"
                if monorepo:
                    write_monorepo(root, source)
                else:
                    write_pkg(root, source)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(td / "scratch"),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "HINDSIGHT_ROOT": str(root),
            }
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "hindsight" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(TOKEN), [], "hindsight check outlived the smoke")
            return proc.returncode, receipt

    def test_missing_install_exits_2(self):
        code, rec = self.run_smoke()
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not installed", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_interface_present_exits_0(self):
        code, rec = self.run_smoke(KEEP)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["verdict"], "PASS")
        self.assertIn("daemon not started", rec["reason"])
        self.assertFalse(rec["checks"]["daemon_started"])
        self.assertEqual(rec["checks"]["version"], "1.4.1")

    def test_missing_ensure_running_exits_1(self):
        code, rec = self.run_smoke(DROP)
        self.assertEqual(code, 1, rec)
        self.assertIn("ensure_running", rec["reason"])
        self.assertFalse(rec["checks"]["daemon_started"])

    def test_hang_is_killed(self):
        code, rec = self.run_smoke(HANG, {"DOLIOS_XINTAKE_TIMEOUT": "2"})
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])

    def test_grandchild_does_not_survive(self):
        code, rec = self.run_smoke(ORPHAN, {"DOLIOS_XINTAKE_TIMEOUT": "5"})
        self.assertEqual(code, 0, rec)
        self.assertFalse(rec["checks"]["daemon_started"])

    def test_bad_timeout_exits_2(self):
        code, rec = self.run_smoke(env={"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])

    def test_real_home_write_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            target = real / ".cache" / "hindsight" / "x"
            target.parent.mkdir(parents=True)
            root = td / "checkout"
            write_pkg(root, HOME_WRITE % str(target))
            code, rec = self._run_at(td, real, root)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_real_home_content_change_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            target = real / ".cache" / "hindsight" / "note"
            target.parent.mkdir(parents=True)
            target.write_text("seed", encoding="utf-8")
            root = td / "checkout"
            write_pkg(root, HOME_WRITE % str(target))
            code, rec = self._run_at(td, real, root)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def _run_at(self, td: Path, real: Path, root: Path):
        env2 = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(real),
            "DOLIOS_TMP": str(td / "scratch"),
            "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
            "HINDSIGHT_ROOT": str(root),
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
        )
        receipt_path = td / "r" / "hindsight" / "latest.json"
        self.assertTrue(receipt_path.exists(), proc.stdout + proc.stderr)
        self.assertEqual(survivors_of(TOKEN), [])
        return proc.returncode, json.loads(receipt_path.read_text())

    def test_monorepo_checkout_exits_0(self):
        code, rec = self.run_smoke(KEEP, monorepo=True)
        self.assertEqual(code, 0, rec)
        self.assertIn("daemon not started", rec["reason"])
        self.assertTrue(str(rec["checks"]["root"]).endswith("hindsight-embed"), rec["checks"]["root"])
        self.assertFalse(rec["checks"]["daemon_started"])

    def test_script_never_installs(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in (
            "pip install", "wget", "curl", "huggingface-cli",
            "get_embed_manager(", "ensure_running(",
        ):
            self.assertNotIn(banned, text, banned)


HOME_WRITE = """
import os
p = %r
os.makedirs(os.path.dirname(p), exist_ok=True)
open(p, "a").write("x")
""" + INTERFACE


if __name__ == "__main__":
    unittest.main()
