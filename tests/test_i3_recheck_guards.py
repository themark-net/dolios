"""Read-only recheck guards. Each test fails if one guard is removed.

Offline. No docker daemon and no model call. The real registry is loaded
as data and refused when a command is not on the allowlist.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import scripts.catalog_i3_recheck as recheck
import scripts.cage_health as cage

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=recheck.PT)
BANNED_TOKENS = {"compose", "make", "cp", "pip", "pip3", "install", "up", "start", "stop", "restart", "rm"}
BANNED_TEXT = ("compose", "make", "-u root", "--user root", "pip", "install")


def _stage(root: Path, slug: str, stage: str = "I3") -> None:
    path = root / "data" / "stages" / f"{slug}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "name": slug,
        "integration_stage": stage,
        "tier_ceiling": "I3",
        "evidence": ["probe:local"],
    }), encoding="utf-8")


def _rules(root: Path) -> None:
    (root / "data").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "data" / "promotion-rules.json", root / "data" / "promotion-rules.json")


def _function_body(text: str, name: str) -> str:
    marker = f"def {name}("
    start = text.find(marker)
    if start < 0:
        return ""
    lines = text[start:].splitlines(keepends=True)
    taken = 0
    for index, line in enumerate(lines):
        if index and line[:1] not in (" ", "\t", "\n", "#") and line.strip():
            break
        taken += len(line)
    return text[start:start + taken]


def _probe_body_touches_docker(slug: str) -> bool:
    """Independent of row_is_cage. Follows one same-file helper."""
    text = (ROOT / "scripts" / "i3_probes.py").read_text(encoding="utf-8")

    def touches(body: str) -> bool:
        lowered = body.lower()
        return "docker" in lowered or "agent-cage" in lowered

    body = _function_body(text, slug.replace("-", "_"))
    if not body:
        return False
    if touches(body):
        return True
    for name in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", body):
        helper = _function_body(text, name)
        if helper and helper != body and touches(helper):
            return True
    return False


class RegistryGuardTest(unittest.TestCase):
    def test_real_registry_is_allowlisted_and_docker_rows_are_cage(self):
        data = json.loads((ROOT / "data" / "i3-health-checks.json").read_text(encoding="utf-8"))
        checks = data["checks"]
        self.assertFalse(set(data) - recheck.KNOWN_TOP)
        for slug, entry in checks.items():
            self.assertFalse(set(entry) - recheck.KNOWN_ENTRY, slug)
            argv = entry.get("argv")
            if not argv:
                continue
            self.assertIsNone(recheck.command_refusal(argv), slug)
            blob = " ".join(argv)
            for text in BANNED_TEXT:
                self.assertNotIn(text, blob, slug)
            for token in argv:
                self.assertNotIn(token, BANNED_TOKENS, slug)
            blob_l = blob.lower()
            touches = (
                "docker" in blob_l
                or "agent-cage" in blob_l
                or _probe_body_touches_docker(slug)
            )
            if touches or cage.row_is_cage(ROOT, slug, entry):
                self.assertTrue(cage.row_is_cage(ROOT, slug, entry), slug)
                self.assertIs(entry.get("cage"), True, slug)

    def test_mutating_row_is_refused_and_not_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "invocations"
            binary = root / "make"
            binary.write_text(f"#!/bin/sh\nprintf called >> '{log}'\n", encoding="utf-8")
            binary.chmod(0o755)
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"evil": {"argv": [str(binary), "smoke-evil"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "evil")
            lines = recheck.recheck(root, root / "state", True, NOW)
            self.assertTrue(any(line.startswith("flag\tevil\trefused:") for line in lines), lines)
            self.assertFalse(log.exists())
            card = json.loads((root / "data" / "stages" / "evil.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")

    def test_unknown_registry_key_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"drop": {"argv": ["python3", "scripts/i3_probes.py", "drop"], "cage": False, "bonus": 1}},
            }), encoding="utf-8")
            _stage(root, "drop")
            lines = recheck.recheck(root, root / "state", True, NOW)
            self.assertTrue(any("unknown registry key bonus" in line for line in lines), lines)
            card = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")


class ProbeGuardTest(unittest.TestCase):
    def test_timeout_kills_the_child_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            pidfile = td / "child.pid"
            script = td / "sleeper.py"
            script.write_text(textwrap.dedent("""\
                import os, sys, time
                from pathlib import Path
                pidfile = Path(sys.argv[1])
                if os.fork() == 0:
                    pidfile.write_text(str(os.getpid()))
                    time.sleep(60)
                    os._exit(0)
                time.sleep(60)
            """), encoding="utf-8")
            code, detail = recheck._run_argv(["python3", str(script), str(pidfile)], td, 1)
            self.assertEqual(code, 124)
            self.assertEqual(detail, "timeout")
            self.assertTrue(pidfile.is_file(), "child never wrote its pid")
            pid = int(pidfile.read_text(encoding="utf-8"))
            deadline = time.time() + 3
            while time.time() < deadline and Path(f"/proc/{pid}").exists():
                time.sleep(0.05)
            self.assertFalse(Path(f"/proc/{pid}").exists(), pid)

    def test_recheck_does_not_write_the_fixture_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = td / "repo"
            state = td / "state"
            repo.mkdir()
            subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
            subprocess.check_call(["git", "config", "user.email", "t@example.com"], cwd=repo)
            subprocess.check_call(["git", "config", "user.name", "T"], cwd=repo)
            probe = repo / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text(textwrap.dedent("""\
                import os, tempfile
                from pathlib import Path
                def main():
                    home = tempfile.mkdtemp(prefix="probe-")
                    Path(home, "scratch.txt").write_text("x", encoding="utf-8")
                    Path(os.environ["PFY_PROBE_MARK"]).write_text(home, encoding="utf-8")
                if __name__ == "__main__":
                    main()
            """), encoding="utf-8")
            _rules(repo)
            (repo / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"stay": {"argv": ["python3", "scripts/i3_probes.py", "stay"], "cage": False}},
            }), encoding="utf-8")
            _stage(repo, "stay")
            (repo / "README").write_text("x\n", encoding="utf-8")
            subprocess.check_call(["git", "add", "-A"], cwd=repo)
            subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)
            mark = state / "where.txt"
            env = os.environ.copy()
            env["PFY_PROBE_MARK"] = str(mark)
            old = os.environ.get("PFY_PROBE_MARK")
            os.environ["PFY_PROBE_MARK"] = str(mark)
            try:
                lines = recheck.recheck(repo, state, True, NOW)
            finally:
                if old is None:
                    os.environ.pop("PFY_PROBE_MARK", None)
                else:
                    os.environ["PFY_PROBE_MARK"] = old
            self.assertTrue(any(line.startswith("working\tstay\t") for line in lines), lines)
            porcelain = subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True)
            self.assertEqual(porcelain, "")
            self.assertFalse((repo / "pipelines").exists())
            written = Path(mark.read_text(encoding="utf-8").strip())
            self.assertTrue(str(written).startswith(str(state / "probe-scratch")), written)

    def test_lock_held_flags_and_does_not_spawn(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "ran"
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text(
                "import os, sys\nfrom pathlib import Path\n"
                "if __name__ == '__main__':\n"
                "    Path(os.environ['PFY_PROBE_LOG']).write_text('ran')\n",
                encoding="utf-8",
            )
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"litellm": {"argv": ["python3", "scripts/i3_probes.py", "litellm"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "litellm")
            lock = root / "model.lock"
            lock.write_text("", encoding="utf-8")
            holder = subprocess.Popen(
                ["python3", "-c", "import fcntl,os,sys,time; fd=os.open(sys.argv[1], os.O_RDWR); fcntl.flock(fd, fcntl.LOCK_EX); time.sleep(30)", str(lock)],
            )
            os.environ["PFY_MODEL_LOCK"] = str(lock)
            os.environ["PFY_PROBE_LOG"] = str(log)
            os.environ["PFY_CAGE_CHECK"] = "0"
            try:
                time.sleep(0.2)
                lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                holder.kill()
                holder.wait(timeout=5)
                os.environ.pop("PFY_MODEL_LOCK", None)
                os.environ.pop("PFY_PROBE_LOG", None)
                os.environ.pop("PFY_CAGE_CHECK", None)
            self.assertTrue(any(line.startswith("flag\tlitellm\tlock held") for line in lines), lines)
            self.assertFalse(log.exists())
            card = json.loads((root / "data" / "stages" / "litellm.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")

    def test_cage_check_off_does_not_call_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "docker.log"
            fake = root / "docker"
            fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{log}'\nexit 1\n", encoding="utf-8")
            fake.chmod(0o755)
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"agent-cage-pnnl": {
                    "argv": ["docker", "inspect", "agent-cage-agent"],
                    "cage": False,
                }},
            }), encoding="utf-8")
            _stage(root, "agent-cage-pnnl")
            os.environ["PFY_CAGE_CHECK"] = "0"
            os.environ["PFY_DOCKER_BIN"] = str(fake)
            try:
                lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                os.environ.pop("PFY_CAGE_CHECK", None)
                os.environ.pop("PFY_DOCKER_BIN", None)
            self.assertTrue(any("cage check off" in line for line in lines), lines)
            self.assertFalse(log.exists())
            card = json.loads((root / "data" / "stages" / "agent-cage-pnnl.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", card)

    def test_outage_does_not_count_as_a_strike(self):
        self.assertEqual(recheck._failure_class(124, "timeout"), "outage")
        self.assertEqual(recheck._failure_class(1, "binary missing"), "definite")
        self.assertEqual(recheck._failure_class(1, "agent-cage-agent not running"), "outage")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text(
                "import sys\n"
                "if __name__ == '__main__':\n"
                "    sys.stderr.write('docker-cli error: down\\n')\n"
                "    raise SystemExit(1)\n",
                encoding="utf-8",
            )
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"drop": {"argv": ["python3", "scripts/i3_probes.py", "drop"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "drop")
            state = root / "state"
            first = recheck.recheck(root, state, False, NOW)
            self.assertTrue(any(line.startswith("flag\tdrop\t") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in first))
            second = recheck.recheck(root, state, False, NOW + timedelta(hours=25))
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertEqual(report["slugs"]["drop"]["failures"], 0)
            self.assertFalse(any(line.startswith("demote\t") for line in second), second)
            card = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")

    def test_shell_env_off_spellings(self):
        text = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
        start = text.index("env_off() {")
        end = text.index("\n}\n", start)
        func = text[start:end + 2]
        cases = {
            "0": 0,
            "False": 0,
            "NO": 0,
            "Off": 0,
            "  0 ": 0,
            "1": 1,
            "": 1,
            "yes": 1,
        }
        for value, expect in cases.items():
            proc = subprocess.run(
                ["bash", "-c", func + "\nenv_off \"$1\"", "env_off", value],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, expect, value)


if __name__ == "__main__":
    unittest.main()
