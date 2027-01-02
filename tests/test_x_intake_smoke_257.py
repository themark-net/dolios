"""Entry 257 smoke (unsloth-studio): matching metadata exits 2 because it
is not run. A pin or license mismatch exits 1. A network error, bad JSON,
rate limit, or missing fetcher exits 2. A write under the real HOME exits 1,
including when the child also times out. A console script in a lane virtualenv
is recorded and not executed. No network: every test uses a stub fetcher."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_257.py"
PIN = {
    "code_sha": "364199c2eee65a8acae1249980c38d9d84bf4988",
    "code_type": "commit",
    "code_license": "Apache-2.0",
    "default_branch": "main",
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
for key in ("code_sha", "code_type", "code_license", "default_branch"):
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


def _plant(path: Path, marker: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!" + sys.executable + "\nopen(%r, 'w').write('ran\\n')\n" % str(marker),
        encoding="utf-8",
    )
    path.chmod(0o755)


class Smoke257(unittest.TestCase):
    def run_smoke(self, knobs=None, env=None, layout=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            marker = real / "ran-marker"
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "UNSLOTH_FETCH_BIN": str(td / "missing-fetch"),
            }
            develop = real / ("DEV" + "ELOP")
            if layout == "root":
                root = real / "venvroot"
                _plant(root / ".venv" / "bin" / "unsloth", marker)
                env2["UNSLOTH_VENV_ROOT"] = str(root)
            elif layout == "root-missing":
                env2["UNSLOTH_VENV_ROOT"] = str(real / "missing-root")
                _plant(develop / "dolios" / "tmp" / "lane" / ".venv" / "bin" / "unsloth", marker)
            elif layout == "primary":
                _plant(develop / "dolios" / ".venv" / "bin" / "unsloth", marker)
            elif layout == "lane":
                _plant(develop / "dolios" / "tmp" / "lane" / ".venv" / "bin" / "unsloth", marker)
            elif layout is not None:
                raise AssertionError(layout)
            stub_path = td / "fetch"
            if knobs is not None:
                k = dict(knobs)
                k.setdefault("payload", PIN)
                if "write_rel" in k:
                    k["write"] = str(real / k.pop("write_rel"))
                stub_path.write_text("#!" + sys.executable + "\nK = " + repr(k) + "\n" + STUB, encoding="utf-8")
                stub_path.chmod(0o755)
                env2["UNSLOTH_FETCH_BIN"] = str(stub_path)
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=60,
            )
            receipt_path = td / "r" / "unsloth-studio" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(str(stub_path)), [], "unsloth fetcher outlived the smoke")
            self.assertFalse(marker.exists(), "unsloth CLI was executed")
            return proc.returncode, receipt, real

    def test_missing_fetcher_exits_2(self):
        code, rec, _real = self.run_smoke(None)
        self.assertEqual(code, 2, rec)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not executable", rec["reason"])
        self.assertNotEqual(code, 0)
        self.assertFalse(rec["checks"]["installed"])
        self.assertFalse(rec["checks"]["ran"])

    def test_match_exits_2(self):
        code, rec, _real = self.run_smoke({})
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertEqual(rec["verdict"], "FAIL_CANNOT_RUN_HERE")
        self.assertIn("not installed", rec["reason"])
        self.assertIn("not run", rec["reason"])
        self.assertIn("cannot run here", rec["reason"])
        self.assertIn("I0 awareness", rec["reason"])
        self.assertEqual(rec["checks"]["code_sha"], PIN["code_sha"])
        self.assertEqual(rec["checks"]["code_type"], "commit")
        self.assertEqual(rec["checks"]["code_license"], "Apache-2.0")
        self.assertEqual(rec["checks"]["default_branch"], "main")
        self.assertFalse(rec["checks"]["installed"])
        self.assertFalse(rec["checks"]["ran"])
        self.assertEqual(rec["checks"]["cli_path"], "")
        self.assertEqual(rec["entry"], 257)
        self.assertEqual(rec["tool"], "unsloth-studio")

    def test_lane_cli_is_recorded_and_not_run(self):
        code, rec, _real = self.run_smoke({}, layout="lane")
        self.assertEqual(code, 2, rec)
        self.assertNotEqual(code, 0)
        self.assertTrue(rec["checks"]["installed"])
        self.assertFalse(rec["checks"]["ran"])
        self.assertTrue(rec["checks"]["cli_path"].endswith("/.venv/bin/unsloth"))
        self.assertIn("present", rec["reason"])
        self.assertIn("not run", rec["reason"])
        self.assertNotIn("not installed", rec["reason"])

    def test_primary_checkout_cli_is_ignored(self):
        code, rec, _real = self.run_smoke({}, layout="primary")
        self.assertEqual(code, 2, rec)
        self.assertFalse(rec["checks"]["installed"])
        self.assertEqual(rec["checks"]["cli_path"], "")
        self.assertIn("not installed", rec["reason"])

    def test_explicit_venv_root_does_not_fall_through(self):
        code, rec, _real = self.run_smoke({}, layout="root-missing")
        self.assertEqual(code, 2, rec)
        self.assertFalse(rec["checks"]["installed"])
        self.assertEqual(rec["checks"]["cli_path"], "")
        self.assertIn("not a directory", rec["checks"]["cli_note"])

    def test_explicit_venv_root_is_recorded_and_not_run(self):
        code, rec, _real = self.run_smoke({}, layout="root")
        self.assertEqual(code, 2, rec)
        self.assertTrue(rec["checks"]["installed"])
        self.assertFalse(rec["checks"]["ran"])
        self.assertIn("present", rec["reason"])
        self.assertNotIn("not installed", rec["reason"])

    def test_code_pin_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"code_sha": "0" * 40})
        self.assertEqual(code, 1, rec)
        self.assertIn("pin mismatch", rec["reason"])
        self.assertNotIn("license mismatch", rec["reason"])
        self.assertFalse(rec["checks"]["ran"])

    def test_branch_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"default_branch": "dev"})
        self.assertEqual(code, 1, rec)
        self.assertIn("pin mismatch", rec["reason"])

    def test_code_type_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"code_type": "tag"})
        self.assertEqual(code, 1, rec)
        self.assertIn("pin mismatch", rec["reason"])

    def test_code_license_mismatch_exits_1(self):
        code, rec, _real = self.run_smoke({"code_license": "MIT"})
        self.assertEqual(code, 1, rec)
        self.assertIn("license mismatch", rec["reason"])
        self.assertNotIn("pin mismatch", rec["reason"])

    def test_network_error_exits_2(self):
        code, rec, _real = self.run_smoke({"payload": {"error": "network unreachable", "code_sha": ""}})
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
                "code_sha": "0" * 40,
                "code_license": "MIT",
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
                "code_sha": "0" * 40,
                "code_license": "MIT",
                "code_type": "blob",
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
        code, rec, _real = self.run_smoke({"write_rel": ".cache/pip/token"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])
        self.assertIn("home_sig", rec["checks"])

    def test_home_write_during_timeout_exits_1(self):
        code, rec, _real = self.run_smoke(
            {"write_rel": ".cache/uv/token", "hang": True},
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
        self.assertIn("https://api.github.com/repos/{PIN_CODE_REPO}", text)
        self.assertIn('PIN_CODE_REPO = "unslothai/unsloth"', text)
        self.assertIn("not installed", text)
        self.assertIn("not run", text)
        self.assertIn("run_isolated", text)
        self.assertIn('"DEV" + "ELOP"', text)
        self.assertNotIn("~/" + ("DEV" + "ELOP"), text)
        self.assertNotIn("Authorization", text)
        self.assertNotIn("huggingface.co", text)


if __name__ == "__main__":
    unittest.main()
