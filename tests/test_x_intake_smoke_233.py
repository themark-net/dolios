"""Entry 233 smoke (Clef-2): a missing fetcher exits 2, a hang and a grandchild are killed,
matching revision metadata exits 2 because the weights are over the nimo budget, and a bad sha fails.
No network: every test uses a stub fetcher."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_233.py"
PIN = {
    "sha": '0fe0dd34811ce7402715d7f37ea48ae3147394df',
    "total_bytes": 113870203964,
    "files": 50,
    "shards": 33,
    "license": "apache-2.0",
    "gated": False,
    "custom_code": True,
}

STUB = r"""
import json, os, sys, time
if K.get("orphan"):
    if os.fork() == 0:
        time.sleep(30)
        os._exit(0)
    os._exit(0)
if K.get("write"):
    p = K["write"]
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "a").write("x")
if K.get("hang"):
    time.sleep(60)
payload = json.loads(json.dumps(K["payload"]))
if K.get("sha") is not None:
    payload["sha"] = K["sha"]
print(json.dumps(payload))
"""


def survivors_of(path: str) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if path.encode() in argv:
            found.append(int(entry.name))
            try:
                os.kill(int(entry.name), 9)
            except OSError:
                pass
    return found


class Smoke233(unittest.TestCase):
    def run_smoke(self, knobs=None, env=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            env2 = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(real),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
            }
            stub_path = td / "fetch"
            if knobs is not None:
                k = dict(knobs)
                k.setdefault("payload", PIN)
                if "write_rel" in k:
                    k["write"] = str(real / k.pop("write_rel"))
                if "precreate_rel" in k:
                    pre = real / k.pop("precreate_rel")
                    pre.parent.mkdir(parents=True, exist_ok=True)
                    pre.write_text("seed")
                stub_path.write_text("#!" + sys.executable + "\nK = " + repr(k) + "\n" + STUB, encoding="utf-8")
                stub_path.chmod(0o755)
                env2["CLEF2_FETCH_BIN"] = str(stub_path)
            else:
                env2["CLEF2_FETCH_BIN"] = str(td / "missing")
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=60,
            )
            receipt_path = td / "r" / 'clef-2' / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            survivors = survivors_of(str(stub_path))
            self.assertEqual(survivors, [], "clef-2 fetcher outlived the smoke")
            return proc.returncode, receipt

    def test_missing_fetcher_exits_2(self):
        code, rec = self.run_smoke(None)
        self.assertEqual(code, 2)
        self.assertIn("not executable", rec["reason"])

    def test_hang_is_killed(self):
        code, rec = self.run_smoke({"hang": True}, {"DOLIOS_XINTAKE_TIMEOUT": "2"})
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])

    def test_grandchild_does_not_survive(self):
        code, _rec = self.run_smoke({"orphan": True}, {"DOLIOS_XINTAKE_TIMEOUT": "5"})
        self.assertEqual(code, 2)

    def test_match_over_budget_exits_2(self):
        code, rec = self.run_smoke({})
        self.assertEqual(code, 2, rec)
        self.assertIn("over the nimo 64 GiB VRAM budget", rec["reason"])
        self.assertIn("not downloaded", rec["reason"])
        self.assertEqual(rec["checks"]["total_bytes"], 113870203964)
        self.assertFalse(rec["checks"]["fits_nimo_vram"])
        self.assertEqual(rec["checks"]["ram_vram_headroom_bytes"], 132524449792 - 113870203964)

    def test_match_under_budget_still_exits_2(self):
        payload = dict(PIN, total_bytes=54989897247)
        code, rec = self.run_smoke({"payload": payload})
        self.assertEqual(code, 2, rec)
        self.assertTrue(rec["checks"]["fits_nimo_vram"])
        self.assertIn("catalog-only", rec["reason"])

    def test_missing_size_exits_2(self):
        code, rec = self.run_smoke({"payload": dict(PIN, total_bytes=0)})
        self.assertEqual(code, 2, rec)
        self.assertIn("size missing", rec["reason"])

    def test_bad_sha_exits_1(self):
        code, rec = self.run_smoke({"sha": "0" * 40})
        self.assertEqual(code, 1, rec)
        self.assertIn("mismatch", rec["reason"])

    def test_bad_timeout_exits_2(self):
        code, rec = self.run_smoke({}, {"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])

    def test_fetch_error_payload_exits_2(self):
        code, rec = self.run_smoke({"payload": {"error": "boom", "sha": ""}})
        self.assertEqual(code, 2, rec)
        self.assertIn("error", rec["reason"])

    def test_real_home_write_exits_1(self):
        code, rec = self.run_smoke({"write_rel": ".cache/huggingface/hub/models--Cloudflare--clef-2/x"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_real_home_content_change_exits_1(self):
        code, rec = self.run_smoke({"precreate_rel": ".cache/huggingface/token", "write_rel": ".cache/huggingface/token"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_script_never_imports_weights_stack(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in ("import torch", "import transformers", "huggingface_hub", "snapshot_download", "trust_remote_code"):
            self.assertNotIn(banned, text)


if __name__ == "__main__":
    unittest.main()
