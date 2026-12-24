"""Entry 244 smoke (Headroom): a missing install exits 2, and a local compress()
keeps an evidence marker (exit 0) or drops it (exit 1). No network and no install.
Exit 0 does not record a token saving."""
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
SCRIPT = ROOT / "examples/x-intake-local/smoke_244.py"
TOKEN = "DOLIOS-KEEP-244"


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
    pkg = root / "headroom"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(textwrap.dedent(source), encoding="utf-8")


KEEP = """
class Result:
    def __init__(self, messages):
        self.messages = messages
        self.tokens_saved = 0

def compress(messages, **kwargs):
    return Result(messages)
"""

DROP = """
class Result:
    def __init__(self, messages):
        self.messages = messages
        self.tokens_saved = 3

def compress(messages, **kwargs):
    return Result([{"role": "user", "content": "dropped"}])
"""

HANG = """
def compress(messages, **kwargs):
    import time
    time.sleep(60)
"""

ORPHAN = """
class Result:
    def __init__(self, messages):
        self.messages = messages
        self.tokens_saved = 0

def compress(messages, **kwargs):
    import os, time
    if os.fork() == 0:
        time.sleep(30)
        os._exit(0)
    return Result(messages)
"""


class Smoke244(unittest.TestCase):
    def run_smoke(self, source: str | None = None, env=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            root = td / "missing-headroom"
            if source is not None:
                root = td / "checkout"
                write_pkg(root, source)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(td / "scratch"),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "HEADROOM_ROOT": str(root),
            }
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "headroom" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(TOKEN), [], "headroom check outlived the smoke")
            return proc.returncode, receipt

    def test_missing_install_exits_2(self):
        code, rec = self.run_smoke()
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not installed", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_keeps_marker_exits_0(self):
        code, rec = self.run_smoke(KEEP)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["verdict"], "PASS")
        self.assertIn("kept the evidence marker", rec["reason"])
        self.assertIn("no token saving measured", rec["reason"])
        self.assertEqual(rec["checks"]["saved"], 0)

    def test_drops_marker_exits_1(self):
        code, rec = self.run_smoke(DROP)
        self.assertEqual(code, 1, rec)
        self.assertIn("dropped the evidence marker", rec["reason"])

    def test_hang_is_killed(self):
        code, rec = self.run_smoke(HANG, {"DOLIOS_XINTAKE_TIMEOUT": "2"})
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])

    def test_grandchild_does_not_survive(self):
        code, rec = self.run_smoke(ORPHAN, {"DOLIOS_XINTAKE_TIMEOUT": "5"})
        self.assertEqual(code, 0, rec)

    def test_bad_timeout_exits_2(self):
        code, rec = self.run_smoke(env={"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])

    def test_real_home_write_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            target = real / ".cache" / "headroom" / "x"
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
            target = real / ".cache" / "headroom" / "token"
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
            "HEADROOM_ROOT": str(root),
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
        )
        receipt_path = td / "r" / "headroom" / "latest.json"
        self.assertTrue(receipt_path.exists(), proc.stdout + proc.stderr)
        self.assertEqual(survivors_of(TOKEN), [])
        return proc.returncode, json.loads(receipt_path.read_text())

    def test_script_never_installs(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in ("pip install", "wget", "curl", "huggingface-cli"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("HEADROOM_OFFLINE", text)


HOME_WRITE = """
class Result:
    def __init__(self, messages):
        self.messages = messages
        self.tokens_saved = 0

def compress(messages, **kwargs):
    p = %r
    open(p, "a").write("x")
    return Result(messages)
"""


if __name__ == "__main__":
    unittest.main()
