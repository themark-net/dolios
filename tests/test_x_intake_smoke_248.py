"""Entry 248 smoke (Dory2.0-4B): exit 2 when the GGUF or a Dory2.0-capable
llama-server is absent. A capable binary still does not load the model.
A failed --version exits 1. A write under the real HOME exits 1, including
when the child also times out. No network and no weight load."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_248.py"

CAPABLE = (
    'MARKER = "dory2"\n'
    "import sys\n"
    'assert sys.argv[1:] == ["--version"], sys.argv\n'
    'print("dory2-stub")\n'
)
STOCK = (
    "import sys\n"
    'assert sys.argv[1:] == ["--version"], sys.argv\n'
    'print("stub-version")\n'
)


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


class Smoke248(unittest.TestCase):
    def run_smoke(self, env=None, server_text=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            scratch = td / "scratch"
            scratch.mkdir()
            extra = dict(env or {})
            prepare = extra.pop("_prepare", None)
            if prepare is not None:
                prepare(td, scratch, extra)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(scratch),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "DORY2_LLAMA_SERVER": str(td / "missing-llama-server"),
                "DORY2_GGUF": str(td / "missing.gguf"),
            }
            stub = None
            if server_text is not None:
                stub = td / "llama-server"
                stub.write_text("#!" + sys.executable + "\n" + server_text, encoding="utf-8")
                stub.chmod(0o755)
                env2["DORY2_LLAMA_SERVER"] = str(stub)
            for key, value in extra.items():
                if value is None:
                    env2.pop(key, None)
                else:
                    env2[key] = value
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "dory2-0-4b" / "latest.json"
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
        self.assertIn("not on this machine", rec["reason"])
        self.assertIn("not available", rec["reason"])
        self.assertNotIn("too big", rec["reason"])
        self.assertNotEqual(code, 0)
        self.assertFalse(rec["checks"]["loaded"])
        self.assertTrue(rec["checks"]["fits_carveout"])
        self.assertFalse(rec["checks"]["dory2_capable"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])
        self.assertEqual(
            set(rec["checks"]["host_caps"]),
            {"rocm_kfd", "vulkan_dri", "machine"},
        )
        self.assertIsInstance(rec["checks"]["host_caps"]["rocm_kfd"], bool)
        self.assertIsInstance(rec["checks"]["host_caps"]["vulkan_dri"], bool)

    def test_weights_present_server_missing_exits_2(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not available", rec["reason"])
        self.assertIn("not loaded", rec["reason"])
        self.assertNotIn("not on this machine", rec["reason"])
        self.assertEqual(rec["checks"]["gguf_bytes"], len(b"gguf-bytes"))
        self.assertFalse(rec["checks"]["loaded"])
        self.assertFalse(rec["checks"]["dory2_capable"])
        self.assertNotIn("version", rec["checks"])

    def test_stock_server_not_capable_exits_2(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke({"_prepare": prepare}, server_text=STOCK)
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertIn("not Dory2.0-capable", rec["reason"])
        self.assertIn("not loaded", rec["reason"])
        self.assertIn("32766", rec["reason"])
        self.assertIn("stub-version", rec["checks"]["version"])
        self.assertEqual(rec["checks"]["version_rc"], 0)
        self.assertFalse(rec["checks"]["dory2_capable"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_capable_server_still_not_loaded(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke({"_prepare": prepare}, server_text=CAPABLE)
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("Dory2.0-capable", rec["reason"])
        self.assertIn("not loaded", rec["reason"])
        self.assertIn("no inference", rec["reason"])
        self.assertNotIn("not Dory2.0-capable", rec["reason"])
        self.assertTrue(rec["checks"]["dory2_capable"])
        self.assertFalse(rec["checks"]["loaded"])
        self.assertIn("dory2-stub", rec["checks"]["version"])
        self.assertEqual(rec["checks"]["version_rc"], 0)

    def test_version_fail_exits_1(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke(
            {"_prepare": prepare},
            server_text="import sys\nsys.stderr.write('nope\\n')\nraise SystemExit(3)\n",
        )
        self.assertEqual(code, 1, rec)
        self.assertIn("--version failed", rec["reason"])
        self.assertEqual(rec["checks"]["version_rc"], 3)
        self.assertFalse(rec["checks"]["loaded"])

    def test_capable_binary_that_crashes_exits_1(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke(
            {"_prepare": prepare},
            server_text='MARKER = "dory2"\nimport sys\nsys.stderr.write("nope\\n")\nraise SystemExit(3)\n',
        )
        self.assertEqual(code, 1, rec)
        self.assertIn("--version failed", rec["reason"])
        self.assertNotIn("not Dory2.0-capable", rec["reason"])
        self.assertTrue(rec["checks"]["dory2_capable"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_hang_is_killed(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke(
            {"_prepare": prepare, "DOLIOS_XINTAKE_TIMEOUT": "2"},
            server_text="import time\ntime.sleep(60)\n",
        )
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_grandchild_does_not_survive(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(path)

        code, _rec, _real = self.run_smoke(
            {"_prepare": prepare, "DOLIOS_XINTAKE_TIMEOUT": "5"},
            server_text=(
                "import os, time\n"
                "if os.fork() == 0:\n"
                "    time.sleep(30)\n"
                "    os._exit(0)\n"
                'print("stub-version")\n'
            ),
        )
        self.assertEqual(code, 2)

    def test_home_write_exits_1(self):
        code, rec, _real = self._home_write(sleep=False)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])
        self.assertIn("home_sig", rec["checks"])

    def test_home_write_during_timeout_exits_1(self):
        code, rec, _real = self._home_write(sleep=True)
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])
        self.assertNotIn("timeout", rec["reason"])

    def _home_write(self, sleep: bool):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            watched = real / ".cache" / "huggingface"
            watched.mkdir(parents=True)
            target = watched / "token"
            gguf = td / "model.gguf"
            gguf.write_bytes(b"gguf-bytes")
            stub = td / "llama-server"
            body = "p = %r\nopen(p, 'a').write('x')\n" % str(target)
            if sleep:
                body += "import time\ntime.sleep(60)\n"
            else:
                body += "print('stub-version')\n"
            stub.write_text("#!" + sys.executable + "\n" + body, encoding="utf-8")
            stub.chmod(0o755)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_TMP": str(td / "scratch"),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "DORY2_LLAMA_SERVER": str(stub),
                "DORY2_GGUF": str(gguf),
            }
            if sleep:
                env2["DOLIOS_XINTAKE_TIMEOUT"] = "2"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "dory2-0-4b" / "latest.json"
            self.assertTrue(receipt_path.exists(), proc.stdout + proc.stderr)
            self.assertEqual(survivors_of(str(stub)), [])
            return proc.returncode, json.loads(receipt_path.read_text()), real

    def test_symlink_gguf_is_ignored(self):
        def prepare(td, _scratch, extra):
            real = td / "real.gguf"
            real.write_bytes(b"gguf-bytes")
            link = td / "link.gguf"
            link.symlink_to(real)
            extra["DORY2_GGUF"] = str(link)

        code, rec, _real = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not on this machine", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_safetensors_is_ignored(self):
        def prepare(td, _scratch, extra):
            path = td / "model.safetensors"
            path.write_bytes(b"not-a-gguf")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not on this machine", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertFalse(rec["checks"]["loaded"])

    def test_empty_gguf_is_ignored(self):
        def prepare(td, _scratch, extra):
            path = td / "empty.gguf"
            path.write_bytes(b"")
            extra["DORY2_GGUF"] = str(path)

        code, rec, _real = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not on this machine", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])

    def test_explicit_missing_does_not_search_tmp(self):
        def prepare(_td, scratch, extra):
            found = scratch / "dory2-0-4b"
            found.mkdir()
            (found / "model.gguf").write_bytes(b"gguf-bytes")
            extra["DORY2_GGUF"] = str(scratch / "missing.gguf")

        code, rec, _real = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not on this machine", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_directory_shard_still_not_loaded(self):
        def prepare(td, _scratch, extra):
            shard_dir = td / "shards"
            shard_dir.mkdir()
            (shard_dir / "model-00001.gguf").write_bytes(b"shard-bytes")
            extra["DORY2_GGUF"] = str(shard_dir)

        code, rec, _real = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not loaded", rec["reason"])
        self.assertFalse(rec["checks"]["loaded"])
        self.assertEqual(rec["checks"]["gguf_bytes"], len(b"shard-bytes"))
        self.assertTrue(rec["checks"]["gguf"].endswith("model-00001.gguf"))

    def test_tmp_search_finds_gguf_and_does_not_load(self):
        def prepare(_td, scratch, _extra):
            found = scratch / "dory2-0-4b"
            found.mkdir()
            (found / "NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf").write_bytes(b"gguf-bytes")

        code, rec, _real = self.run_smoke({"_prepare": prepare, "DORY2_GGUF": None})
        self.assertEqual(code, 2, rec)
        self.assertIn("not loaded", rec["reason"])
        self.assertIn("not available", rec["reason"])
        self.assertEqual(rec["checks"]["gguf_bytes"], len(b"gguf-bytes"))
        self.assertTrue(rec["checks"]["gguf"].endswith("NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf"))
        self.assertFalse(rec["checks"]["loaded"])

    def test_bad_timeout_exits_2(self):
        code, rec, _real = self.run_smoke({"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2, rec)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_script_never_downloads_or_loads_weights(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in (
            "huggingface-cli",
            "pip install",
            "wget",
            "curl",
            "subprocess.run",
            "os.system",
            '"--model"',
            "'--model'",
            '"-ngl"',
            "'-ngl'",
        ):
            self.assertNotIn(banned, text, banned)
        self.assertIn('cmd = [server, "--version"]', text)
        self.assertIn("not loaded", text)
        self.assertIn("run_isolated", text)


if __name__ == "__main__":
    unittest.main()
