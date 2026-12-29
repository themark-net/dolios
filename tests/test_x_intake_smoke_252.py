"""Entry 252 smoke (Loyal 6GB): matching metadata exits 2 because no weights
are downloaded and no inference runs. A pin or license mismatch exits 1.
A missing sibling exits 1. A network error, bad JSON, rate limit, or missing
fetcher exits 2. A write under the real HOME exits 1, including when the
child also times out. No network: every test uses a stub fetcher."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_252.py"
PIN = {
    "model_sha": "5a1e0aadca6e25468146e0ef18e1f191102de693",
    "model_license": "apache-2.0",
    "has_license_file": True,
    "has_gguf": True,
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
for key in ("model_sha", "model_license", "has_license_file", "has_gguf", "has_patch"):
    if K.get(key) is not None:
        payload[key] = K[key]
print(json.dumps(payload))
"""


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


class Smoke252(unittest.TestCase):
    def run_smoke(self, knobs=None, env=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "LOYAL6GB_FETCH_BIN": str(td / "missing-fetch"),
            }
            stub_path = td / "fetch"
            if knobs is not None:
                k = dict(knobs)
                k.setdefault("payload", PIN)
                if "write_rel" in k:
                    k["write"] = str(real / k.pop("write_rel"))
                stub_path.write_text("#!" + sys.executable + "\nK = " + repr(k) + "\n" + STUB, encoding="utf-8")
                stub_path.chmod(0o755)
                env2["LOYAL6GB_FETCH_BIN"] = str(stub_path)
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=60,
            )
            receipt_path = td / "r" / "loyal-6gb" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(str(stub_path)), [], "loyal-6gb fetcher outlived the smoke")
            return proc.returncode, receipt, real

    def test_missing_fetcher_exits_2(self):
        code, rec, _real = self.run_smoke(None)
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not executable", rec["reason"])
        self.assertNotEqual(code, 0)
        self.assertFalse(rec["checks"]["downloaded"])
        self.assertFalse(rec["checks"]["inferred"])

    def test_match_exits_2(self):
        code, rec, _real = self.run_smoke({})
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("no weights downloaded", rec["reason"])
        self.assertIn("no inference", rec["reason"])
        self.assertIn("I0 awareness", rec["reason"])
        self.assertEqual(rec["checks"]["model_sha"], PIN["model_sha"])
        self.assertEqual(rec["checks"]["model_license"], "apache-2.0")
        self.assertTrue(rec["checks"]["has_license_file"])
        self.assertTrue(rec["checks"]["has_gguf"])
        self.assertTrue(rec["checks"]["has_patch"])
        self.assertFalse(rec["checks"]["downloaded"])
        self.assertFalse(rec["checks"]["inferred"])
        self.assertEqual(rec["entry"], 252)
        self.assertEqual(rec["tool"], "loyal-6gb")

    def test_model_pin_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"model_sha": "f" * 40})
        self.assertEqual(code, 1, rec)
        self.assertIn("pin mismatch", rec["reason"])
        self.assertNotIn("license mismatch", rec["reason"])
        self.assertFalse(rec["checks"]["downloaded"])

    def test_model_license_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"model_license": "mit"})
        self.assertEqual(code, 1, rec)
        self.assertIn("license mismatch", rec["reason"])
        self.assertNotIn("pin mismatch", rec["reason"])

    def test_license_file_missing_exits_1(self):
        code, rec, _real = self.run_smoke({"has_license_file": False})
        self.assertEqual(code, 1, rec)
        self.assertIn("LICENSE", rec["reason"])
        self.assertIn("not in siblings", rec["reason"])
        self.assertFalse(rec["checks"]["has_license_file"])

    def test_gguf_missing_exits_1(self):
        code, rec, _real = self.run_smoke({"has_gguf": False})
        self.assertEqual(code, 1, rec)
        self.assertIn("loyal-6gb.gguf", rec["reason"])
        self.assertIn("not in siblings", rec["reason"])
        self.assertFalse(rec["checks"]["has_gguf"])

    def test_patch_missing_exits_1(self):
        code, rec, _real = self.run_smoke({"has_patch": False})
        self.assertEqual(code, 1, rec)
        self.assertIn("runtime/llama-cpp-explicit-post.patch", rec["reason"])
        self.assertIn("not in siblings", rec["reason"])
        self.assertFalse(rec["checks"]["has_patch"])

    def test_network_error_exits_2(self):
        code, rec, _real = self.run_smoke({"payload": {"error": "network unreachable", "model_sha": ""}})
        self.assertEqual(code, 2, rec)
        self.assertIn("error", rec["reason"])
        self.assertNotIn("mismatch", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_bad_json_exits_2(self):
        code, rec, _real = self.run_smoke({"bad_json": True})
        self.assertEqual(code, 2, rec)
        self.assertIn("JSON parse failed", rec["reason"])

    def test_rate_limit_payload_exits_2(self):
        code, rec, _real = self.run_smoke({
            "payload": {
                "message": "API rate limit exceeded",
                "status": 429,
                "model_sha": "0" * 40,
                "model_license": "mit",
            },
        })
        self.assertEqual(code, 2, rec)
        self.assertIn("rate limit", rec["reason"])
        self.assertNotIn("mismatch", rec["reason"])

    def test_http_403_is_not_a_pin_mismatch(self):
        code, rec, _real = self.run_smoke({
            "payload": {
                "message": "forbidden",
                "status": 403,
                "model_sha": "0" * 40,
                "model_license": "gpl-3.0",
            },
        })
        self.assertEqual(code, 2, rec)
        self.assertIn("rate limit", rec["reason"])
        self.assertNotIn("mismatch", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_bad_timeout_exits_2(self):
        code, rec, _real = self.run_smoke({}, {"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2, rec)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_hang_is_killed(self):
        code, rec, _real = self.run_smoke({"hang": True}, {"DOLIOS_XINTAKE_TIMEOUT": "2"})
        self.assertEqual(code, 2, rec)
        self.assertIn("timeout after 2s", rec["reason"])
        self.assertFalse(rec["checks"]["inferred"])

    def test_grandchild_does_not_survive(self):
        code, _rec, _real = self.run_smoke({"orphan": True}, {"DOLIOS_XINTAKE_TIMEOUT": "5"})
        self.assertEqual(code, 2)

    def test_home_write_exits_1(self):
        code, rec, _real = self.run_smoke({"write_rel": ".cache/huggingface/token"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])
        self.assertIn("home_sig", rec["checks"])

    def test_home_write_during_timeout_exits_1(self):
        code, rec, _real = self.run_smoke(
            {"write_rel": ".cache/llama.cpp/token", "hang": True},
            {"DOLIOS_XINTAKE_TIMEOUT": "2"},
        )
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])
        self.assertNotIn("timeout", rec["reason"])

    def test_script_never_downloads_or_builds(self):
        text = SCRIPT.read_text(encoding="utf-8")
        for banned in (
            "huggingface-cli",
            "pip install",
            "wget",
            "curl",
            "subprocess.run",
            "os.system",
            "cargo build",
            "npm",
            "brew",
        ):
            self.assertNotIn(banned, text, banned)
        self.assertIn("https://huggingface.co/api/models/{PIN_MODEL_REPO}", text)
        self.assertIn('PIN_MODEL_REPO = "LoyalAI/loyal-6gb"', text)
        self.assertIn("no weights downloaded", text)
        self.assertIn("no inference", text)
        self.assertIn("run_isolated", text)
        self.assertNotIn("Authorization", text)
        self.assertNotIn("api.github.com", text)


if __name__ == "__main__":
    unittest.main()
