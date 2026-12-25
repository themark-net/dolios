"""Entry 247 smoke (Tencent Hy4.1-Flash): always exit 2. A missing ROCm GGUF
and a present file are both catalog-only. No network and no weight load."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_247.py"


class Smoke247(unittest.TestCase):
    def run_smoke(self, env=None):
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
            }
            env2.update(extra)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=30,
            )
            receipt_path = td / "r" / "tencent-hy4-1-flash" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            return proc.returncode, json.loads(receipt_path.read_text())

    def test_weights_missing_exits_2(self):
        code, rec = self.run_smoke()
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("too big", rec["reason"])
        self.assertIn("no local ROCm GGUF", rec["reason"])
        self.assertNotEqual(code, 0)
        self.assertFalse(rec["checks"]["loaded"])
        self.assertTrue(rec["checks"]["over_vram"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])
        self.assertEqual(rec["checks"]["intake_int4_gib"], 82.58)
        self.assertEqual(rec["checks"]["intake_sage_gib"], 101.45)

    def test_weights_present_still_not_loaded(self):
        def prepare(td, _scratch, extra):
            path = td / "model.gguf"
            path.write_bytes(b"gguf-bytes")
            extra["HY41_GGUF"] = str(path)

        code, rec = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not loaded", rec["reason"])
        self.assertFalse(rec["checks"]["loaded"])
        self.assertEqual(rec["checks"]["gguf_bytes"], len(b"gguf-bytes"))
        self.assertTrue(rec["checks"]["gguf"].endswith("model.gguf"))

    def test_directory_shard_still_not_loaded(self):
        def prepare(td, _scratch, extra):
            shard_dir = td / "shards"
            shard_dir.mkdir()
            (shard_dir / "model-00001.gguf").write_bytes(b"shard-bytes")
            extra["HY41_GGUF"] = str(shard_dir)

        code, rec = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("not loaded", rec["reason"])
        self.assertFalse(rec["checks"]["loaded"])
        self.assertEqual(rec["checks"]["gguf_bytes"], len(b"shard-bytes"))
        self.assertTrue(rec["checks"]["gguf"].endswith("model-00001.gguf"))

    def test_symlink_gguf_is_ignored(self):
        def prepare(td, _scratch, extra):
            real = td / "real.gguf"
            real.write_bytes(b"gguf-bytes")
            link = td / "link.gguf"
            link.symlink_to(real)
            extra["HY41_GGUF"] = str(link)

        code, rec = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("too big", rec["reason"])
        self.assertIn("no local ROCm GGUF", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_safetensors_is_ignored(self):
        def prepare(td, _scratch, extra):
            path = td / "model.safetensors"
            path.write_bytes(b"not-a-gguf")
            extra["HY41_GGUF"] = str(path)

        code, rec = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("no local ROCm GGUF", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertFalse(rec["checks"]["loaded"])

    def test_empty_gguf_is_ignored(self):
        def prepare(td, _scratch, extra):
            path = td / "empty.gguf"
            path.write_bytes(b"")
            extra["HY41_GGUF"] = str(path)

        code, rec = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("no local ROCm GGUF", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])

    def test_explicit_missing_does_not_search_tmp(self):
        def prepare(_td, scratch, extra):
            found = scratch / "tencent-hy4-1-flash"
            found.mkdir()
            (found / "model.gguf").write_bytes(b"gguf-bytes")
            extra["HY41_GGUF"] = str(scratch / "missing.gguf")

        code, rec = self.run_smoke({"_prepare": prepare})
        self.assertEqual(code, 2, rec)
        self.assertIn("too big", rec["reason"])
        self.assertEqual(rec["checks"]["gguf"], "")
        self.assertNotIn("gguf_bytes", rec["checks"])
        self.assertFalse(rec["checks"]["loaded"])

    def test_bad_timeout_exits_2(self):
        code, rec = self.run_smoke({"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2, rec)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_script_never_downloads(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in ("huggingface-cli", "pip install", "wget", "curl", "--model", "subprocess"):
            self.assertNotIn(banned, text, banned)
        self.assertIn("not loaded", text)
        self.assertIn("too big", text)


if __name__ == "__main__":
    unittest.main()
