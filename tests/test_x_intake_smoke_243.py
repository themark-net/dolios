"""Entry 243 smoke (Tameru): a missing checkout exits 2, and a local compress_context
keeps an evidence marker (exit 0), drops it (exit 1), or grows the input (exit 1).
No network and no install."""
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
SCRIPT = ROOT / "examples/x-intake-local/smoke_243.py"
TOKEN = "DOLIOS-KEEP-243"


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
    pkg = root / "src" / "tameru"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "compress_context.py").write_text(textwrap.dedent(source), encoding="utf-8")


KEEP = """
def compress_context(text, query, ccr=False, citations=False, **kwargs):
    class R:
        pass
    r = R()
    lines = [ln for ln in text.splitlines() if query in ln]
    r.compressed_text = "\\n".join(lines) if lines else text
    r.fail_open = not bool(lines)
    return r
"""

DROP = """
def compress_context(text, query, ccr=False, citations=False, **kwargs):
    class R:
        pass
    r = R()
    r.compressed_text = "routine only"
    r.fail_open = False
    return r
"""

GROW = """
def compress_context(text, query, ccr=False, citations=False, **kwargs):
    class R:
        pass
    r = R()
    r.compressed_text = text + "\\nEXTRA"
    r.fail_open = False
    return r
"""

HANG = """
def compress_context(text, query, ccr=False, citations=False, **kwargs):
    import time
    time.sleep(60)
"""

ORPHAN = """
def compress_context(text, query, ccr=False, citations=False, **kwargs):
    import os, time
    if os.fork() == 0:
        time.sleep(30)
        os._exit(0)
    class R:
        pass
    r = R()
    r.compressed_text = text
    r.fail_open = True
    return r
"""


class Smoke243(unittest.TestCase):
    def run_smoke(self, source: str | None = None, env=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            root = td / "missing-tameru"
            if source is not None:
                root = td / "checkout"
                write_pkg(root, source)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(td / "scratch"),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "TAMERU_ROOT": str(root),
            }
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "tameru-compaction-system" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(TOKEN), [], "tameru check outlived the smoke")
            return proc.returncode, receipt, real

    def test_missing_checkout_exits_2(self):
        code, rec, _real = self.run_smoke()
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not installed", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_keeps_marker_exits_0(self):
        code, rec, _real = self.run_smoke(KEEP)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["verdict"], "PASS")
        self.assertIn("kept the evidence marker", rec["reason"])
        self.assertLess(rec["checks"]["out_len"], rec["checks"]["in_len"])

    def test_drops_marker_exits_1(self):
        code, rec, _real = self.run_smoke(DROP)
        self.assertEqual(code, 1, rec)
        self.assertIn("dropped the evidence marker", rec["reason"])

    def test_grows_input_exits_1(self):
        code, rec, _real = self.run_smoke(GROW)
        self.assertEqual(code, 1, rec)
        self.assertIn("grew the input", rec["reason"])

    def test_hang_is_killed(self):
        code, rec, _real = self.run_smoke(HANG, {"DOLIOS_XINTAKE_TIMEOUT": "2"})
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])

    def test_grandchild_does_not_survive(self):
        code, rec, _real = self.run_smoke(ORPHAN, {"DOLIOS_XINTAKE_TIMEOUT": "5"})
        self.assertEqual(code, 0, rec)

    def test_bad_timeout_exits_2(self):
        code, rec, _real = self.run_smoke(env={"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])

    def test_real_home_write_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            target_parent = real / ".cache" / "tameru"
            target_parent.mkdir(parents=True)
            target = target_parent / "x"
            root = td / "checkout"
            write_pkg(root, HOME_WRITE % str(target))
            code, rec = self._run_at(td, real, root)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_real_home_content_change_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            target = real / ".cache" / "tameru" / "token"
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
            "TAMERU_ROOT": str(root),
        }
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
        )
        receipt_path = td / "r" / "tameru-compaction-system" / "latest.json"
        self.assertTrue(receipt_path.exists(), proc.stdout + proc.stderr)
        self.assertEqual(survivors_of(TOKEN), [])
        return proc.returncode, json.loads(receipt_path.read_text())

    def test_script_never_installs(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in ("pip install", "wget", "curl", "huggingface-cli", "summary_endpoint"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("ccr=False", text)


HOME_WRITE = """
def compress_context(text, query, ccr=False, citations=False, **kwargs):
    p = %r
    open(p, "a").write("x")
    class R:
        pass
    r = R()
    lines = [ln for ln in text.splitlines() if query in ln]
    r.compressed_text = "\\n".join(lines) if lines else text
    r.fail_open = False
    return r
"""


if __name__ == "__main__":
    unittest.main()
