"""Entry 231 smoke (auto-hillclimb): missing uv/python3.12/git and clone, sync or pin problems exit 2; the offline
replay passes only on rc 0 plus "reproduces the record: yes"; a "NO", a non-zero exit, a hang, a tracked-file change
or a real-HOME write fail; no API key reaches a child. All tools are stubs: no network, no real uv."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/x-intake-local/smoke_231.py"
PIN = "1da494de0621c10528195fbbfa1a4795b098dad3"
YES = "the recorded rule reproduces the record: yes"

# Stub git: K = knobs. git never runs under bwrap. A replay leaves .replayed in the clone for dirty_after.
GIT = r"""
import os, sys
a = sys.argv[1:]
C = "."
if a and a[0] == "-C":
    C = a[1]
    a = a[2:]
if a[0] == "clone":
    if K.get("clone_rc"):
        sys.exit(K["clone_rc"])
    os.makedirs(a[-1], exist_ok=True)
    sys.exit(0)
if a[0] == "rev-parse":
    print(K.get("head", PIN)); sys.exit(0)
if a[0] == "status":
    marker = os.path.join(C, ".replayed")
    if K.get("dirty_before") or (K.get("dirty_after") and os.path.exists(marker)):
        print(" M examples/hermes_preflight_1/run/ledger.jsonl")
    sys.exit(0)
sys.exit(0)
"""

# Stub uv: sync and run. Records the env it saw (sync runs without bwrap, so D is writable).
UV = r"""
import json, os, sys, time
a = sys.argv[1:]
if a[0] == "sync":
    open(os.path.join(D, "sync_env.json"), "w").write(json.dumps(dict(os.environ)))
    if K.get("write"):
        os.makedirs(os.path.dirname(K["write"]), exist_ok=True)
        open(K["write"], "a").write("x")
    sys.exit(K.get("sync_rc", 0))
if a[0] == "run":
    open(".replayed", "w").write("1")  # cwd is the clone, writable under bwrap
    open(os.path.join(os.environ["HOME"], "run_env.json"), "w").write(json.dumps(dict(os.environ)))
    if K.get("orphan"):
        if os.fork() == 0:
            time.sleep(30)
            os._exit(0)
    if K.get("hang"):
        time.sleep(60)
    print(K.get("out", "the recorded rule reproduces the record: yes"))
    sys.exit(K.get("run_rc", 0))
sys.exit(3)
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


class Smoke231(unittest.TestCase):
    def run_smoke(self, knobs=None, env=None, drop=(), staged=True):
        k = dict(knobs or {})
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            real = td / "realhome"
            real.mkdir()
            state = td / "state"
            state.mkdir()
            if "write_rel" in k:
                k["write"] = str(real / k.pop("write_rel"))
            if "precreate_rel" in k:
                pre = real / k.pop("precreate_rel")
                pre.parent.mkdir(parents=True, exist_ok=True)
                pre.write_text("seed")
            head = "#!" + sys.executable + "\nK = " + repr(k) + "\nD = " + repr(str(state)) + "\nPIN = " + repr(PIN) + "\n"
            stubs = {}
            for name, src in (("git", GIT), ("uv", UV), ("python3.12", "import sys\nsys.exit(0)\n")):
                p = td / ("stub-" + name)
                p.write_text(head + src, encoding="utf-8")
                p.chmod(0o755)
                stubs[name] = str(p)
            env2 = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(real),
                "DOLIOS_SMOKE_RECEIPT_DIR": str(td / "r"),
                "DOLIOS_TMP": str(td / "dt"),
                "UV_BIN": stubs["uv"],
                "PYTHON312_BIN": stubs["python3.12"],
                "GIT_BIN": stubs["git"],
                "ANTHROPIC_API_KEY": "sk-should-not-leak",
                "GH_TOKEN": "ghp-should-not-leak",
            }
            if staged:
                clone = td / "clone"
                clone.mkdir()
                env2["AUTO_HILLCLIMB_DIR"] = str(clone)
            for key in drop:
                env2[key] = str(td / "missing")
            env2.update(env or {})
            proc = subprocess.run(
                [sys.executable, str(SCRIPT)], env=env2, capture_output=True, text=True, timeout=90,
            )
            receipt_path = td / "r" / "auto-hillclimb" / "latest.json"
            if not receipt_path.exists():
                self.fail("smoke wrote no receipt: rc=%s out=%r err=%r" % (proc.returncode, proc.stdout, proc.stderr))
            receipt = json.loads(receipt_path.read_text())
            self.assertEqual(survivors_of(stubs["uv"]), [], "uv child outlived the smoke")
            sync_env = state / "sync_env.json"
            receipt["_sync_env"] = json.loads(sync_env.read_text()) if sync_env.exists() else None
            return proc.returncode, receipt

    def test_replay_yes_exits_0(self):
        code, rec = self.run_smoke({})
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["checks"]["head"], PIN)
        self.assertEqual(rec["checks"]["replay_rc"], 0)

    def test_replay_no_exits_1(self):
        code, rec = self.run_smoke({"out": "the recorded rule reproduces the record: NO", "run_rc": 0})
        self.assertEqual(code, 1, rec)
        self.assertIn("reproduces the record: yes", rec["reason"])

    def test_replay_nonzero_exits_1(self):
        code, rec = self.run_smoke({"run_rc": 4, "out": YES})
        self.assertEqual(code, 1, rec)
        self.assertIn("exited 4", rec["reason"])

    def test_replay_hang_is_killed(self):
        code, rec = self.run_smoke({"hang": True}, {"DOLIOS_XINTAKE_TIMEOUT": "3"})
        self.assertEqual(code, 1, rec)
        self.assertIn("timeout after 3s", rec["reason"])

    def test_grandchild_does_not_survive(self):
        code, rec = self.run_smoke({"orphan": True}, {"DOLIOS_XINTAKE_TIMEOUT": "10"})
        self.assertEqual(code, 0, rec)

    def test_missing_uv_exits_2(self):
        code, rec = self.run_smoke({}, {"PATH": "/nonexistent"}, drop=("UV_BIN",))
        self.assertEqual(code, 2, rec)
        self.assertIn("uv not found", rec["reason"])

    def test_missing_python312_exits_2(self):
        code, rec = self.run_smoke({}, {"PATH": "/nonexistent"}, drop=("PYTHON312_BIN",))
        self.assertEqual(code, 2, rec)
        self.assertIn("python3.12 not found", rec["reason"])

    def test_clone_failure_exits_2(self):
        code, rec = self.run_smoke({"clone_rc": 128}, staged=False)
        self.assertEqual(code, 2, rec)
        self.assertIn("git clone", rec["reason"])

    def test_fresh_clone_then_replay_exits_0(self):
        code, rec = self.run_smoke({}, staged=False)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["clone"]["source"], "dolios_tmp")

    def test_pin_mismatch_exits_2(self):
        code, rec = self.run_smoke({"head": "0" * 40})
        self.assertEqual(code, 2, rec)
        self.assertIn("not the pinned commit", rec["reason"])

    def test_dirty_clone_exits_2(self):
        code, rec = self.run_smoke({"dirty_before": True})
        self.assertEqual(code, 2, rec)
        self.assertIn("local changes", rec["reason"])

    def test_sync_failure_exits_2(self):
        code, rec = self.run_smoke({"sync_rc": 1})
        self.assertEqual(code, 2, rec)
        self.assertIn("uv sync exited 1", rec["reason"])

    def test_replay_changing_tracked_files_exits_1(self):
        code, rec = self.run_smoke({"dirty_after": True})
        self.assertEqual(code, 1, rec)
        self.assertIn("changed tracked files", rec["reason"])

    def test_real_home_write_exits_1(self):
        code, rec = self.run_smoke({"write_rel": ".cache/auto-hillclimb/x.json"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_real_home_content_change_exits_1(self):
        code, rec = self.run_smoke({"precreate_rel": ".auto-hillclimb/state.json", "write_rel": ".auto-hillclimb/state.json"})
        self.assertEqual(code, 1, rec)
        self.assertIn("real HOME", rec["reason"])

    def test_no_api_key_reaches_children(self):
        code, rec = self.run_smoke({})
        self.assertEqual(code, 0, rec)
        env = rec["_sync_env"]
        self.assertIsNotNone(env)
        for key in ("ANTHROPIC_API_KEY", "GH_TOKEN"):
            self.assertNotIn(key, env)
        self.assertEqual(env.get("UV_PYTHON_DOWNLOADS"), "never")
        self.assertIn("dolios-xi-auto-hillclimb-", env.get("HOME", ""))

    def test_bad_timeout_exits_2(self):
        code, rec = self.run_smoke({}, {"DOLIOS_XINTAKE_TIMEOUT": "nope"})
        self.assertEqual(code, 2)
        self.assertIn("DOLIOS_XINTAKE_TIMEOUT", rec["reason"])


if __name__ == "__main__":
    unittest.main()
