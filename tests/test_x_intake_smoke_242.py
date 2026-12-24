"""Entry 242 smoke (NemoChonk Nano): missing weights exit 2, a present GGUF without
llama-server exits 2, --version success still exits 2 because the model is not loaded,
and a failed --version exits 1. No network and no weight load."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_242.py"


def survivors_of(path: str) -> list[int]:
    found = []
    needle = path.encode()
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


class Smoke242(unittest.TestCase):
    def run_smoke(self, env=None, server_text=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(td / "scratch"),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "NEMOCHONK_LLAMA_SERVER": str(td / "missing-llama-server"),
                "NEMOCHONK_GGUF": str(td / "missing.gguf"),
            }
            stub = None
            if server_text is not None:
                stub = td / "llama-server"
                stub.write_text("#!" + sys.executable + "\n" + server_text, encoding="utf-8")
                stub.chmod(0o755)
                env2["NEMOCHONK_LLAMA_SERVER"] = str(stub)
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "nemochonk-nano-95b-a7b" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            if stub is not None:
                self.assertEqual(survivors_of(str(stub)), [], "llama-server stub outlived the smoke")
            return proc.returncode, receipt, real

    def test_weights_missing_exits_2(self):
        code, rec, _real = self.run_smoke()
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not downloaded", rec["reason"])
        self.assertIn("not available", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_weights_present_server_missing_exits_2(self):
        with tempfile.TemporaryDirectory() as td:
            gguf = Path(td) / "model.gguf"
            gguf.write_bytes(b"gguf-bytes")
            code, rec, _real = self.run_smoke({"NEMOCHONK_GGUF": str(gguf)})
        self.assertEqual(code, 2, rec)
        self.assertIn("not available", rec["reason"])
        self.assertIn("not loaded", rec["reason"])
        self.assertNotIn("not downloaded", rec["reason"])
        self.assertEqual(rec["checks"]["gguf_bytes"], len(b"gguf-bytes"))
        self.assertFalse(rec["checks"]["loaded"])

    def test_version_ok_exits_2_model_not_loaded(self):
        with tempfile.TemporaryDirectory() as td:
            gguf = Path(td) / "model.gguf"
            gguf.write_bytes(b"gguf-bytes")
            code, rec, _real = self.run_smoke(
                {"NEMOCHONK_GGUF": str(gguf)},
                server_text='import sys\nassert "--version" in sys.argv\nprint("stub-version")\n',
            )
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertIn("not loaded", rec["reason"])
        self.assertIn("stub-version", rec["checks"]["version"])
        self.assertFalse(rec["checks"]["loaded"])
        self.assertEqual(rec["checks"]["version_rc"], 0)

    def test_version_fail_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            gguf = Path(td) / "model.gguf"
            gguf.write_bytes(b"gguf-bytes")
            code, rec, _real = self.run_smoke(
                {"NEMOCHONK_GGUF": str(gguf)},
                server_text="import sys\nsys.stderr.write('nope\\n')\nraise SystemExit(3)\n",
            )
        self.assertEqual(code, 1, rec)
        self.assertIn("--version failed", rec["reason"])

    def test_hang_is_killed(self):
        with tempfile.TemporaryDirectory() as td:
            gguf = Path(td) / "model.gguf"
            gguf.write_bytes(b"gguf-bytes")
            code, rec, _real = self.run_smoke(
                {"NEMOCHONK_GGUF": str(gguf), "DOLIOS_XINTAKE_TIMEOUT": "2"},
                server_text="import time\ntime.sleep(60)\n",
            )
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])

    def test_grandchild_does_not_survive(self):
        with tempfile.TemporaryDirectory() as td:
            gguf = Path(td) / "model.gguf"
            gguf.write_bytes(b"gguf-bytes")
            code, _rec, _real = self.run_smoke(
                {"NEMOCHONK_GGUF": str(gguf), "DOLIOS_XINTAKE_TIMEOUT": "5"},
                server_text=(
                    "import os, time\n"
                    "if os.fork() == 0:\n"
                    "    time.sleep(30)\n"
                    "    os._exit(0)\n"
                    "print('stub-version')\n"
                ),
            )
        self.assertEqual(code, 2)

    def test_bad_timeout_exits_2(self):
        code, rec, _real = self.run_smoke({"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])

    def test_real_home_write_exits_1(self):
        code, rec, _real = self._home_write(gguf_bytes=b"gguf-bytes", append=False)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_real_home_content_change_exits_1(self):
        code, rec, _real = self._home_write(gguf_bytes=b"gguf-bytes", append=True)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def _home_write(self, gguf_bytes: bytes, append: bool):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            watched = real / ".cache" / "huggingface"
            watched.mkdir(parents=True)
            target = watched / "token"
            if append:
                target.write_text("seed", encoding="utf-8")
            gguf = td / "model.gguf"
            gguf.write_bytes(gguf_bytes)
            stub = td / "llama-server"
            stub.write_text(
                "#!" + sys.executable + "\n"
                "p = %r\n"
                "open(p, 'a').write('x')\n"
                "print('stub-version')\n" % str(target),
                encoding="utf-8",
            )
            stub.chmod(0o755)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(td / "scratch"),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "NEMOCHONK_LLAMA_SERVER": str(stub),
                "NEMOCHONK_GGUF": str(gguf),
            }
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "nemochonk-nano-95b-a7b" / "latest.json"
            self.assertTrue(receipt_path.exists(), proc.stdout + proc.stderr)
            self.assertEqual(survivors_of(str(stub)), [])
            return proc.returncode, json.loads(receipt_path.read_text()), real

    def test_symlink_gguf_is_not_downloaded(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "real.gguf"
            real.write_bytes(b"gguf-bytes")
            link = td / "link.gguf"
            link.symlink_to(real)
            code, rec, _home = self.run_smoke({"NEMOCHONK_GGUF": str(link)})
        self.assertEqual(code, 2, rec)
        self.assertIn("not downloaded", rec["reason"])

    def test_script_never_downloads_or_loads_weights(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in (
            "huggingface-cli",
            "pip install",
            "wget",
            "curl",
            '"-m"',
            "'-m'",
            '"--model"',
            "'--model'",
            '"-ngl"',
        ):
            self.assertNotIn(banned, text, banned)
        self.assertIn('"--version"', text)


if __name__ == "__main__":
    unittest.main()
