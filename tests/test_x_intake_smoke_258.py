"""Entry 258 smoke (xing4-1-flash): matching metadata exits 2 because the
model is catalog-only (too large for nimo, no llama.cpp GGUF). A pin, license,
or sibling mismatch exits 1. A GGUF sibling at this pin exits 1. A network
error, bad JSON, rate limit, or missing fetcher exits 2. A write under the
real HOME exits 1, including when the child also times out.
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
SCRIPT = ROOT / "examples/x-intake-local/smoke_258.py"
PIN = {
    "model_sha": "52e468606a97542f6811c282a0d0f72f2fb18c17",
    "model_license": "apache-2.0",
    "has_license_file": True,
    "has_config": True,
    "has_modeling": True,
    "has_gguf": False,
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
for key in ("model_sha", "model_license", "has_license_file", "has_config", "has_modeling", "has_gguf"):
    if K.get(key) is not None:
        payload[key] = K[key]
if K.get("drop_gguf"):
    payload.pop("has_gguf", None)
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


class Smoke258(unittest.TestCase):
    def run_smoke(self, knobs=None, env=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "XING41_FETCH_BIN": str(td / "missing-fetch"),
            }
            stub_path = td / "fetch"
            if knobs is not None:
                k = dict(knobs)
                k.setdefault("payload", PIN)
                if "write_rel" in k:
                    k["write"] = str(real / k.pop("write_rel"))
                stub_path.write_text("#!" + sys.executable + "\nK = " + repr(k) + "\n" + STUB, encoding="utf-8")
                stub_path.chmod(0o755)
                env2["XING41_FETCH_BIN"] = str(stub_path)
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=60,
            )
            receipt_path = td / "r" / "xing4-1-flash" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(str(stub_path)), [], "xing4.1-flash fetcher outlived the smoke")
            return proc.returncode, receipt, real

    def test_missing_fetcher_exits_2(self):
        code, rec, _real = self.run_smoke(None)
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not executable", rec["reason"])
        self.assertNotEqual(code, 0)
        self.assertFalse(rec["checks"]["downloaded"])
        self.assertFalse(rec["checks"]["inferred"])
        self.assertFalse(rec["checks"]["ran"])

    def test_match_exits_2_catalog_only(self):
        code, rec, _real = self.run_smoke({})
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("catalog-only", rec["reason"])
        self.assertIn("too large for nimo", rec["reason"])
        self.assertIn("no llama.cpp GGUF", rec["reason"])
        self.assertIn("cannot run here", rec["reason"])
        self.assertIn("I0 awareness", rec["reason"])
        self.assertIn("60 GiB", rec["reason"])
        self.assertIn("not run", rec["reason"])
        self.assertEqual(rec["checks"]["model_sha"], PIN["model_sha"])
        self.assertEqual(rec["checks"]["model_license"], "apache-2.0")
        self.assertTrue(rec["checks"]["has_license_file"])
        self.assertTrue(rec["checks"]["has_config"])
        self.assertTrue(rec["checks"]["has_modeling"])
        self.assertFalse(rec["checks"]["has_gguf"])
        self.assertFalse(rec["checks"]["downloaded"])
        self.assertFalse(rec["checks"]["inferred"])
        self.assertFalse(rec["checks"]["ran"])
        self.assertEqual(rec["entry"], 258)
        self.assertEqual(rec["tool"], "xing4-1-flash")

    def test_sha_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"model_sha": "0" * 40})
        self.assertEqual(code, 1, rec)
        self.assertIn("pin mismatch", rec["reason"])
        self.assertNotIn("license mismatch", rec["reason"])
        self.assertFalse(rec["checks"]["downloaded"])

    def test_license_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"model_license": "mit"})
        self.assertEqual(code, 1, rec)
        self.assertIn("license mismatch", rec["reason"])
        self.assertNotIn("pin mismatch", rec["reason"])

    def test_missing_modeling_exits_1(self):
        code, rec, _real = self.run_smoke({"has_modeling": False})
        self.assertEqual(code, 1, rec)
        self.assertIn("sibling mismatch", rec["reason"])
        self.assertIn("modeling_xing4_1_flash.py", rec["reason"])

    def test_gguf_sibling_exits_1(self):
        code, rec, _real = self.run_smoke({"has_gguf": True})
        self.assertEqual(code, 1, rec)
        self.assertIn("GGUF", rec["reason"])
        self.assertNotIn("catalog-only", rec["reason"])
        self.assertNotEqual(code, 0)

    def test_missing_gguf_flag_exits_1(self):
        code, rec, _real = self.run_smoke({"drop_gguf": True})
        self.assertEqual(code, 1, rec)
        self.assertIn("GGUF", rec["reason"])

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
                "has_gguf": True,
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
                "model_license": "mit",
                "has_gguf": True,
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
        self.assertFalse(rec["checks"]["ran"])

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
        self.assertIn('PIN_MODEL_REPO = "XingChen-AGI/Xing4.1-Flash"', text)
        self.assertIn("catalog-only", text)
        self.assertIn("no llama.cpp GGUF", text)
        self.assertIn("60 GiB", text)
        self.assertIn("run_isolated", text)
        self.assertNotIn("Authorization", text)


if __name__ == "__main__":
    unittest.main()
