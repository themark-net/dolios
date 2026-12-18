"""Entry 236 smoke (Sabi-Noema-1.5): a missing fetcher exits 2, a hang and a grandchild are killed,
matching metadata exits 2 because the model is not run, and a bad sha, license, or patch fails.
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
SCRIPT = ROOT / "examples/x-intake-local/smoke_236.py"
PIN = {
    "sha": "87a26989f9ece8fe9fbecc7ebd5d74d12e40f6d0",
    "license": "apache-2.0",
    "has_patch": True,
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
if K.get("bad_json"):
    print("not-json")
    raise SystemExit(0)
payload = json.loads(json.dumps(K["payload"]))
if K.get("sha") is not None:
    payload["sha"] = K["sha"]
if K.get("license") is not None:
    payload["license"] = K["license"]
if K.get("has_patch") is not None:
    payload["has_patch"] = K["has_patch"]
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


class Smoke236(unittest.TestCase):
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
                env2["SABI_NOEMA_FETCH_BIN"] = str(stub_path)
            else:
                env2["SABI_NOEMA_FETCH_BIN"] = str(td / "missing")
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=60,
            )
            receipt_path = td / "r" / "sabi-noema-1-5" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            survivors = survivors_of(str(stub_path))
            self.assertEqual(survivors, [], "sabi-noema-1.5 fetcher outlived the smoke")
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

    def test_match_exits_2(self):
        code, rec = self.run_smoke({})
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not run", rec["reason"])
        self.assertIn("not downloaded", rec["reason"])
        self.assertIn("catalog only", rec["reason"])
        self.assertEqual(rec["checks"]["sha"], PIN["sha"])
        self.assertEqual(rec["checks"]["license"], "apache-2.0")
        self.assertIs(rec["checks"]["has_patch"], True)

    def test_bad_sha_exits_1(self):
        code, rec = self.run_smoke({"sha": "0" * 40})
        self.assertEqual(code, 1, rec)
        self.assertIn("mismatch", rec["reason"])

    def test_bad_license_exits_1(self):
        code, rec = self.run_smoke({"license": "MIT"})
        self.assertEqual(code, 1, rec)
        self.assertIn("license mismatch", rec["reason"])

    def test_missing_patch_exits_1(self):
        code, rec = self.run_smoke({"has_patch": False})
        self.assertEqual(code, 1, rec)
        self.assertIn("patch mismatch", rec["reason"])
        self.assertNotIn("license mismatch", rec["reason"])

    def test_bad_timeout_exits_2(self):
        code, rec = self.run_smoke({}, {"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])

    def test_network_error_exits_2(self):
        code, rec = self.run_smoke({"payload": {"error": "network unreachable", "sha": ""}})
        self.assertEqual(code, 2, rec)
        self.assertIn("error", rec["reason"])
        self.assertNotIn("mismatch", rec["reason"])

    def test_bad_json_exits_2(self):
        code, rec = self.run_smoke({"bad_json": True})
        self.assertEqual(code, 2, rec)
        self.assertIn("JSON parse failed", rec["reason"])

    def test_rate_limit_payload_exits_2(self):
        code, rec = self.run_smoke({
            "payload": {
                "message": "API rate limit exceeded",
                "status": 429,
                "sha": "0" * 40,
                "license": "MIT",
                "has_patch": False,
            },
        })
        self.assertEqual(code, 2, rec)
        self.assertIn("rate limit", rec["reason"])
        self.assertNotIn("mismatch", rec["reason"])

    def test_real_home_write_exits_1(self):
        code, rec = self.run_smoke({"write_rel": ".cache/huggingface/token"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_real_home_content_change_exits_1(self):
        code, rec = self.run_smoke({
            "precreate_rel": ".cache/huggingface/token",
            "write_rel": ".cache/huggingface/token",
        })
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_script_never_runs_upstream_binaries(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in (
            "npx",
            "npm i",
            "npm install",
            "cargo",
            "brew",
            "curl",
            "wget",
            "snapshot_download",
            "huggingface-cli",
            '["llama-cli"',
            "['llama-cli'",
            '["llama-server"',
            "import torch",
            "import transformers",
        ):
            self.assertNotIn(banned, text, banned)


if __name__ == "__main__":
    unittest.main()
