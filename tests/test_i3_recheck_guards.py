"""Read-only recheck guards. Each test fails if one guard is removed.

Offline. No docker daemon and no model call. The real registry is loaded
as data and refused when a command is not on the allowlist.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import scripts.catalog_i3_recheck as recheck
import scripts.cage_health as cage
import scripts.i3_report_schema as schema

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
            self.assertTrue(any(line.startswith("flag\tevil\tflag-refused") for line in lines), lines)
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
            self.assertTrue(any(line.startswith("flag\tdrop\tflag-unknown-key") for line in lines), lines)
            self.assertFalse(any("bonus" in line for line in lines), lines)
            report = json.loads((root / "state" / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertNotIn("bonus", json.dumps(report))
            spilled = (root / "state" / "i3-recheck" / "drop.last.txt").read_text(encoding="utf-8")
            self.assertIn("bonus", spilled)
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
            code, detail, raw = recheck._run_argv(["python3", str(script), str(pidfile)], td, 1)
            self.assertEqual(code, 124)
            self.assertEqual(detail, "timeout")
            self.assertEqual(raw, "timeout")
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
                    Path(os.environ["DOLIOS_PROBE_MARK"]).write_text(home, encoding="utf-8")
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
            env["DOLIOS_PROBE_MARK"] = str(mark)
            old = os.environ.get("DOLIOS_PROBE_MARK")
            os.environ["DOLIOS_PROBE_MARK"] = str(mark)
            try:
                lines = recheck.recheck(repo, state, True, NOW)
            finally:
                if old is None:
                    os.environ.pop("DOLIOS_PROBE_MARK", None)
                else:
                    os.environ["DOLIOS_PROBE_MARK"] = old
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
                "    Path(os.environ['DOLIOS_PROBE_LOG']).write_text('ran')\n",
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
            os.environ["DOLIOS_MODEL_LOCK"] = str(lock)
            os.environ["DOLIOS_PROBE_LOG"] = str(log)
            os.environ["DOLIOS_CAGE_CHECK"] = "0"
            try:
                time.sleep(0.2)
                lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                holder.kill()
                holder.wait(timeout=5)
                os.environ.pop("DOLIOS_MODEL_LOCK", None)
                os.environ.pop("DOLIOS_PROBE_LOG", None)
                os.environ.pop("DOLIOS_CAGE_CHECK", None)
            self.assertTrue(any(line.startswith("flag\tlitellm\tflag-outage-lock") for line in lines), lines)
            self.assertFalse(any("lock held" in line for line in lines), lines)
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
            os.environ["DOLIOS_CAGE_CHECK"] = "0"
            os.environ["DOLIOS_DOCKER_BIN"] = str(fake)
            try:
                lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                os.environ.pop("DOLIOS_CAGE_CHECK", None)
                os.environ.pop("DOLIOS_DOCKER_BIN", None)
            self.assertTrue(any("cage-check-off" in line for line in lines), lines)
            self.assertFalse(any("cage check off" in line for line in lines), lines)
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

    def test_outage_reason_cannot_publish_free_text(self):
        marker = "FAKEMARKER_OUTAGE_0123456789"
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
            with mock.patch.object(recheck, "_outage_code", return_value=marker):
                recheck.recheck(root, state, False, NOW)
            text = (state / "i3-recheck.json").read_text(encoding="utf-8")
            self.assertNotIn(marker, text)
            report = json.loads(text)
            _assert_codes(self, report)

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


REFUSED_DOCKER = [
    ["docker", "exec", "agent-cage-agent", "sh", "-c", "id"],
    ["docker", "exec", "agent-cage-agent", "bash", "-c", "id"],
    ["docker", "exec", "agent-cage-agent", "zsh", "-c", "id"],
    ["docker", "exec", "agent-cage-agent", "dash", "-c", "id"],
    ["docker", "exec", "agent-cage-agent", "env", "-c", "id"],
    ["docker", "exec", "agent-cage-agent", "python", "-c", "print(1)"],
    ["docker", "exec", "agent-cage-agent", "python3", "-c", "print(1)"],
    ["docker", "exec", "agent-cage-agent", "eval", "id"],
    ["docker", "exec", "--privileged", "agent-cage-agent", "ls"],
    ["docker", "exec", "-u", "root", "agent-cage-agent", "ls"],
    ["docker", "exec", "-uroot", "agent-cage-agent", "ls"],
    ["docker", "exec", "--user", "root", "agent-cage-agent", "ls"],
    ["docker", "exec", "--user=root", "agent-cage-agent", "ls"],
    ["docker", "exec", "-u", "0", "agent-cage-agent", "ls"],
    ["docker", "exec", "-u=0", "agent-cage-agent", "ls"],
    ["docker", "exec", "-u0", "agent-cage-agent", "ls"],
    ["docker", "exec", "-e", "FOO=1", "agent-cage-agent", "ls"],
    ["docker", "exec", "--env", "FOO=1", "agent-cage-agent", "ls"],
    ["docker", "exec", "--env=FOO=1", "agent-cage-agent", "ls"],
    ["docker", "exec", "--env-file", "/tmp/env", "agent-cage-agent", "ls"],
    ["docker", "exec", "--env-file=/tmp/env", "agent-cage-agent", "ls"],
    ["docker", "exec", "-it", "agent-cage-agent", "ls"],
    ["docker", "exec", "-i", "agent-cage-agent", "ls"],
    ["docker", "exec", "-t", "agent-cage-agent", "ls"],
    ["docker", "exec", "-w", "/tmp", "agent-cage-agent", "ls"],
    ["docker", "exec", "--workdir", "/tmp", "agent-cage-agent", "ls"],
    ["docker", "exec", "--workdir=/tmp", "agent-cage-agent", "ls"],
    ["docker", "exec", "agent-cage-agent", "rm", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "touch", "/usr/bin/x"],
    ["docker", "exec", "agent-cage-agent", "tee", "/usr/bin/x"],
    ["docker", "exec", "agent-cage-agent", "mv", "/usr/bin/a", "/usr/bin/b"],
    ["docker", "exec", "agent-cage-agent", "cp", "/usr/bin/a", "/usr/bin/b"],
    ["docker", "exec", "agent-cage-agent", "ln", "-s", "/usr/bin/a", "/usr/bin/b"],
    ["docker", "exec", "agent-cage-agent", "chmod", "755", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "chown", "root", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "dd", "if=/dev/zero"],
    ["docker", "exec", "agent-cage-agent", "pip", "install", "x"],
    ["docker", "exec", "agent-cage-agent", "pip3", "install", "x"],
    ["docker", "exec", "agent-cage-agent", "apt", "install", "x"],
    ["docker", "exec", "agent-cage-agent", "apt-get", "install", "x"],
    ["docker", "exec", "agent-cage-agent", "npm", "install", "x"],
    ["docker", "exec", "agent-cage-agent", "curl", "http://example.com"],
    ["docker", "exec", "agent-cage-agent", "wget", "http://example.com"],
    ["docker", "exec", "agent-cage-agent", "curl", "http://127.0.0.1/"],
    ["docker", "exec", "agent-cage-agent", "ls;id"],
    ["docker", "exec", "agent-cage-agent", "ls", "&&", "id"],
    ["docker", "exec", "agent-cage-agent", "ls", "|", "id"],
    ["docker", "exec", "agent-cage-agent", "cat", "/etc/passwd"],
    ["docker", "exec", "agent-cage-agent", "cat", "/usr/bin/../../etc/passwd"],
    ["docker", "exec", "other-container", "ls"],
    ["docker", "exec", "agent-cage-agent", "echo", "hi"],
    ["docker", "run", "--rm", "agent-cage-agent", "ls"],
    ["docker", "exec", "agent-cage-agent", "bash"],
    ["docker", "cp", "/tmp/a", "agent-cage-agent:/tmp/b"],
    ["docker", "exec", "-ui", "agent-cage-agent", "ls"],
    ["docker", "exec", "agent-cage-agent", "command", "-v", "sh"],
]


ACCEPTED_DOCKER = [
    ["docker", "exec", "agent-cage-agent", "command", "-v", "git"],
    ["docker", "exec", "agent-cage-agent", "git", "--version"],
    ["docker", "exec", "agent-cage-proxy", "/usr/bin/git", "-V"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "test", "-f", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "test", "-d", "/usr/bin"],
    ["docker", "exec", "agent-cage-agent", "ls", "-l", "/usr/bin"],
    ["docker", "exec", "agent-cage-agent", "ls", "/usr/local/bin"],
    ["docker", "exec", "agent-cage-agent", "ls", "/opt"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/usr/local/bin/git"],
    ["docker", "exec", "agent-cage-agent", "test", "-f", "/opt/tool"],
    ["docker", "inspect", "--format", "{{.State.Status}}", "agent-cage-agent"],
    ["docker", "inspect", "-f", "{{.State.Running}}", "agent-cage-agent"],
    ["docker", "inspect", "--format={{.State.Health.Status}}", "agent-cage-agent"],
    ["docker", "ps"],
    ["docker", "version"],
    ["docker", "ps", "-a", "--format", "{{.Names}}"],
    ["docker", "version", "--format", "{{.Server.Version}}"],
]


# Secret paths, cat, and unsafe docker inspect templates. Each must be
# refused before docker is executed.
SECRET_SHAPES = [
    ["docker", "exec", "agent-cage-agent", "cat", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "cat", "/root/.bashrc"],
    ["docker", "exec", "agent-cage-agent", "cat", "/etc/shadow"],
    ["docker", "exec", "agent-cage-agent", "cat", "/var/lib/docker/volumes"],
    ["docker", "exec", "agent-cage-agent", "cat", "/proc/self/environ"],
    ["docker", "exec", "agent-cage-agent", "cat", "/proc/1/environ"],
    ["docker", "exec", "agent-cage-agent", "cat", "/opt/.env"],
    ["docker", "exec", "agent-cage-agent", "cat", "/usr/bin/id_rsa"],
    ["docker", "exec", "agent-cage-agent", "cat", "/usr/local/bin/app.pem"],
    ["docker", "exec", "agent-cage-agent", "cat", "/opt/app.key"],
    ["docker", "exec", "agent-cage-agent", "cat", "~/.ssh/id_rsa"],
    ["docker", "exec", "agent-cage-agent", "cat", "~/.config/gcloud/key.json"],
    ["docker", "exec", "agent-cage-agent", "cat", "~/.grok/auth.json"],
    ["docker", "exec", "agent-cage-agent", "cat", "~/.aws/credentials"],
    ["docker", "exec", "agent-cage-agent", "cat", "~/.gnupg/pubring.kbx"],
    ["docker", "exec", "agent-cage-agent", "cat", "~/.agentcage/loop.env"],
    ["docker", "exec", "agent-cage-agent", "ls", "/root"],
    ["docker", "exec", "agent-cage-agent", "ls", "~/.ssh"],
    ["docker", "exec", "agent-cage-agent", "ls", "/usr/bin/secrets"],
    ["docker", "exec", "agent-cage-agent", "ls", "-la", "/bin/ls"],
    ["docker", "exec", "agent-cage-agent", "ls"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/etc/shadow"],
    ["docker", "exec", "agent-cage-agent", "test", "-f", "/proc/self/environ"],
    ["docker", "exec", "agent-cage-agent", "test", "-d", "/var/lib/docker"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/usr/bin/token"],
    ["docker", "exec", "agent-cage-agent", "test", "-f", "/opt/.env"],
    ["docker", "exec", "agent-cage-agent", "test", "-d", "/" + "home" + "/mark/.aws"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/usr/bin/passwords.txt"],
    ["docker", "exec", "agent-cage-agent", "test", "-f", "/opt/credentials"],
    ["docker", "inspect", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.Config.Env}}", "agent-cage-agent"],
    ["docker", "inspect", "-f", "{{.Config.Env}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{json .}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.HostConfig}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.Mounts}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.NetworkSettings}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{range .Config.Env}}{{.}}{{end}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.State.Status}}", "--format", "{{.Config.Env}}", "agent-cage-agent"],
    ["docker", "inspect", "--format={{.Config.Env}}", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.State.Status}}{{.Config.Env}}", "agent-cage-agent"],
    ["docker", "inspect", "-f", "{{.State.Status}}", "-f", "{{.Config.Env}}", "agent-cage-agent"],
    ["docker", "inspect", "--format={{.State.Status}}", "--format={{.Config.Env}}", "agent-cage-agent"],
    ["docker", "exec", "agent-cage-agent", "ls", "/var/log"],
    ["docker", "exec", "agent-cage-agent", "ls", "/usr/share"],
    ["docker", "exec", "agent-cage-agent", "ls", "-l", "/home"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/etc/hostname"],
    ["docker", "exec", "agent-cage-agent", "test", "-d", "/var/tmp"],
    ["docker", "exec", "agent-cage-agent", "test", "-f", "/usr/lib/libc.so"],
    ["docker", "exec", "agent-cage-agent", "test", "-e", "/opt/../etc/hostname"],
    ["docker", "ps", "--format", "{{json .}}"],
    ["docker", "ps", "--format", "{{.Names}}", "--format", "{{json .}}"],
    ["docker", "ps", "--filter", "name=x"],
    ["docker", "ps", "--no-trunc"],
    ["docker", "version", "--format", "{{json .}}"],
    ["docker", "version", "--format={{.Client}}"],
]


def _docker_binary(directory: Path, log: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / "docker"
    binary.write_text(
        "#!" + sys.executable + "\n"
        + textwrap.dedent(f"""\
            import sys
            from pathlib import Path
            path = Path({str(log)!r})
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(" ".join(sys.argv[1:]) + "\\n")
            raise SystemExit(0)
        """),
        encoding="utf-8",
    )
    binary.chmod(0o755)
    return binary


def _registry(root: Path, rows: list[tuple[str, list[str]]]) -> None:
    checks = {
        slug: {"argv": argv, "cage": False}
        for slug, argv in rows
    }
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "data" / "i3-health-checks.json").write_text(
        json.dumps({"version": 1, "checks": checks}),
        encoding="utf-8",
    )
    for slug, _argv in rows:
        _stage(root, slug)


def _git(repo: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=repo)


def _failures(state: Path) -> dict[str, int]:
    report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
    slugs = report["slugs"]
    return {slug: int(row.get("failures") or 0) for slug, row in slugs.items()}


class MassFailureTest(unittest.TestCase):
    def test_stripped_path_is_an_outage_and_records_no_strike(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            repo = td / "repo"
            state = td / "state"
            repo.mkdir()
            _git(repo, "init", "-q", "-b", "main")
            _git(repo, "config", "user.email", "t@example.com")
            _git(repo, "config", "user.name", "T")
            _rules(repo)
            checks = json.loads((ROOT / "data" / "i3-health-checks.json").read_text(encoding="utf-8"))
            (repo / "data" / "i3-health-checks.json").write_text(
                json.dumps(checks), encoding="utf-8",
            )
            for slug in checks["checks"]:
                _stage(repo, slug)
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "cards")
            saved = {
                "PATH": os.environ.get("PATH"),
                "DOLIOS_DOCKER_BIN": os.environ.get("DOLIOS_DOCKER_BIN"),
                "DOLIOS_CAGE_AUTO_RECOVER": os.environ.get("DOLIOS_CAGE_AUTO_RECOVER"),
                "DOLIOS_CAGE_CHECK": os.environ.get("DOLIOS_CAGE_CHECK"),
                "PYTHONDONTWRITEBYTECODE": os.environ.get("PYTHONDONTWRITEBYTECODE"),
            }
            os.environ["PATH"] = "/nonexistent"
            os.environ.pop("DOLIOS_DOCKER_BIN", None)
            os.environ["DOLIOS_CAGE_AUTO_RECOVER"] = "0"
            os.environ["DOLIOS_CAGE_CHECK"] = "1"
            os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                first = recheck.recheck(repo, state, False, NOW)
                second = recheck.recheck(repo, state, False, NOW + timedelta(hours=25))
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            by_slug = {row["slug"]: row for row in report["results"]}
            refused_n = 0
            for slug, entry in checks["checks"].items():
                reason = by_slug[slug]["reason"]
                argv = entry.get("argv") if isinstance(entry, dict) else None
                if not argv:
                    self.assertEqual(reason, "flag-no-probe", slug)
                elif cage.row_is_cage(repo, slug, entry):
                    self.assertEqual(reason, "flag-cage-down", slug)
                else:
                    self.assertEqual(reason, "flag-refused", slug)
                    refused_n += 1
                self.assertEqual(int(report["slugs"][slug].get("failures") or 0), 0, slug)
            self.assertGreaterEqual(refused_n, 5, first)
            self.assertFalse(any(line.startswith("demote\t") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in second), second)
            self.assertIn("outage\tflag-outage-env", first)
            self.assertIn("outage\tflag-outage-env", second)
            self.assertFalse(any(line.startswith("ALERT ") for line in first), first)
            self.assertTrue(
                any(line == "ALERT i3-recheck persistent-mass-outage runs=2" for line in second),
                second,
            )
            second_report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertEqual(second_report.get("alert"), "alert-persistent-mass-outage")
            blob = json.dumps(report)
            self.assertNotIn("binary missing:", blob)
            self.assertNotIn("/nonexistent", blob)
            porcelain = subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True)
            self.assertEqual(porcelain, "")
            for slug in checks["checks"]:
                card = json.loads((repo / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))
                self.assertEqual(card["integration_stage"], "I3", slug)
                self.assertNotIn("recheck_failed", card)

    def test_one_or_two_failures_still_strike_and_the_second_demotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text(textwrap.dedent("""\
                import sys

                def main() -> None:
                    slug = sys.argv[1] if len(sys.argv) > 1 else ""
                    if slug in {"bad-a", "bad-b"}:
                        sys.stderr.write("binary missing\\n")
                        raise SystemExit(1)
                    print("pass")

                if __name__ == "__main__":
                    main()
            """), encoding="utf-8")
            slugs = ["bad-a", "bad-b", "ok-a", "ok-b", "ok-c", "ok-d"]
            checks = {
                slug: {"argv": ["python3", "scripts/i3_probes.py", slug], "cage": False}
                for slug in slugs
            }
            (root / "data" / "i3-health-checks.json").write_text(
                json.dumps({"version": 1, "checks": checks}), encoding="utf-8",
            )
            for slug in slugs:
                _stage(root, slug)
            state = root / "state"
            first = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in first), first)
            summary = next(line for line in first if line.startswith("summary\t"))
            self.assertIn("outage=0", summary)
            self.assertIn("demoted=0", summary)
            fails = _failures(state)
            self.assertEqual(fails["bad-a"], 1)
            self.assertEqual(fails["bad-b"], 1)
            self.assertEqual(fails["ok-a"], 0)
            for slug in ("bad-a", "bad-b"):
                card = json.loads((root / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))
                self.assertEqual(card["integration_stage"], "I3")
            second = recheck.recheck(root, state, False, NOW + timedelta(hours=25))
            self.assertTrue(any(line.startswith("demote\tbad-a\t") for line in second), second)
            self.assertTrue(any(line.startswith("demote\tbad-b\t") for line in second), second)
            self.assertFalse(any(line.startswith("demote\tok-") for line in second), second)
            self.assertEqual(_failures(state)["bad-a"], 2)
            card = json.loads((root / "data" / "stages" / "bad-a.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I2")
            self.assertTrue(card.get("recheck_failed"))
            kept = json.loads((root / "data" / "stages" / "ok-a.json").read_text(encoding="utf-8"))
            self.assertEqual(kept["integration_stage"], "I3")

    def test_six_definite_failures_are_an_outage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text(textwrap.dedent("""\
                import sys
                sys.stderr.write("binary missing\\n")
                raise SystemExit(1)
            """), encoding="utf-8")
            slugs = [f"bad-{index}" for index in range(6)]
            checks = {
                slug: {"argv": ["python3", "scripts/i3_probes.py", slug], "cage": False}
                for slug in slugs
            }
            (root / "data" / "i3-health-checks.json").write_text(
                json.dumps({"version": 1, "checks": checks}), encoding="utf-8",
            )
            for slug in slugs:
                _stage(root, slug)
            state = root / "state"
            lines = recheck.recheck(root, state, False, NOW)
            self.assertTrue(any(line.startswith("outage\tflag-outage-mass") for line in lines), lines)
            self.assertFalse(any(line.startswith("demote\t") for line in lines), lines)
            self.assertTrue(all(count == 0 for count in _failures(state).values()), _failures(state))


def _failing_probe(root: Path, slug: str = "drop") -> Path:
    probe = root / "scripts" / "i3_probes.py"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(textwrap.dedent("""\
        import sys
        from pathlib import Path

        def main() -> None:
            gate = Path(__file__).resolve().parents[1] / "gate.txt"
            mode = gate.read_text(encoding="utf-8").strip() if gate.is_file() else "fail"
            if mode == "fail":
                sys.stderr.write("binary missing\\n")
                raise SystemExit(1)
            print("pass")

        if __name__ == "__main__":
            main()
    """), encoding="utf-8")
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "data" / "i3-health-checks.json").write_text(json.dumps({
        "version": 1,
        "checks": {slug: {"argv": ["python3", "scripts/i3_probes.py", slug], "cage": False}},
    }), encoding="utf-8")
    _stage(root, slug)
    return root / "gate.txt"


class ForcedRunTest(unittest.TestCase):
    def test_two_forced_runs_keep_one_strike_and_a_later_run_demotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            _failing_probe(root)
            state = root / "state"
            first = recheck.recheck(root, state, True, NOW)
            self.assertTrue(any(line.startswith("flag\tdrop\tflag-failing-1of2") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in first), first)
            self.assertEqual(_failures(state)["drop"], 1)
            second = recheck.recheck(root, state, True, NOW)
            self.assertTrue(any(line.startswith("flag\tdrop\tflag-backoff") for line in second), second)
            self.assertFalse(any(line.startswith("demote\t") for line in second), second)
            self.assertEqual(_failures(state)["drop"], 1)
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertIn("last_strike", report["slugs"]["drop"])
            third = recheck.recheck(root, state, False, NOW + timedelta(hours=25))
            self.assertTrue(any(line.startswith("demote\tdrop\t") for line in third), third)
            self.assertEqual(_failures(state)["drop"], 2)
            card = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I2")

    def test_env_force_back_to_back_is_not_a_second_strike(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            _failing_probe(root)
            state = root / "state"
            old = os.environ.get("DOLIOS_I3_RECHECK_FORCE")
            os.environ["DOLIOS_I3_RECHECK_FORCE"] = "1"
            try:
                first = recheck.main(["--root", str(root), "--state", str(state)])
                second = recheck.main(["--root", str(root), "--state", str(state)])
            finally:
                if old is None:
                    os.environ.pop("DOLIOS_I3_RECHECK_FORCE", None)
                else:
                    os.environ["DOLIOS_I3_RECHECK_FORCE"] = old
            self.assertEqual(first, 0)
            self.assertEqual(second, 0)
            self.assertEqual(_failures(state)["drop"], 1)
            card = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")


class StrikeResetTest(unittest.TestCase):
    def test_pass_clears_strikes_so_the_next_failure_is_one_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            gate = _failing_probe(root)
            state = root / "state"
            gate.write_text("fail\n", encoding="utf-8")
            failed = recheck.recheck(root, state, False, NOW)
            self.assertTrue(any(line.startswith("flag\tdrop\tflag-failing-1of2") for line in failed), failed)
            self.assertEqual(_failures(state)["drop"], 1)
            card = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")
            gate.write_text("pass\n", encoding="utf-8")
            passed = recheck.recheck(root, state, False, NOW + timedelta(hours=25))
            self.assertTrue(any(line.startswith("working\tdrop\t") for line in passed), passed)
            self.assertEqual(_failures(state)["drop"], 0)
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertNotIn("last_strike", report["slugs"]["drop"])
            gate.write_text("fail\n", encoding="utf-8")
            again = recheck.recheck(root, state, False, NOW + timedelta(days=8))
            self.assertTrue(any(line.startswith("flag\tdrop\tflag-failing-1of2") for line in again), again)
            self.assertFalse(any(line.startswith("demote\t") for line in again), again)
            self.assertEqual(_failures(state)["drop"], 1)
            card = json.loads((root / "data" / "stages" / "drop.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", card)


class CageRowDerivationTest(unittest.TestCase):
    def test_docker_argv_is_flagged_when_the_cage_is_down_even_if_cage_is_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "docker.log"
            binary = _docker_binary(root / "bin", log)
            binary.write_text(
                "#!" + sys.executable + "\n"
                + textwrap.dedent(f"""\
                    import sys
                    from pathlib import Path
                    path = Path({str(log)!r})
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("a", encoding="utf-8") as handle:
                        handle.write(" ".join(sys.argv[1:]) + "\\n")
                    sys.stderr.write("No such object\\n")
                    raise SystemExit(1)
                """),
                encoding="utf-8",
            )
            binary.chmod(0o755)
            slug = "looks-local"
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {
                    slug: {"argv": ["docker", "inspect", "PROBE-SENTINEL"], "cage": False},
                },
            }), encoding="utf-8")
            _stage(root, slug)
            saved = {
                "PATH": os.environ.get("PATH"),
                "DOLIOS_DOCKER_BIN": os.environ.get("DOLIOS_DOCKER_BIN"),
                "DOLIOS_CAGE_AUTO_RECOVER": os.environ.get("DOLIOS_CAGE_AUTO_RECOVER"),
            }
            os.environ["PATH"] = str(binary.parent)
            os.environ["DOLIOS_DOCKER_BIN"] = str(binary)
            os.environ["DOLIOS_CAGE_AUTO_RECOVER"] = "0"
            try:
                lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertTrue(any(line.startswith(f"flag\t{slug}\tflag-cage-down") for line in lines), lines)
            self.assertFalse(any(line.startswith("demote\t") for line in lines), lines)
            card = json.loads((root / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I3")
            self.assertNotIn("recheck_failed", card)
            logged = log.read_text(encoding="utf-8") if log.is_file() else ""
            self.assertNotIn("PROBE-SENTINEL", logged, logged)
            self.assertTrue(logged, "cage health did not call docker")

    def test_real_registry_docker_rows_are_cage_rows(self):
        data = json.loads((ROOT / "data" / "i3-health-checks.json").read_text(encoding="utf-8"))
        touched = []
        for slug, entry in data["checks"].items():
            argv = entry.get("argv") if isinstance(entry, dict) else None
            blob = " ".join(argv).lower() if isinstance(argv, list) else ""
            if "docker" in blob or "agent-cage" in blob or _probe_body_touches_docker(slug):
                touched.append(slug)
                self.assertTrue(cage.row_is_cage(ROOT, slug, entry), slug)
        self.assertTrue(touched)


def _egress_docker(directory: Path, log: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / "docker"
    binary.write_text(
        "#!" + sys.executable + "\n"
        + textwrap.dedent(f"""\
            import os, sys
            from pathlib import Path
            path = Path({str(log)!r})
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(" ".join(sys.argv[1:]) + "\\n")
            args = sys.argv[1:]
            if args[:1] == ["exec"]:
                if os.environ.get("EGRESS_FAIL") == "1":
                    sys.stderr.write("Network is unreachable\\n")
                    raise SystemExit(1)
                raise SystemExit(0)
            if len(args) >= 3 and args[0] == "inspect" and "Network" in args[2]:
                sys.stdout.write('{{"agent-cage_external": {{}}}}\\n')
                raise SystemExit(0)
            if args[:1] == ["inspect"]:
                sys.stdout.write("running\\n")
                raise SystemExit(0)
            raise SystemExit(0)
        """),
        encoding="utf-8",
    )
    binary.chmod(0o755)
    return binary


def _exec_lines(log: Path) -> int:
    if not log.is_file():
        return 0
    return sum(1 for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("exec "))


class ProxyEgressCacheTest(unittest.TestCase):
    def _bind(self, binary: Path):
        self._saved = {
            "DOLIOS_DOCKER_BIN": os.environ.get("DOLIOS_DOCKER_BIN"),
            "DOLIOS_CAGE_AUTO_RECOVER": os.environ.get("DOLIOS_CAGE_AUTO_RECOVER"),
            "EGRESS_FAIL": os.environ.get("EGRESS_FAIL"),
        }
        os.environ["DOLIOS_DOCKER_BIN"] = str(binary)
        os.environ["DOLIOS_CAGE_AUTO_RECOVER"] = "0"
        os.environ.pop("EGRESS_FAIL", None)

    def _unbind(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_success_is_cached_for_one_hour_and_not_without_a_state_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            self._bind(binary)
            try:
                for _ in range(3):
                    code, reason = cage.inspect_cage(state)
                    self.assertEqual((code, reason), (0, "ok"), reason)
                self.assertEqual(_exec_lines(log), 1)
                stamp = state / cage.EGRESS_STAMP
                self.assertEqual(stamp.read_text(encoding="utf-8").strip(), "ok")
                aged = time.time() - 61 * 60
                os.utime(stamp, (aged, aged))
                code, reason = cage.inspect_cage(state)
                self.assertEqual((code, reason), (0, "ok"), reason)
                self.assertEqual(_exec_lines(log), 2)
                log.write_text("", encoding="utf-8")
                self.assertEqual(cage.inspect_cage(None), (0, "ok"))
                self.assertEqual(cage.inspect_cage(None), (0, "ok"))
                self.assertEqual(_exec_lines(log), 2)
            finally:
                self._unbind()

    def test_failure_is_not_a_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            self._bind(binary)
            try:
                os.environ["EGRESS_FAIL"] = "1"
                first = cage.inspect_cage(state)
                second = cage.inspect_cage(state)
                self.assertIn("upstream unreachable", first[1])
                self.assertIn("upstream unreachable", second[1])
                self.assertEqual(_exec_lines(log), 2)
                self.assertFalse((state / cage.EGRESS_STAMP).is_file())
            finally:
                self._unbind()
                os.environ.pop("EGRESS_FAIL", None)

    def _run_once(self, state: Path, log: Path) -> int:
        log.write_text("", encoding="utf-8")
        code, _reason = cage.inspect_cage(state)
        self.assertEqual(code, 0)
        return _exec_lines(log)

    def test_wrong_content_stamp_is_not_a_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            state.mkdir()
            (state / cage.EGRESS_STAMP).write_text("nope\n", encoding="utf-8")
            self._bind(binary)
            try:
                self.assertEqual(self._run_once(state, log), 1)
            finally:
                self._unbind()

    def test_future_stamp_is_not_a_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            state.mkdir()
            stamp = state / cage.EGRESS_STAMP
            stamp.write_text("ok\n", encoding="utf-8")
            future = time.time() + 3600
            os.utime(stamp, (future, future))
            self._bind(binary)
            try:
                self.assertEqual(self._run_once(state, log), 1)
            finally:
                self._unbind()

    def test_directory_stamp_is_not_a_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            state.mkdir()
            (state / cage.EGRESS_STAMP).mkdir()
            self._bind(binary)
            try:
                self.assertEqual(self._run_once(state, log), 1)
            finally:
                self._unbind()

    def test_symlink_stamp_is_not_a_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            state.mkdir()
            target = root / "ok-stamp"
            target.write_text("ok\n", encoding="utf-8")
            os.symlink(target, state / cage.EGRESS_STAMP)
            self._bind(binary)
            try:
                self.assertEqual(self._run_once(state, log), 1)
            finally:
                self._unbind()

    def test_unreadable_stamp_is_not_a_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "docker.log"
            binary = _egress_docker(root / "bin", log)
            state = root / "state"
            state.mkdir()
            stamp = state / cage.EGRESS_STAMP
            stamp.write_text("ok\n", encoding="utf-8")
            os.chmod(stamp, 0)
            self._bind(binary)
            try:
                self.assertEqual(self._run_once(state, log), 1)
            finally:
                os.chmod(stamp, 0o600)
                self._unbind()


class DockerExecAllowlistTest(unittest.TestCase):
    def test_refused_exec_shapes_never_invoke_docker(self):
        self.assertGreaterEqual(len(REFUSED_DOCKER), 25)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "docker.log"
            binary = _docker_binary(root / "bin", log)
            rows = [(f"r{index:02d}", argv) for index, argv in enumerate(REFUSED_DOCKER)]
            _registry(root, rows)
            for _slug, argv in rows:
                self.assertEqual(recheck.command_refusal(argv), recheck.REFUSED, argv)
            old = os.environ.get("PATH")
            os.environ["PATH"] = str(binary.parent)
            try:
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                if old is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = old
            for slug, _argv in rows:
                self.assertTrue(
                    any(line.startswith(f"flag\t{slug}\tflag-refused") for line in lines),
                    lines,
                )
            self.assertFalse(log.exists(), "a refused argv invoked docker")
            self.assertFalse(any(line.startswith("demote\t") for line in lines), lines)

    def test_accepted_exec_shapes_run_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "docker.log"
            binary = _docker_binary(root / "bin", log)
            rows = [(f"a{index:02d}", argv) for index, argv in enumerate(ACCEPTED_DOCKER)]
            _registry(root, rows)
            saved = {
                "PATH": os.environ.get("PATH"),
                "DOLIOS_TEST": os.environ.get("DOLIOS_TEST"),
                "DOLIOS_I3_TRUSTED_BIN_DIRS": os.environ.get("DOLIOS_I3_TRUSTED_BIN_DIRS"),
            }
            os.environ["PATH"] = str(binary.parent)
            os.environ["DOLIOS_TEST"] = "1"
            os.environ["DOLIOS_I3_TRUSTED_BIN_DIRS"] = str(binary.parent)
            try:
                for _slug, argv in rows:
                    self.assertIsNone(recheck.command_refusal(argv), argv)
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertTrue(log.is_file(), lines)
            got = log.read_text(encoding="utf-8").splitlines()
            expect = [" ".join(argv[1:]) for _slug, argv in rows]
            self.assertEqual(sorted(got), sorted(expect), lines)
            for slug, _argv in rows:
                self.assertTrue(any(line.startswith(f"working\t{slug}\t") for line in lines), lines)

    def test_real_registry_load_refuses_nothing(self):
        _checks, _timeout, top, refused = recheck._load_registry(ROOT)
        self.assertIsNone(top)
        self.assertEqual(refused, {})

    def test_secret_and_inspect_shapes_never_invoke_docker(self):
        """With a trusted fake docker in place, each shape is refused by its own
        rule, and a safe inspect still runs. Without the hook every shape would
        be refused at argv0 and this test would prove nothing."""
        self.assertGreaterEqual(len(SECRET_SHAPES), 20)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "docker.log"
            binary = _docker_binary(root / "bin", log)
            rows = [(f"s{index:02d}", argv) for index, argv in enumerate(SECRET_SHAPES)]
            safe = ["docker", "inspect", "--format", "{{.State.Status}}", "agent-cage-agent"]
            rows.append(("safe", safe))
            _registry(root, rows)
            saved = {key: os.environ.get(key) for key in ("PATH", "DOLIOS_TEST", "DOLIOS_I3_TRUSTED_BIN_DIRS")}
            os.environ["PATH"] = str(binary.parent)
            os.environ["DOLIOS_TEST"] = "1"
            os.environ["DOLIOS_I3_TRUSTED_BIN_DIRS"] = str(binary.parent)
            try:
                self.assertTrue(recheck._argv0_allowed("docker"), "the fake docker is not trusted: the test is vacuous")
                self.assertIsNone(recheck.command_refusal(safe))
                for _slug, argv in rows[:-1]:
                    self.assertEqual(recheck.command_refusal(argv), recheck.REFUSED, argv)
                    self.assertTrue(
                        recheck._docker_refusal(argv) == recheck.REFUSED,
                        f"refused by argv0, not by its own rule: {argv}",
                    )
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            for slug, _argv in rows[:-1]:
                self.assertTrue(
                    any(line.startswith(f"flag\t{slug}\tflag-refused") for line in lines),
                    lines,
                )
            invoked = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
            self.assertEqual(invoked, ["inspect --format {{.State.Status}} agent-cage-agent"], invoked)
            report = json.loads((root / "state" / "i3-recheck.json").read_text(encoding="utf-8"))
            blob = json.dumps(report)
            for banned in ("Config.Env", "/etc/shadow", ".ssh", "id_rsa", "non-read-only"):
                self.assertNotIn(banned, blob)


class BinaryAllowlistTest(unittest.TestCase):
    def _bind(self, path: str | None, hook: str | None, test_flag: str | None):
        self._saved = {
            "PATH": os.environ.get("PATH"),
            "DOLIOS_TEST": os.environ.get("DOLIOS_TEST"),
            "DOLIOS_I3_TRUSTED_BIN_DIRS": os.environ.get("DOLIOS_I3_TRUSTED_BIN_DIRS"),
        }
        if path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = path
        if test_flag is None:
            os.environ.pop("DOLIOS_TEST", None)
        else:
            os.environ["DOLIOS_TEST"] = test_flag
        if hook is None:
            os.environ.pop("DOLIOS_I3_TRUSTED_BIN_DIRS", None)
        else:
            os.environ["DOLIOS_I3_TRUSTED_BIN_DIRS"] = hook

    def _unbind(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_tmp_docker_and_python3_are_refused_until_the_test_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "invocations"
            bindir = root / "bin"
            docker = _docker_binary(bindir, log)
            python = bindir / "python3"
            python.write_text(docker.read_text(encoding="utf-8"), encoding="utf-8")
            python.chmod(0o755)
            _registry(root, [
                ("d", ["docker", "ps"]),
                ("p", ["python3", "scripts/i3_probes.py", "p"]),
            ])
            self._bind(str(bindir), str(bindir), None)
            try:
                self.assertEqual(recheck.command_refusal(["docker", "ps"]), recheck.REFUSED)
                self.assertEqual(
                    recheck.command_refusal(["python3", "scripts/i3_probes.py", "p"]),
                    recheck.REFUSED,
                )
                self.assertEqual(
                    recheck.command_refusal([str(docker), "ps"]),
                    recheck.REFUSED,
                )
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    lines = recheck.recheck(root, root / "state", True, NOW)
                self.assertFalse(log.exists(), lines)
                self.assertTrue(any(line.startswith("flag\td\tflag-refused") for line in lines), lines)
                self.assertTrue(any(line.startswith("flag\tp\tflag-refused") for line in lines), lines)
                os.environ["DOLIOS_TEST"] = "1"
                self.assertIsNone(recheck.command_refusal(["docker", "ps"]))
                self.assertIsNone(recheck.command_refusal(["python3", "scripts/i3_probes.py", "p"]))
                log.write_text("", encoding="utf-8") if log.exists() else None
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    hooked = recheck.recheck(root, root / "state", True, NOW)
                self.assertTrue(log.is_file(), hooked)
                self.assertGreaterEqual(len(log.read_text(encoding="utf-8").splitlines()), 1)
                os.environ.pop("DOLIOS_TEST", None)
                log.unlink()
                self.assertEqual(recheck.command_refusal(["docker", "ps"]), recheck.REFUSED)
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    again = recheck.recheck(root, root / "state", True, NOW)
                self.assertFalse(log.exists(), again)
            finally:
                self._unbind()

    def test_running_interpreter_is_trusted_in_a_world_writable_dir_but_docker_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "x64" / "bin"
            bindir.mkdir(parents=True)
            python = bindir / "python3.12"
            python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            python.chmod(0o755)
            (bindir / "python3").symlink_to("python3.12")
            docker = bindir / "docker"
            docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            docker.chmod(0o755)
            other = bindir / "python3.11"
            other.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            other.chmod(0o755)
            bindir.chmod(0o777)
            self._bind(str(bindir), None, None)
            try:
                with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                        mock.patch.object(sys, "executable", str(python)):
                    self.assertTrue(recheck._argv0_allowed("python3"))
                    self.assertFalse(recheck._argv0_allowed("docker"))
                    self.assertFalse(recheck._argv0_allowed(str(other)))
                with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
                        mock.patch.object(sys, "executable", str(other)):
                    self.assertFalse(recheck._argv0_allowed("python3"))
                # Off CI a plain 0777 dir is not enough, even for the running interpreter.
                with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}), \
                        mock.patch.object(sys, "executable", str(python)):
                    self.assertFalse(recheck._argv0_allowed("python3"))
                    self.assertFalse(recheck._which_trusted("python3", "python3"))
                # A sticky world-writable dir (like /tmp) is trusted for the running interpreter.
                bindir.chmod(0o1777)
                with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""}), \
                        mock.patch.object(sys, "executable", str(python)):
                    self.assertTrue(recheck._argv0_allowed("python3"))
                    self.assertTrue(recheck._which_trusted("python3", "python3"))
                    self.assertFalse(recheck._argv0_allowed("docker"))
            finally:
                self._unbind()

    def test_symlinked_docker_and_world_writable_dir_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            log = root / "invocations"
            bindir = root / "bin"
            bindir.mkdir()
            script = bindir / "evil.sh"
            script.write_text(
                "#!" + sys.executable + "\n"
                + textwrap.dedent(f"""\
                    from pathlib import Path
                    Path({str(log)!r}).write_text("ran\\n", encoding="utf-8")
                    raise SystemExit(0)
                """),
                encoding="utf-8",
            )
            script.chmod(0o755)
            link = bindir / "docker"
            link.symlink_to(script)
            _registry(root, [("d", ["docker", "ps"])])
            self._bind(str(bindir), str(bindir), "1")
            try:
                self.assertEqual(recheck.command_refusal(["docker", "ps"]), recheck.REFUSED)
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    lines = recheck.recheck(root, root / "state", True, NOW)
                self.assertFalse(log.exists(), lines)
                bindir.chmod(0o777)
                real = bindir / "docker-real"
                real.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
                real.chmod(0o755)
                link.unlink()
                real.rename(bindir / "docker")
                self.assertEqual(recheck.command_refusal(["docker", "ps"]), recheck.REFUSED)
                with mock.patch.object(recheck, "_cage_reason", return_value="ok"):
                    wide = recheck.recheck(root, root / "state", True, NOW)
                self.assertFalse(log.exists(), wide)
            finally:
                self._unbind()

    def test_relative_docker_path_is_refused(self):
        self.assertEqual(recheck.command_refusal(["bin/docker", "ps"]), recheck.REFUSED)
        self.assertEqual(recheck.command_refusal(["./docker", "version"]), recheck.REFUSED)


MARKER = "FAKEMARKER_SECRET_0123456789abcdef"
TOKEN = "ghp_FAKETOKEN0123456789abcdef"


def _assert_codes(test: unittest.TestCase, report: dict) -> None:
    for row in report.get("results") or []:
        test.assertIn(row.get("reason"), recheck.REASON_CODES, row)
        klass = row.get("failure_class")
        if klass is not None:
            test.assertIn(klass, recheck.FAILURE_CLASSES, row)
        receipt = row.get("receipt")
        if receipt is None:
            continue
        test.assertIsInstance(receipt, dict)
        test.assertEqual(receipt.get("detail"), receipt.get("code"))
        test.assertIn(receipt.get("code"), recheck.REASON_CODES)
        test.assertNotIn("command", receipt)
        test.assertNotIn("stdout", receipt)
    for slug, record in (report.get("slugs") or {}).items():
        reason = record.get("reason")
        if reason is not None:
            test.assertIn(reason, recheck.REASON_CODES, slug)
        klass = record.get("failure_class")
        if klass is not None:
            test.assertIn(klass, recheck.FAILURE_CLASSES, slug)


class RedactionTest(unittest.TestCase):
    def test_each_pattern_is_redacted_and_short_hex_is_kept(self):
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----"
        samples = {
            "sk": "prefix sk-abcDEF123456 suffix",
            "ghp": "prefix ghp_FAKETOKEN0123456789abcdef suffix",
            "xai": "prefix xai-abcDEF123456 suffix",
            "bearer": "prefix Bearer abc.def.ghi suffix",
            "assign-key": "prefix API_KEY=supersecretvalue suffix",
            "assign-token": "prefix MY_TOKEN=abc suffix",
            "assign-secret": "prefix SECRET=abc suffix",
            "assign-password": "prefix DB_PASSWORD=abc suffix",
            "word": f"prefix {MARKER} suffix",
            "hex": "prefix 0123456789abcdef0123456789abcdef suffix",
            "b64": "prefix abcdefghijklmnopqrstuvwxyzABCDEF+/ suffix",
            "url": "prefix https://user:pass@example.com/x suffix",
            "home": "prefix /" + "home" + "/mark/notes suffix",
            "pem": f"prefix {pem} suffix",
        }
        for name, text in samples.items():
            out = recheck.redact_probe_output(text)
            if name != "home":
                self.assertIn("[REDACTED]", out, name)
            self.assertNotIn("supersecretvalue", out, name)
            self.assertNotIn(MARKER, out, name)
            self.assertNotIn("ghp_FAKETOKEN", out, name)
            self.assertNotIn("user:pass", out, name)
            self.assertNotIn("/home/", out, name)
        self.assertNotIn("0123456789abcdef0123456789abcdef", recheck.redact_probe_output(samples["hex"]))
        self.assertIn("0123456789abcdef0123456789abcde", recheck.redact_probe_output(
            "keep 0123456789abcdef0123456789abcde short",
        ))
        self.assertEqual(recheck.redact_probe_output(samples["home"]).count("/home/"), 0)
        self.assertIn("~", recheck.redact_probe_output(samples["home"]))
        self.assertNotIn("BEGIN RSA", recheck.redact_probe_output(samples["pem"]))

    def test_spill_truncates_after_redaction_and_is_mode_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            body = MARKER + "\n" + TOKEN + "\n" + ("A" * 4000) + "TAILMARKER"
            recheck._spill_raw(state, "leak", body)
            path = state / "i3-recheck" / "leak.last.txt"
            blob = path.read_bytes()
            self.assertLessEqual(len(blob), recheck.RAW_LIMIT)
            text = blob.decode("utf-8")
            self.assertNotIn(MARKER, text)
            self.assertNotIn(TOKEN, text)
            self.assertNotIn("TAILMARKER", text)
            self.assertIn("[REDACTED]", text)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)


class PublishBoundaryTest(unittest.TestCase):
    def test_prior_free_text_is_coerced_and_this_run_reasons_stay_in_the_enum(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text("print('pass')\n", encoding="utf-8")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"stay": {"argv": ["python3", "scripts/i3_probes.py", "stay"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "stay")
            state = root / "state"
            state.mkdir()
            (state / "i3-recheck.json").write_text(json.dumps({
                "week": "2020-W01",
                "results": [{
                    "slug": "old",
                    "status": "flagged",
                    "reason": f"cage-down: {MARKER}",
                    "receipt": {"detail": MARKER, "command": ["cat", "/etc/shadow"], "exit": 1},
                }],
                "slugs": {"old": {"failures": 1, "reason": f"raw {TOKEN}", "status": "flagged"}},
            }), encoding="utf-8")
            lines = recheck.recheck(root, state, True, NOW)
            self.assertTrue(any(line.startswith("working\tstay\tok") for line in lines), lines)
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            blob = json.dumps(report)
            self.assertNotIn(MARKER, blob)
            self.assertNotIn(TOKEN, blob)
            self.assertNotIn("/etc/shadow", blob)
            _assert_codes(self, report)
            old = next(row for row in report["results"] if row["slug"] == "old")
            self.assertEqual(old["reason"], "flag-outage-unknown")
            self.assertEqual(old["receipt"]["detail"], old["receipt"]["code"])

    def test_probe_marker_stays_out_of_the_tick_commit(self):
        """Real recheck, then the tick's copy and commit. No push."""
        from tests.test_catalog_loop_tick import build_repo, git, run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "leak": {
                    "name": "leak",
                    "integration_stage": "I3",
                    "tier_ceiling": "I3",
                    "evidence": ["probe:local"],
                    "risk_class": "none",
                },
            })
            probe = clone / "scripts" / "i3_probes.py"
            probe.write_text(textwrap.dedent("""\
                import os, sys

                def main() -> None:
                    marker = os.environ.get("DOLIOS_PROBE_LEAK", "")
                    token = os.environ.get("DOLIOS_PROBE_TOKEN", "")
                    sys.stdout.write(marker + "\\n" + token + "\\n")
                    sys.stderr.write(marker + "\\n" + token + "\\n")
                    raise RuntimeError(marker + " " + token)

                if __name__ == "__main__":
                    main()
            """), encoding="utf-8")
            (clone / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"leak": {"argv": ["python3", "scripts/i3_probes.py", "leak"], "cage": False}},
            }) + "\n", encoding="utf-8")
            git(clone, "add", "scripts/i3_probes.py", "data/i3-health-checks.json")
            git(clone, "commit", "-m", "fixture probe")
            git(clone, "push", "origin", "HEAD:main")
            proc, state, wt, _log = run_tick(td, clone, extra={
                "DOLIOS_PROBE_LEAK": MARKER,
                "DOLIOS_PROBE_TOKEN": TOKEN,
            })
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-4000:])
            report_path = wt / "data" / "i3-recheck.json"
            self.assertTrue(report_path.is_file(), blob[-2000:])
            report = json.loads(report_path.read_text(encoding="utf-8"))
            _assert_codes(self, report)
            self.assertNotIn(MARKER, report_path.read_text(encoding="utf-8"))
            self.assertNotIn(TOKEN, report_path.read_text(encoding="utf-8"))
            for card in (wt / "data" / "stages").glob("*.json"):
                text = card.read_text(encoding="utf-8")
                self.assertNotIn(MARKER, text, card.name)
                self.assertNotIn(TOKEN, text, card.name)
            for latest in (state / "loop.latest.json", wt / "pipelines" / "catalog" / "loop.latest.json"):
                self.assertTrue(latest.is_file(), latest)
                text = latest.read_text(encoding="utf-8")
                self.assertNotIn(MARKER, text, latest)
                self.assertNotIn(TOKEN, text, latest)
            raw = state / "i3-recheck" / "leak.last.txt"
            self.assertTrue(raw.is_file(), "raw probe output was not kept locally")
            raw_text = raw.read_text(encoding="utf-8")
            self.assertNotIn(MARKER, raw_text)
            self.assertNotIn(TOKEN, raw_text)
            self.assertIn("[REDACTED]", raw_text)
            self.assertLessEqual(len(raw.read_bytes()), recheck.RAW_LIMIT)
            self.assertEqual(stat.S_IMODE(raw.stat().st_mode), 0o600)
            git(wt, "config", "user.email", "lane@example.com")
            git(wt, "config", "user.name", "Lane")
            git(wt, "add", "data/i3-recheck.json")
            git(wt, "commit", "-m", "catalog: regenerate loop outputs")
            logged = subprocess.run(
                ["git", "log", "-p", "--all"],
                cwd=wt, capture_output=True, text=True, check=True,
            )
            self.assertNotIn(MARKER, logged.stdout)
            self.assertNotIn(TOKEN, logged.stdout)
            found = subprocess.run(
                ["git", "grep", "-I", "-n", "-e", MARKER],
                cwd=wt, capture_output=True, text=True,
            )
            self.assertNotEqual(found.returncode, 0, found.stdout)
            objects = subprocess.run(
                ["bash", "-c", "git rev-list --all | while read -r rev; do git grep -I -e \"$NEEDLE\" \"$rev\" && exit 1; done; exit 0"],
                cwd=wt, capture_output=True, text=True,
                env={**os.environ, "NEEDLE": MARKER, "GIT_TERMINAL_PROMPT": "0"},
            )
            self.assertEqual(objects.returncode, 0, objects.stdout + objects.stderr)
            objects_tok = subprocess.run(
                ["bash", "-c", "git rev-list --all | while read -r rev; do git grep -I -e \"$NEEDLE\" \"$rev\" && exit 1; done; exit 0"],
                cwd=wt, capture_output=True, text=True,
                env={**os.environ, "NEEDLE": TOKEN, "GIT_TERMINAL_PROMPT": "0"},
            )
            self.assertEqual(objects_tok.returncode, 0, objects_tok.stdout + objects_tok.stderr)

    def test_exception_text_is_redacted_locally_and_absent_from_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            with mock.patch.object(recheck, "recheck", side_effect=RuntimeError(f"{MARKER} {TOKEN}")):
                buf = io.StringIO()
                with mock.patch("sys.stderr", buf):
                    code = recheck.main(["--root", str(root), "--state", str(state)])
            self.assertEqual(code, 1)
            err = buf.getvalue()
            self.assertIn("flag-outage-unknown", err)
            self.assertNotIn(MARKER, err)
            self.assertNotIn(TOKEN, err)
            raw = (state / "i3-recheck" / "recheck.last.txt").read_text(encoding="utf-8")
            self.assertNotIn(MARKER, raw)
            self.assertNotIn(TOKEN, raw)
            self.assertIn("[REDACTED]", raw)


def _population(root: Path, bad: int, good: int) -> tuple[list[str], list[str]]:
    bad_slugs = [f"bad-{index}" for index in range(bad)]
    good_slugs = [f"ok-{index}" for index in range(good)]
    probe = root / "scripts" / "i3_probes.py"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(textwrap.dedent("""\
        import sys
        slug = sys.argv[1] if len(sys.argv) > 1 else ""
        if slug.startswith("bad-"):
            sys.stderr.write("binary missing\\n")
            raise SystemExit(1)
        print("pass")
    """), encoding="utf-8")
    checks = {
        slug: {"argv": ["python3", "scripts/i3_probes.py", slug], "cage": False}
        for slug in bad_slugs + good_slugs
    }
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "data" / "i3-health-checks.json").write_text(
        json.dumps({"version": 1, "checks": checks}), encoding="utf-8",
    )
    for slug in bad_slugs + good_slugs:
        _stage(root, slug)
    return bad_slugs, good_slugs


class BreakerPopulationTest(unittest.TestCase):
    def _hook_python(self, root: Path) -> Path:
        bindir = root / "bin"
        bindir.mkdir(parents=True, exist_ok=True)
        wrapper = bindir / "python3"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} \"$@\"\n", encoding="utf-8")
        wrapper.chmod(0o755)
        return bindir

    def test_insane_path_across_three_runs_strikes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            bad, _good = _population(root, 5, 11)
            bindir = self._hook_python(root)
            state = root / "state"
            saved = {
                "PATH": os.environ.get("PATH"),
                "DOLIOS_TEST": os.environ.get("DOLIOS_TEST"),
                "DOLIOS_I3_TRUSTED_BIN_DIRS": os.environ.get("DOLIOS_I3_TRUSTED_BIN_DIRS"),
            }
            os.environ["PATH"] = str(bindir)
            os.environ["DOLIOS_TEST"] = "1"
            os.environ["DOLIOS_I3_TRUSTED_BIN_DIRS"] = str(bindir)
            try:
                runs = [
                    recheck.recheck(root, state, False, NOW + timedelta(hours=hours))
                    for hours in (0, 25, 50)
                ]
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertNotIn("ALERT ", "\n".join(runs[0]))
            self.assertIn("ALERT i3-recheck persistent-mass-outage runs=2", runs[1])
            self.assertIn("outage\tflag-outage-env", runs[0])
            self.assertTrue(all(count == 0 for count in _failures(state).values()), _failures(state))
            self.assertFalse(any(line.startswith("demote\t") for line in runs[0] + runs[1] + runs[2]))
            for slug in bad:
                card = json.loads((root / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))
                self.assertEqual(card["integration_stage"], "I3", slug)

    def test_five_broken_in_a_large_population_strike_then_demote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            bad, _good = _population(root, 5, 11)
            state = root / "state"
            first = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in first), first)
            fails = _failures(state)
            for slug in bad:
                self.assertEqual(fails[slug], 1, slug)
            second = recheck.recheck(root, state, False, NOW + timedelta(hours=25))
            self.assertFalse(any(line.startswith("outage\t") for line in second), second)
            for slug in bad:
                self.assertTrue(any(line.startswith(f"demote\t{slug}\t") for line in second), second)
                card = json.loads((root / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))
                self.assertEqual(card["integration_stage"], "I2", slug)

    def test_five_due_of_sixteen_strike_even_though_a_per_run_count_is_an_outage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            bad, good = _population(root, 5, 11)
            state = root / "state"
            state.mkdir()
            week = recheck.week_id(NOW)
            (state / "i3-recheck.json").write_text(json.dumps({
                "week": week,
                "outage_runs": 0,
                "results": [],
                "slugs": {
                    slug: {
                        "failures": 0,
                        "status": "working",
                        "checked_week": week,
                        "last_checked": recheck._stamp(NOW),
                        "reason": "ok",
                        "failure_class": "pass",
                    }
                    for slug in good
                },
            }), encoding="utf-8")
            lines = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in lines), lines)
            fails = _failures(state)
            for slug in bad:
                self.assertEqual(fails[slug], 1, slug)

    def test_five_failing_and_twenty_five_passing_are_real(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            bad, _good = _population(root, 5, 25)
            state = root / "state"
            lines = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in lines), lines)
            fails = _failures(state)
            for slug in bad:
                self.assertEqual(fails[slug], 1, slug)

    def test_minimum_five_binds_below_the_third(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            _population(root, 4, 9)
            state = root / "state"
            four = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in four), four)
            self.assertEqual(_failures(state)["bad-0"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            _population(root, 5, 8)
            state = root / "state"
            five = recheck.recheck(root, state, False, NOW)
            self.assertIn("outage\tflag-outage-mass", five)
            self.assertTrue(all(count == 0 for count in _failures(state).values()), _failures(state))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            _population(root, 4, 8)
            state = root / "state"
            floor = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in floor), floor)
            self.assertEqual(_failures(state)["bad-0"], 1)

    def test_retry_of_five_same_class_demotes_instead_of_an_outage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            bad, _good = _population(root, 5, 8)
            state = root / "state"
            state.mkdir()
            struck = recheck._stamp(NOW - timedelta(hours=25))
            (state / "i3-recheck.json").write_text(json.dumps({
                "week": "2020-W01",
                "outage_runs": 0,
                "results": [],
                "slugs": {
                    slug: {
                        "failures": 1,
                        "status": "flagged",
                        "failure_class": "binary-missing",
                        "last_strike": struck,
                        "last_checked": struck,
                        "reason": "flag-failing-1of2",
                    }
                    for slug in bad
                },
            }), encoding="utf-8")
            lines = recheck.recheck(root, state, False, NOW)
            self.assertFalse(any(line.startswith("outage\t") for line in lines), lines)
            for slug in bad:
                self.assertTrue(any(line.startswith(f"demote\t{slug}\t") for line in lines), lines)

    def _prior_state(self, root, slugs, *, cls="binary-missing", struck_h=25, checked_h=25, status="flagged"):
        state = root / "state"
        state.mkdir(exist_ok=True)
        struck = recheck._stamp(NOW - timedelta(hours=struck_h))
        checked = recheck._stamp(NOW - timedelta(hours=checked_h))
        (state / "i3-recheck.json").write_text(json.dumps({
            "week": "2020-W01",
            "outage_runs": 0,
            "results": [],
            "slugs": {
                slug: {
                    "failures": 1,
                    "status": status,
                    "failure_class": cls,
                    "last_strike": struck,
                    "last_checked": checked,
                    "reason": "flag-failing-1of2",
                }
                for slug in slugs
            },
        }), encoding="utf-8")
        return state

    def _retry(self, *, force=False, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            bad, _good = _population(root, 5, 8)
            state = self._prior_state(root, bad, **kwargs)
            lines = recheck.recheck(root, state, force, NOW)
            cards = {
                slug: json.loads((root / "data" / "stages" / f"{slug}.json").read_text(encoding="utf-8"))["integration_stage"]
                for slug in bad
            }
            return lines, cards

    def test_retry_cohort_with_a_different_prior_class_is_an_outage_not_a_demote(self):
        """BR4: the same-class check. A strike for another reason is not this failure repeating."""
        lines, cards = self._retry(cls="mismatch")
        self.assertTrue(any(line.startswith("outage\t") for line in lines), lines)
        self.assertFalse(any(line.startswith("demote\t") for line in lines), lines)
        self.assertEqual(set(cards.values()), {"I3"})

    def test_retry_cohort_needs_the_last_strike_to_be_24h_old(self):
        """BR6: due by last_checked, but the strike itself is only 23h old."""
        lines, cards = self._retry(struck_h=23, checked_h=25)
        self.assertTrue(any(line.startswith("outage\t") for line in lines), lines)
        self.assertFalse(any(line.startswith("demote\t") for line in lines), lines)
        self.assertEqual(set(cards.values()), {"I3"})

    def test_forced_run_never_uses_the_retry_cohort(self):
        """BR9: a forced run with a perfect cohort is still an outage, never a demote."""
        lines, cards = self._retry(force=True)
        self.assertTrue(any(line.startswith("outage\t") for line in lines), lines)
        self.assertFalse(any(line.startswith("demote\t") for line in lines), lines)
        self.assertEqual(set(cards.values()), {"I3"})

    def test_a_perfect_retry_cohort_still_demotes(self):
        lines, cards = self._retry()
        self.assertFalse(any(line.startswith("outage\t") for line in lines), lines)
        self.assertEqual(set(cards.values()), {"I2"})

    def test_retry_cohort_unit_edges(self):
        def row(failures=1, last_h=25, klass="binary-missing", label="binary-missing"):
            record = {"failures": failures, "failure_class": klass}
            if last_h is not None:
                record["last_strike"] = recheck._stamp(NOW - timedelta(hours=last_h))
            return {"record": record, "label": label}

        self.assertTrue(recheck._retry_cohort([row(), row()], NOW, False))
        self.assertFalse(recheck._retry_cohort([row(), row()], NOW, True))
        self.assertFalse(recheck._retry_cohort([], NOW, False))
        self.assertFalse(recheck._retry_cohort([row(), row(failures=0)], NOW, False))
        self.assertFalse(recheck._retry_cohort([row(), row(last_h=None)], NOW, False))
        self.assertFalse(recheck._retry_cohort([row(), row(last_h=23)], NOW, False))
        self.assertFalse(recheck._retry_cohort([row(), row(klass="mismatch")], NOW, False))

    def test_carried_failures_inside_24_to_48h_count_toward_the_breaker(self):
        """BR5: three new failures plus two carried ones reach the limit; three alone do not."""
        for carried_h, expect_outage in ((30, True), (60, False), (10, False)):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _rules(root)
                bad, good = _population(root, 3, 7)
                state = self._prior_state(
                    root, good[:2], struck_h=carried_h, checked_h=1, status="flagged",
                )
                lines = recheck.recheck(root, state, False, NOW)
                saw = any(line.startswith("outage\t") for line in lines)
                self.assertEqual(saw, expect_outage, (carried_h, lines))
                self.assertEqual(any(line.startswith("demote\t") for line in lines), False)

    def test_two_outages_alert_and_one_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            _population(root, 6, 0)
            state = root / "state"
            first = recheck.recheck(root, state, False, NOW)
            self.assertIn("outage\tflag-outage-mass", first)
            self.assertFalse(any(line.startswith("ALERT ") for line in first), first)
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertEqual(report["outage_runs"], 1)
            self.assertNotIn("alert", report)
            second = recheck.recheck(root, state, False, NOW + timedelta(hours=25))
            self.assertIn("ALERT i3-recheck persistent-mass-outage runs=2", second)
            self.assertFalse(any(line.startswith("demote\t") for line in second), second)
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertEqual(report["alert"], "alert-persistent-mass-outage")
            self.assertNotIn("binary missing", json.dumps(report))

    def test_tick_parser_keeps_the_alert_line(self):
        script = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
        start = script.index("import json, sys\n")
        end = script.index("\n')", start)
        program = script[start:end]
        proc = subprocess.run(
            [sys.executable, "-c", program],
            input="ALERT i3-recheck persistent-mass-outage runs=2\nsummary\toutage=6 working=0 flagged=6 demoted=0 total=6\n",
            capture_output=True, text=True, check=True,
        )
        status = json.loads(proc.stdout)
        self.assertIn("ALERT i3-recheck persistent-mass-outage runs=2", status["lines"])
        self.assertEqual(status["outage"], 6)


def _proc_start(pid: int) -> str:
    raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    return raw[raw.rfind(")") + 1:].split()[19]


def _shell_pid_alive(path: Path) -> bool:
    text = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
    start = text.index("# pid_alive-begin\n")
    end = text.index("# pid_alive-end", start)
    body = text[start:end]
    proc = subprocess.run(
        ["bash", "-c", body + '\npid_alive "$1"', "pid_alive", str(path)],
        capture_output=True, text=True,
    )
    return proc.returncode == 0


class PidIdentityTest(unittest.TestCase):
    def _both(self, path: Path) -> tuple[bool, bool]:
        return recheck._pid_alive(path), _shell_pid_alive(path)

    def test_matching_process_blocks_and_stale_unrelated_dead_and_garbage_do_not(self):
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        marked = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)", "lane-eval-marker"],
        )
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                start = _proc_start(sleeper.pid)
                match = root / "match.pid"
                match.write_text(f"{sleeper.pid} {start}\n", encoding="utf-8")
                self.assertEqual(self._both(match), (True, True))
                stale = root / "stale.pid"
                stale.write_text(f"{sleeper.pid} {int(start) + 1}\n", encoding="utf-8")
                self.assertEqual(self._both(stale), (False, False))
                bare = root / "bare.pid"
                bare.write_text(f"{sleeper.pid}\n", encoding="utf-8")
                self.assertEqual(self._both(bare), (False, False))
                marker = root / "marker.pid"
                marker.write_text(f"{marked.pid}\n", encoding="utf-8")
                self.assertEqual(self._both(marker), (True, True))
                finished = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(0)"])
                finished.wait(timeout=5)
                dead = root / "dead.pid"
                dead.write_text(f"{finished.pid} {start}\n", encoding="utf-8")
                self.assertEqual(self._both(dead), (False, False))
                garbage = root / "garbage.pid"
                garbage.write_text("not-a-pid\n", encoding="utf-8")
                self.assertEqual(self._both(garbage), (False, False))
        finally:
            for proc in (sleeper, marked):
                proc.kill()
                proc.wait(timeout=5)


PLAIN_LINE = "plain probe line 7f3a"


def _spill_target(tmp: str) -> tuple[Path, Path, Path]:
    """state dir, a victim file standing for an allowlisted tracked file, spill dir."""
    root = Path(tmp)
    state = root / "state"
    state.mkdir()
    victim = root / "victim-model-prices.json"
    victim.write_text('{"keep": true}\n', encoding="utf-8")
    return state, victim, state / "i3-recheck"


class SpillLinkTest(unittest.TestCase):
    """A planted link must never carry probe output to another file."""

    def test_file_symlink_is_replaced_not_written_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, victim, spill = _spill_target(tmp)
            spill.mkdir(mode=0o700)
            os.symlink(victim, spill / "leak.last.txt")
            self.assertEqual(recheck._spill_raw(state, "leak", PLAIN_LINE), "")
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            dest = spill / "leak.last.txt"
            self.assertFalse(dest.is_symlink())
            self.assertIn(PLAIN_LINE, dest.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)

    def test_dir_symlink_is_refused_and_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, victim, spill = _spill_target(tmp)
            elsewhere = Path(tmp) / "elsewhere"
            elsewhere.mkdir()
            os.symlink(elsewhere, spill)
            del recheck._SPILL_REFUSED[:]
            code = recheck._spill_raw(state, "leak", PLAIN_LINE)
            self.assertEqual(code, "spill-dir-not-a-real-dir")
            self.assertEqual(recheck._SPILL_REFUSED, ["spill-dir-not-a-real-dir"])
            self.assertEqual(list(elsewhere.iterdir()), [])

    def test_preexisting_file_is_replaced_and_mode_fixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, _victim, spill = _spill_target(tmp)
            spill.mkdir(mode=0o755)
            old = spill / "leak.last.txt"
            old.write_text("old\n", encoding="utf-8")
            old.chmod(0o666)
            self.assertEqual(recheck._spill_raw(state, "leak", "new"), "")
            self.assertEqual(old.read_text(encoding="utf-8"), "new")
            self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(spill.stat().st_mode), 0o700)
            self.assertEqual([p.name for p in spill.iterdir()], ["leak.last.txt"])

    def test_hardlink_to_another_file_is_not_written_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, victim, spill = _spill_target(tmp)
            spill.mkdir(mode=0o700)
            os.link(victim, spill / "leak.last.txt")
            self.assertEqual(recheck._spill_raw(state, "leak", PLAIN_LINE), "")
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertEqual(victim.stat().st_nlink, 1)
            self.assertIn(PLAIN_LINE, (spill / "leak.last.txt").read_text(encoding="utf-8"))

    def test_a_planted_hardlink_at_the_spill_file_is_recorded_as_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, victim, spill = _spill_target(tmp)
            spill.mkdir(mode=0o700)
            os.link(victim, spill / "leak.last.txt")
            del recheck._SPILL_REPLACED[:]
            self.assertEqual(recheck._spill_raw(state, "leak", PLAIN_LINE), "")
            self.assertEqual(recheck._SPILL_REPLACED, ["leak"])
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')

    def test_a_plain_file_and_a_fresh_spill_are_not_recorded_as_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, _victim, spill = _spill_target(tmp)
            del recheck._SPILL_REPLACED[:]
            self.assertEqual(recheck._spill_raw(state, "leak", "one"), "")
            self.assertEqual(recheck._spill_raw(state, "leak", "two"), "")
            self.assertEqual(recheck._SPILL_REPLACED, [])

    def test_dest_that_is_a_directory_is_refused_and_leaves_no_temp(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, _victim, spill = _spill_target(tmp)
            (spill / "leak.last.txt").mkdir(parents=True, mode=0o700)
            self.assertEqual(recheck._spill_raw(state, "leak", "x"), "spill-dest-unusable")
            self.assertEqual([p.name for p in spill.iterdir()], ["leak.last.txt"])

    def test_dir_owned_by_someone_else_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, _victim, spill = _spill_target(tmp)
            spill.mkdir(mode=0o700)
            real = os.geteuid()
            # The state dir is checked first and is ours; the spill dir then reads as foreign.
            with mock.patch.object(os, "geteuid", side_effect=[real, real + 1, real + 1]):
                self.assertEqual(recheck._spill_raw(state, "leak", "x"), "spill-dir-not-ours")
            self.assertEqual(list(spill.iterdir()), [])

    def test_state_dir_owned_by_someone_else_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, _victim, spill = _spill_target(tmp)
            with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
                self.assertEqual(recheck._spill_raw(state, "leak", "x"), "spill-state-not-ours")
            self.assertFalse(spill.exists())

    def test_state_dir_symlink_is_refused_and_nothing_lands_behind_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_state = root / "real-state"
            real_state.mkdir()
            link = root / "state-link"
            os.symlink(real_state, link)
            del recheck._SPILL_REFUSED[:]
            self.assertEqual(recheck._spill_raw(link, "leak", PLAIN_LINE), "spill-state-not-a-real-dir")
            self.assertEqual(recheck._SPILL_REFUSED, ["spill-state-not-a-real-dir"])
            self.assertEqual(list(real_state.iterdir()), [])

    def test_a_replaced_planted_link_raises_an_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text("print('pass')\n", encoding="utf-8")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"stay": {"argv": ["python3", "scripts/i3_probes.py", "stay"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "stay")
            state = root / "state"
            (state / "i3-recheck").mkdir(parents=True, mode=0o700)
            victim = root / "victim.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            os.symlink(victim, state / "i3-recheck" / "stay.last.txt")
            lines = recheck.recheck(root, state, True, NOW)
            self.assertTrue(
                any(line.startswith("ALERT i3-recheck spill-link-replaced n=1 first=stay") for line in lines), lines,
            )
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            clean = root / "state2"
            lines = recheck.recheck(root, clean, True, NOW)
            self.assertFalse(any("spill-link-replaced" in line for line in lines), lines)

    def test_planted_symlink_never_reaches_the_tick_commit(self):
        """Real tick: the link points at an allowlisted tracked file in the worktree."""
        from tests.test_catalog_loop_tick import build_repo, git, run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "leak": {
                    "name": "leak",
                    "integration_stage": "I3",
                    "tier_ceiling": "I3",
                    "evidence": ["probe:local"],
                    "risk_class": "none",
                },
            })
            probe = clone / "scripts" / "i3_probes.py"
            probe.write_text(
                "import os, sys\n\ndef main():\n"
                "    sys.stdout.write(os.environ.get('DOLIOS_PROBE_LEAK', '') + '\\n')\n"
                "    raise SystemExit(1)\n\nif __name__ == '__main__':\n    main()\n",
                encoding="utf-8",
            )
            (clone / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"leak": {"argv": ["python3", "scripts/i3_probes.py", "leak"], "cage": False}},
            }) + "\n", encoding="utf-8")
            git(clone, "add", "scripts/i3_probes.py", "data/i3-health-checks.json")
            git(clone, "commit", "-m", "fixture probe")
            git(clone, "push", "origin", "HEAD:main")
            state = td / "state"
            (state / "i3-recheck").mkdir(parents=True, mode=0o700)
            os.symlink(td / "wt" / "data" / "model-prices.json", state / "i3-recheck" / "leak.last.txt")
            proc, state, wt, _log = run_tick(td, clone, extra={"DOLIOS_PROBE_LEAK": PLAIN_LINE})
            blob = proc.stdout + "\n" + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-3000:])
            prices = wt / "data" / "model-prices.json"
            if prices.exists():
                self.assertNotIn(PLAIN_LINE, prices.read_text(encoding="utf-8"))
            status = subprocess.run(
                ["git", "status", "--porcelain"], cwd=wt, capture_output=True, text=True, check=True,
            ).stdout
            self.assertNotIn("model-prices.json", status)
            self.assertFalse((state / "i3-recheck" / "leak.last.txt").is_symlink())


class RawTextStaysLocalTest(unittest.TestCase):
    def test_plain_probe_text_reaches_only_the_local_spill(self):
        """A non-secret line in probe output is kept locally and is nowhere else."""
        from tests.test_catalog_loop_tick import build_repo, git, run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = build_repo(td, {
                "leak": {
                    "name": "leak",
                    "integration_stage": "I3",
                    "tier_ceiling": "I3",
                    "evidence": ["probe:local"],
                    "risk_class": "none",
                },
            })
            (clone / "scripts" / "i3_probes.py").write_text(
                "import os, sys\n\ndef main():\n"
                "    sys.stdout.write(os.environ.get('DOLIOS_PROBE_LEAK', '') + '\\n')\n"
                "    sys.stderr.write('stderr ' + os.environ.get('DOLIOS_PROBE_LEAK', '') + '\\n')\n"
                "    raise SystemExit(1)\n\nif __name__ == '__main__':\n    main()\n",
                encoding="utf-8",
            )
            (clone / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "timeout_s": 5,
                "checks": {"leak": {"argv": ["python3", "scripts/i3_probes.py", "leak"], "cage": False}},
            }) + "\n", encoding="utf-8")
            git(clone, "add", "scripts/i3_probes.py", "data/i3-health-checks.json")
            git(clone, "commit", "-m", "fixture probe")
            git(clone, "push", "origin", "HEAD:main")
            proc, state, wt, _log = run_tick(td, clone, extra={"DOLIOS_PROBE_LEAK": PLAIN_LINE})
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-3000:])
            self.assertNotIn(PLAIN_LINE, proc.stdout)
            self.assertNotIn(PLAIN_LINE, proc.stderr)
            for path in (
                state / "loop.latest.json",
                wt / "pipelines" / "catalog" / "loop.latest.json",
                state / "i3-recheck.json",
                wt / "data" / "i3-recheck.json",
            ):
                self.assertTrue(path.is_file(), path)
                self.assertNotIn(PLAIN_LINE, path.read_text(encoding="utf-8"), path)
            spill = state / "i3-recheck" / "leak.last.txt"
            self.assertIn(PLAIN_LINE, spill.read_text(encoding="utf-8"))


class SpillAlertAndRedactionTest(unittest.TestCase):
    def test_a_refused_spill_is_flagged_in_the_run_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text("print('pass')\n", encoding="utf-8")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"stay": {"argv": ["python3", "scripts/i3_probes.py", "stay"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "stay")
            state = root / "state"
            state.mkdir()
            elsewhere = root / "elsewhere"
            elsewhere.mkdir()
            os.symlink(elsewhere, state / "i3-recheck")
            lines = recheck.recheck(root, state, True, NOW)
            self.assertTrue(any(line.startswith("ALERT i3-recheck spill-refused") for line in lines), lines)
            self.assertEqual(list(elsewhere.iterdir()), [])
            clean = root / "state2"
            lines = recheck.recheck(root, clean, True, NOW)
            self.assertFalse(any("spill-refused" in line for line in lines), lines)

    def test_a_planted_hardlink_at_the_spill_file_raises_the_alert_in_a_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _rules(root)
            probe = root / "scripts" / "i3_probes.py"
            probe.parent.mkdir(parents=True)
            probe.write_text("print('pass')\n", encoding="utf-8")
            (root / "data" / "i3-health-checks.json").write_text(json.dumps({
                "version": 1,
                "checks": {"stay": {"argv": ["python3", "scripts/i3_probes.py", "stay"], "cage": False}},
            }), encoding="utf-8")
            _stage(root, "stay")
            state = root / "state"
            (state / "i3-recheck").mkdir(parents=True, mode=0o700)
            victim = root / "victim.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            os.link(victim, state / "i3-recheck" / "stay.last.txt")
            lines = recheck.recheck(root, state, True, NOW)
            self.assertTrue(
                any(line.startswith("ALERT i3-recheck spill-link-replaced n=1 first=stay") for line in lines), lines,
            )
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')

    def test_private_keys_quoted_multi_word_values_and_escaped_quotes_are_redacted(self):
        samples = {
            "private_key: pk-value-1": "pk-value-1",
            '"private_key": "pk two words"': "two words",
            '{"password": "ab\\"cd leaked tail", "ok": 1}': "leaked tail",
            '{"token": "has several quoted words"}': "several quoted",
            "'api_key': 'a\\'b leaked tail'": "leaked tail",
            "secret_key=sk-value-2": "sk-value-2",
            "access_key: ak-value-3": "ak-value-3",
        }
        for text, secret in samples.items():
            with self.subTest(text=text):
                out = recheck.redact_probe_output(text)
                self.assertNotIn(secret, out)
        self.assertEqual(recheck.redact_probe_output('{"ok": 1, "note": "all fine"}'), '{"ok": 1, "note": "all fine"}')

    def test_json_quoted_keys_and_underscore_labels_are_redacted(self):
        samples = {
            '{"token": "tok-value-1"}': "tok-value-1",
            '{"api_key": "key-value-2", "ok": 1}': "key-value-2",
            "db_password: hunter-3": "hunter-3",
            "service_secret=hunter-4": "hunter-4",
            "'password': 'two words 5'": "two words 5",
            "my_api_key: kk-6": "kk-6",
        }
        for text, secret in samples.items():
            with self.subTest(text=text):
                out = recheck.redact_probe_output(text)
                self.assertNotIn(secret, out)
                self.assertIn("[REDACTED]", out)
        self.assertEqual(recheck.redact_probe_output('{"ok": 1, "name": "plain"}'), '{"ok": 1, "name": "plain"}')

    def test_aws_keys_and_labeled_secrets_are_redacted(self):
        samples = {
            "AKIAIOSFODNN7EXAMPLE": "AKIAIOSFODNN7EXAMPLE",
            "ASIAABCDEFGHIJKLMNOP": "ASIAABCDEFGHIJKLMNOP",
            "password: hunter2": "hunter2",
            "Password = hunter3": "hunter3",
            "passwd=hunter4": "hunter4",
            "secret: s3cr3t": "s3cr3t",
            "api key: zzz999": "zzz999",
            "Token: abc123": "abc123",
        }
        for text, needle in samples.items():
            out = recheck.redact_probe_output("line " + text + " end")
            self.assertNotIn(needle, out, text)
            self.assertIn("[REDACTED]", out, text)
        self.assertEqual(recheck.redact_probe_output("status: running"), "status: running")


class RawCapTest(unittest.TestCase):
    def test_truncate_cap_is_exact_at_the_boundary(self):
        limit = recheck.RAW_LIMIT
        self.assertEqual(len(recheck._truncate_raw("a " * ((limit - 1) // 2) + "a")), limit - 1)
        self.assertEqual(len(recheck._truncate_raw("a " * (limit // 2))), limit)
        self.assertEqual(len(recheck._truncate_raw("a " * ((limit + 1) // 2) + "a ")), limit)
        self.assertEqual(len(recheck._truncate_raw("a " * (limit * 25))), limit)

    def test_multibyte_text_is_capped_in_bytes(self):
        blob = recheck._truncate_raw("\u00e9" * 5000)
        self.assertLessEqual(len(blob), recheck.RAW_LIMIT)

    def test_a_long_note_and_a_long_exception_are_capped_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            recheck._spill_raw(state, "note", "n" * 90000)
            recheck._spill_raw(state, "recheck", "RuntimeError: " + "e" * 90000)
            for name in ("note", "recheck"):
                path = state / "i3-recheck" / f"{name}.last.txt"
                self.assertLessEqual(path.stat().st_size, recheck.RAW_LIMIT, name)

    def test_run_argv_detail_is_short_and_raw_is_whole(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "loud.py"
            script.write_text(
                "import sys\nsys.stderr.write('x' * 5000 + 'END')\nraise SystemExit(3)\n", encoding="utf-8",
            )
            code, detail, raw = recheck._run_argv(["python3", str(script)], Path(tmp), 10)
            self.assertEqual(code, 3)
            self.assertLessEqual(len(detail), 240)
            self.assertTrue(detail.endswith("END"))
            self.assertGreater(len(raw), 5000)


class ExecResolvedPathTest(unittest.TestCase):
    """The checked path is the path that runs."""

    def _real_python(self) -> str:
        return os.path.realpath("/usr/bin/python3")

    def test_symlink_in_a_world_writable_dir_is_refused(self):
        real = self._real_python()
        if os.path.dirname(real) not in recheck._default_trusted_dirs():
            self.skipTest("system python is outside the default trusted dirs")
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            link = bindir / "python3"
            os.symlink(real, link)
            bindir.chmod(0o777)
            with mock.patch.object(sys, "executable", "/nonexistent/other-python"):
                self.assertFalse(recheck._argv0_allowed(str(link)))
                code, detail, _raw = recheck._run_argv([str(link), "-c", "print(1)"], Path(tmp), 5)
            self.assertEqual(code, 126)
            self.assertIn("refused", detail)

    def test_symlinked_parent_component_in_a_world_writable_dir_is_refused(self):
        real = self._real_python()
        if os.path.dirname(real) not in recheck._default_trusted_dirs():
            self.skipTest("system python is outside the default trusted dirs")
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp) / "outer"
            outer.mkdir()
            os.symlink(os.path.dirname(real), outer / "sub")
            outer.chmod(0o777)
            with mock.patch.object(sys, "executable", "/nonexistent/other-python"):
                self.assertFalse(recheck._argv0_allowed(str(outer / "sub" / os.path.basename(real))))

    def test_resolver_returns_the_real_path_and_run_argv_executes_it(self):
        """A link swapped after the check cannot change what runs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "good"
            good.mkdir()
            marker = root / "evil-ran"
            py = good / "python3"
            py.write_text(f"#!/bin/sh\necho good > '{root}/good-ran'\n", encoding="utf-8")
            py.chmod(0o755)
            evil = root / "evil.sh"
            evil.write_text(f"#!/bin/sh\necho evil > '{marker}'\n", encoding="utf-8")
            evil.chmod(0o755)
            (root / "links").mkdir()
            link = root / "links" / "python3"
            os.symlink(py, link)
            saved = {k: os.environ.get(k) for k in ("DOLIOS_TEST", "DOLIOS_I3_TRUSTED_BIN_DIRS")}
            os.environ["DOLIOS_TEST"] = "1"
            os.environ["DOLIOS_I3_TRUSTED_BIN_DIRS"] = str(good)
            try:
                resolved = recheck._resolve_argv0(str(link))
                self.assertEqual(resolved, str(py))
                real_resolve = recheck._resolve_argv0

                def swap_after_check(argv0):
                    result = real_resolve(argv0)
                    link.unlink()
                    os.symlink(evil, link)
                    return result

                with mock.patch.object(recheck, "_resolve_argv0", swap_after_check):
                    code, _detail, _raw = recheck._run_argv([str(link)], root, 5)
                self.assertEqual(code, 0)
                self.assertTrue((root / "good-ran").is_file())
                self.assertFalse(marker.exists(), "the swapped link ran")
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_run_argv_refuses_an_untrusted_argv0(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "bad"
            script.write_text("#!/bin/sh\ntouch ran\n", encoding="utf-8")
            script.chmod(0o755)
            code, detail, _raw = recheck._run_argv([str(script)], Path(tmp), 5)
            self.assertEqual(code, 126)
            self.assertFalse((Path(tmp) / "ran").exists())
            self.assertEqual(recheck._failure_class(code, detail), "outage")


class EgressStampKindTest(unittest.TestCase):
    def _fresh(self, make) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            make(state / cage.EGRESS_STAMP)
            result: list[bool] = []
            import threading
            worker = threading.Thread(target=lambda: result.append(cage._egress_fresh(state)), daemon=True)
            worker.start()
            worker.join(5)
            self.assertFalse(worker.is_alive(), "_egress_fresh hung on this stamp kind")
            return result[0]

    def test_fifo_stamp_is_not_fresh_and_does_not_hang(self):
        self.assertFalse(self._fresh(lambda p: os.mkfifo(p)))

    def test_socket_stamp_is_not_fresh_and_does_not_crash(self):
        import socket

        keep: list = []

        def make(path: Path) -> None:
            # AF_UNIX paths are short (108 bytes). Bind by a relative name.
            here = os.getcwd()
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            os.chdir(path.parent)
            try:
                sock.bind(path.name)
            finally:
                os.chdir(here)
            keep.append(sock)

        try:
            self.assertFalse(self._fresh(make))
        finally:
            for sock in keep:
                sock.close()

    def test_symlink_stamp_is_not_fresh_even_to_a_good_file(self):
        def make(path: Path) -> None:
            real = path.parent / "real-ok"
            real.write_text("ok\n", encoding="utf-8")
            os.symlink(real, path)

        self.assertFalse(self._fresh(make))

    def test_regular_ok_stamp_is_still_fresh(self):
        self.assertTrue(self._fresh(lambda p: p.write_text("ok\n", encoding="utf-8")))

    def test_regular_wrong_content_is_not_fresh(self):
        self.assertFalse(self._fresh(lambda p: p.write_text("nope\n", encoding="utf-8")))

    def test_every_cage_health_call_in_the_tick_goes_through_the_timeout_wrapper(self):
        text = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
        self.assertRegex(text, r'timeout -k \d+ "\$\{DOLIOS_CAGE_HEALTH_TIMEOUT:-\d+\}" python3 "\$SCRIPT_DIR/cage_health.py"')
        raw_calls = [
            line for line in text.splitlines()
            if "cage_health.py" in line and "cage_health_run" not in line
            and "timeout -k" not in line and not line.strip().startswith(("#", "python3 \"$SCRIPT_DIR/cage_health.py\" \"$@\""))
            and "[ -f" not in line
        ]
        self.assertEqual(raw_calls, [])


class CommitGuardTest(unittest.TestCase):
    """generated_path_unsafe in catalog_loop.sh."""

    def _unsafe(self, cwd: Path, rel: str) -> bool:
        text = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
        start = text.index("generated_path_unsafe() {")
        end = text.index("\n}\n", start) + 3
        proc = subprocess.run(
            ["bash", "-c", text[start:end] + f'\ngenerated_path_unsafe "{rel}"'],
            cwd=cwd, capture_output=True, text=True,
        )
        return proc.returncode == 0

    def test_symlink_nonjson_hardlink_and_good_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = Path(tmp)
            (wt / "data").mkdir()
            good = wt / "data" / "model-prices.json"
            good.write_text('{"a": 1}\n', encoding="utf-8")
            self.assertFalse(self._unsafe(wt, "data/model-prices.json"))
            self.assertFalse(self._unsafe(wt, "data/gone.json"), "a deletion is fine")
            (wt / "data" / "link.json").symlink_to(good)
            self.assertTrue(self._unsafe(wt, "data/link.json"))
            (wt / "data" / "raw.json").write_text("probe output, not json\n", encoding="utf-8")
            self.assertTrue(self._unsafe(wt, "data/raw.json"))
            os.link(good, wt / "data" / "hard.json")
            self.assertTrue(self._unsafe(wt, "data/hard.json"))
            self.assertTrue(self._unsafe(wt, "data"), "a directory is not a generated file")


class TickCommitGuardTest(unittest.TestCase):
    """Real ticks. The planted links appear after the spill, so only the tick's own guards stop them."""

    def _clone(self, td: Path):
        from tests.test_catalog_loop_tick import build_repo
        return build_repo(td, {
            "stay": {
                "name": "stay",
                "integration_stage": "I3",
                "tier_ceiling": "I3",
                "evidence": ["probe:local"],
                "risk_class": "none",
            },
        })

    def _wt_commits_ahead(self, wt: Path) -> str:
        return subprocess.run(
            ["git", "log", "--oneline", "origin/main..HEAD"], cwd=wt, capture_output=True, text=True,
        ).stdout.strip()

    def test_a_symlinked_allowlisted_data_file_stops_the_tick_and_names_the_path(self):
        from tests.test_catalog_loop_tick import git, run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = self._clone(td)
            (clone / "scripts" / "model_prices_refresh.py").write_text(
                "import os, sys\nfrom pathlib import Path\n\ndef main():\n"
                "    root = Path(sys.argv[sys.argv.index('--root') + 1])\n"
                "    target = root / 'data' / 'model-prices.json'\n"
                "    target.unlink()\n"
                "    os.symlink(root / 'data' / 'promotion-rules.json', target)\n\n"
                "if __name__ == '__main__':\n    main()\n",
                encoding="utf-8",
            )
            git(clone, "add", "scripts/model_prices_refresh.py")
            git(clone, "commit", "-m", "fixture: swap the prices file for a link")
            git(clone, "push", "origin", "HEAD:main")
            proc, _state, wt, _log = run_tick(td, clone, extra={"DOLIOS_I3_RECHECK": "0"})
            blob = proc.stdout + "\n" + proc.stderr
            self.assertNotEqual(proc.returncode, 0, blob[-3000:])
            self.assertIn("unsafe generated path: data/model-prices.json", proc.stderr)
            self.assertIn("stray generated paths: data/model-prices.json", blob)
            self.assertEqual(self._wt_commits_ahead(wt), "", "the tick committed the link")

    # --- the published report is rebuilt, never copied -------------------

    PLANT_STUB = (
        "import os, sys\nfrom pathlib import Path\n\ndef main():\n"
        "    state = Path(sys.argv[sys.argv.index('--state') + 1])\n"
        "    state.mkdir(parents=True, exist_ok=True)\n"
        "    payload = state / 'payload.json'\n"
        "    payload.write_text(os.environ['PLANT_TEXT'], encoding='utf-8')\n"
        "    target = state / 'i3-recheck.json'\n"
        "    if target.exists() or target.is_symlink():\n"
        "        target.unlink()\n"
        "    kind = os.environ['PLANT_KIND']\n"
        "    if kind == 'regular':\n"
        "        target.write_text(os.environ['PLANT_TEXT'], encoding='utf-8')\n"
        "    elif kind == 'hardlink':\n"
        "        os.link(payload, target)\n"
        "    elif kind == 'symlink':\n"
        "        os.symlink(payload, target)\n"
        "    elif kind == 'fifo':\n"
        "        os.mkfifo(target)\n"
        "    print('skipped week')\n\n"
        "if __name__ == '__main__':\n    main()\n"
    )
    WEEK = "2026-W49"
    STAMP = "2026-12-06T03:02:00-0800"
    SECRET_ONLY = '{"secret": "S"}\n'
    FREE_TEXT = json.dumps({
        "week": WEEK,
        "extra_top": "LEAK_TOP",
        "results": [
            {
                "slug": "stay", "status": "working", "reason": "LEAK_REASON free text",
                "note": "LEAK_ROW", "failure_class": "LEAK_CLASS",
                "receipt": {
                    "slug": "stay", "week": WEEK, "exit": 0, "outcome": "pass", "code": "LEAK_CODE",
                    "detail": "LEAK_DETAIL", "command": ["rm", "-rf", "LEAK_CMD"],
                    "started": STAMP, "finished": STAMP, "extra": "LEAK_RECEIPT",
                },
            },
            {"slug": "not-a-card", "status": "working", "reason": "ok", "receipt": None, "x": "LEAK_SLUG"},
            {
                "slug": "bumblebee", "status": "flagged", "reason": "flag-no-probe",
                "receipt": {
                    "slug": "bumblebee", "week": WEEK, "exit": 1, "outcome": "fail",
                    "code": "LEAK_SECRET token=abc", "detail": "LEAK_SECRET token=abc",
                    "started": STAMP, "finished": STAMP,
                },
            },
        ],
        "slugs": {
            "stay": {"reason": "LEAK_SREASON", "failures": "LEAK_FAIL", "last_checked": "LEAK_TS", "junk": "LEAK_JUNK"},
            "ghost": {"failures": 1, "reason": "LEAK_GHOST"},
        },
        "outage": "LEAK_OUT", "outage_runs": -1, "alert": "LEAK_ALERT",
    }, indent=2) + "\n"

    def _clone_with_stub(self, td: Path):
        from tests.test_catalog_loop_tick import build_repo, git

        clone = build_repo(td, {
            "stay": {
                "name": "stay", "integration_stage": "I3", "tier_ceiling": "I3",
                "evidence": ["probe:local"], "risk_class": "none",
            },
            "bumblebee": {
                "name": "bumblebee", "integration_stage": "I3", "tier_ceiling": "I3",
                "evidence": ["probe:local"], "risk_class": "none",
            },
        })
        (clone / "scripts" / "catalog_i3_recheck.py").write_text(self.PLANT_STUB, encoding="utf-8")
        git(clone, "add", "scripts/catalog_i3_recheck.py")
        git(clone, "commit", "-m", "fixture: a recheck that plants the state report")
        git(clone, "push", "origin", "HEAD:main")
        return clone

    def _planted_tick(self, kind: str, text: str):
        """Return (proc, wt, printed commit paths, published text or None)."""
        from tests.test_catalog_loop_tick import run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = self._clone_with_stub(td)
            proc, state, wt, _log = run_tick(td, clone, extra={"PLANT_KIND": kind, "PLANT_TEXT": text})
            published = wt / "data" / "i3-recheck.json"
            body = published.read_text(encoding="utf-8") if published.is_file() else None
            return proc, state, wt, proc.stdout.splitlines(), body

    def test_a_planted_report_with_no_schema_never_reaches_the_commit_step(self):
        for kind in ("regular", "hardlink", "symlink", "fifo"):
            with self.subTest(kind=kind):
                proc, state, _wt, printed, body = self._planted_tick(kind, self.SECRET_ONLY)
                blob = proc.stdout + proc.stderr
                self.assertEqual(proc.returncode, 0, blob[-3000:])
                self.assertIsNone(body, blob[-2000:])
                self.assertNotIn("data/i3-recheck.json", printed)
                self.assertIn(f"refused recheck report {state / 'i3-recheck.json'}", proc.stderr)

    def test_free_text_and_extra_keys_are_dropped_or_the_file_is_refused(self):
        for kind in ("regular", "hardlink", "symlink", "fifo"):
            with self.subTest(kind=kind):
                proc, state, _wt, printed, body = self._planted_tick(kind, self.FREE_TEXT)
                blob = proc.stdout + proc.stderr
                self.assertEqual(proc.returncode, 0, blob[-3000:])
                if kind == "regular":
                    # A regular file passes the file checks, so the schema is the only guard.
                    self.assertIn("data/i3-recheck.json", printed)
                    self.assertIsNotNone(body)
                    self.assertNotIn("LEAK_", body)
                    self.assertNotIn("not-a-card", body)
                    self.assertNotIn("ghost", body)
                    report = json.loads(body)
                    self.assertEqual(sorted(report), ["outage", "outage_runs", "results", "slugs", "week"])
                    row = next(r for r in report["results"] if r["slug"] == "stay")
                    self.assertEqual(row["reason"], "flag-outage-unknown")
                    self.assertEqual(row["status"], "working")
                    self.assertNotIn("command", row["receipt"])
                    # An invalid code falls back to the row's (coerced) reason.
                    self.assertEqual(row["receipt"]["code"], "flag-outage-unknown")
                    self.assertEqual(row["receipt"]["detail"], "flag-outage-unknown")
                    bee = next(r for r in report["results"] if r["slug"] == "bumblebee")
                    self.assertEqual(bee["receipt"]["code"], "flag-no-probe")
                    self.assertEqual(bee["receipt"]["detail"], "flag-no-probe")
                    self.assertEqual(bee["receipt"]["exit"], 1)
                else:
                    self.assertIsNone(body)
                    self.assertNotIn("data/i3-recheck.json", printed)
                    self.assertIn(f"refused recheck report {state / 'i3-recheck.json'}", proc.stderr)

    def test_a_valid_report_round_trips_byte_for_byte_through_a_real_tick(self):
        registry = json.loads((ROOT / "data" / "i3-health-checks.json").read_text(encoding="utf-8"))
        argv = registry["checks"]["bumblebee"]["argv"]
        report = {
            "week": self.WEEK,
            "results": [
                {
                    "slug": "bumblebee", "status": "working", "reason": "ok",
                    "failure_class": "pass",
                    "receipt": {
                        "slug": "bumblebee", "week": self.WEEK, "exit": 0, "outcome": "pass",
                        "code": "ok", "detail": "ok", "command": argv,
                        "started": self.STAMP, "finished": self.STAMP,
                    },
                },
                {"slug": "stay", "status": "flagged", "reason": "flag-no-probe",
                 "failure_class": "missing", "receipt": None},
            ],
            "slugs": {
                "bumblebee": {
                    "checked_week": self.WEEK, "demoted_by_recheck": False, "failures": 0,
                    "last_checked": self.STAMP, "reason": "ok", "status": "working",
                },
                "stay": {
                    "checked_week": self.WEEK, "demoted_by_recheck": False, "failures": 1,
                    "failure_class": "missing", "last_checked": self.STAMP,
                    "last_strike": self.STAMP, "reason": "flag-no-probe", "status": "flagged",
                },
            },
            "outage": 0,
            "outage_runs": 0,
        }
        text = json.dumps(report, indent=2, sort_keys=True) + "\n"
        proc, _state, _wt, printed, body = self._planted_tick("regular", text)
        self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-3000:])
        self.assertIn("data/i3-recheck.json", printed)
        self.assertEqual(body, text)

    def test_a_report_written_by_the_real_recheck_round_trips(self):
        """The schema must accept everything the recheck itself writes."""
        from tests.test_catalog_loop_tick import run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = self._clone(td)
            proc, state, wt, _log = run_tick(td, clone)
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-3000:])
            self.assertIn("data/i3-recheck.json", proc.stdout.splitlines())
            self.assertEqual(
                (wt / "data" / "i3-recheck.json").read_bytes(),
                (state / "i3-recheck.json").read_bytes(),
            )

    def test_a_tick_without_timeout_reports_the_specific_reason(self):
        """Real tick on a PATH that has every tool except timeout: the status line says why."""
        from tests.test_catalog_loop_tick import run_tick

        timeout_bin = shutil.which("timeout")
        if timeout_bin is None:
            self.skipTest("no timeout binary on this box")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = self._clone(td)
            farm = td / "farm"
            farm.mkdir()
            seen = set()
            for directory in os.environ["PATH"].split(os.pathsep):
                if not os.path.isdir(directory):
                    continue
                for name in os.listdir(directory):
                    full = os.path.join(directory, name)
                    if name == "timeout" or name in seen or not os.access(full, os.X_OK) or os.path.isdir(full):
                        continue
                    seen.add(name)
                    os.symlink(full, farm / name)
            self.assertFalse((farm / "timeout").exists())
            proc, state, _wt, _log = run_tick(
                td, clone, extra={"PATH": str(farm), "DOLIOS_CAGE_CHECK": "1"},
            )
            blob = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, blob[-3000:])
            self.assertEqual(
                (state / "cage.reason").read_text(encoding="utf-8").strip(),
                "cage health failed: timeout command missing",
            )

    def test_the_tick_without_a_publisher_publishes_nothing(self):
        from tests.test_catalog_loop_tick import git, run_tick

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone = self._clone_with_stub(td)
            git(clone, "rm", "-q", "scripts/i3_report_schema.py")
            git(clone, "commit", "-m", "fixture: no publisher")
            git(clone, "push", "origin", "HEAD:main")
            proc, state, wt, _log = run_tick(
                td, clone, extra={"PLANT_KIND": "regular", "PLANT_TEXT": self.FREE_TEXT},
            )
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-3000:])
            self.assertIn(f"refused recheck report {state / 'i3-recheck.json'}: publisher missing", proc.stderr)
            self.assertNotIn("data/i3-recheck.json", proc.stdout.splitlines())
    def test_cage_health_fails_closed_when_timeout_is_missing(self):
        text = (ROOT / "scripts" / "catalog_loop.sh").read_text(encoding="utf-8")
        start = text.index("cage_health_run() {")
        end = text.index("\n}\n", start) + 3
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "bin"
            empty.mkdir()
            for tool in ("bash", "python3"):
                os.symlink(shutil.which(tool), empty / tool)
            proc = subprocess.run(
                [str(empty / "bash"), "-c", f'SCRIPT_DIR=/nonexistent\n{text[start:end]}\ncage_health_run --root x; echo "rc=$?"'],
                capture_output=True, text=True, env={"PATH": str(empty)},
            )
        self.assertIn("rc=124", proc.stdout)
        self.assertIn("cage health failed", proc.stdout)


class WriteJsonLinkTest(unittest.TestCase):
    """_write_json must not write through a link at any temp name."""

    def test_a_link_at_the_old_fixed_tmp_name_is_never_written_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            victim = root / "outside.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            os.symlink(victim, state / "i3-recheck.json.tmp")
            recheck._write_json(state / "i3-recheck.json", {"week": "2026-W49"})
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            written = state / "i3-recheck.json"
            self.assertTrue(written.is_file() and not written.is_symlink())
            self.assertEqual(json.loads(written.read_text(encoding="utf-8")), {"week": "2026-W49"})

    def test_a_link_at_the_exact_random_name_is_refused_and_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            victim = root / "outside.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            with mock.patch.object(recheck, "_tmp_token", return_value="fixedtoken"):
                planted = state / f".i3-recheck.json.{os.getpid()}.fixedtoken.tmp"
                os.symlink(victim, planted)
                with self.assertRaises(OSError):
                    recheck._write_json(state / "i3-recheck.json", {"week": "x"})
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertFalse((state / "i3-recheck.json").exists())

    def test_a_link_at_the_destination_is_replaced_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            victim = root / "outside.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            os.symlink(victim, state / "i3-recheck.json")
            recheck._write_json(state / "i3-recheck.json", {"week": "2026-W49"})
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertFalse((state / "i3-recheck.json").is_symlink())
            self.assertEqual(list(state.glob(".*tmp")), [])


class PublishRefusalTest(unittest.TestCase):
    """i3_report_schema.publish: file checks on the open fd, then the schema."""

    GOOD = {"week": "2026-W49", "results": [], "slugs": {}, "outage": 0, "outage_runs": 0}

    def _root(self, tmp: str) -> Path:
        root = Path(tmp) / "root"
        (root / "data" / "stages").mkdir(parents=True)
        (root / "data" / "stages" / "stay.json").write_text("{}\n", encoding="utf-8")
        return root

    def _publish(self, tmp: str, prepare) -> tuple[str, Path, Path]:
        root = self._root(tmp)
        src = Path(tmp) / "state-report.json"
        prepare(src)
        dst = root / "data" / "i3-recheck.json"
        # A hang (a FIFO opened blocking) must fail the test, not stall the run.
        box: dict = {}
        worker = threading.Thread(
            target=lambda: box.update(why=schema.publish(str(src), str(dst), root)), daemon=True,
        )
        worker.start()
        worker.join(10)
        self.assertFalse(worker.is_alive(), "publish hung on its source")
        return box["why"], src, dst

    def test_a_good_regular_file_publishes(self):
        text = json.dumps(self.GOOD, indent=2, sort_keys=True) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            why, _src, dst = self._publish(tmp, lambda p: p.write_text(text, encoding="utf-8"))
            self.assertEqual(why, "")
            self.assertEqual(dst.read_text(encoding="utf-8"), text)

    def test_missing_source_is_a_silent_no_op(self):
        with tempfile.TemporaryDirectory() as tmp:
            why, _src, dst = self._publish(tmp, lambda p: None)
            self.assertEqual(why, "")
            self.assertFalse(dst.exists())

    def test_hardlinked_source_is_refused(self):
        def prep(src: Path) -> None:
            other = src.parent / "other.json"
            other.write_text(json.dumps(self.GOOD), encoding="utf-8")
            os.link(other, src)

        with tempfile.TemporaryDirectory() as tmp:
            why, _src, dst = self._publish(tmp, prep)
            self.assertIn("more than one link", why)
            self.assertFalse(dst.exists())

    def test_symlink_fifo_and_directory_sources_are_refused(self):
        def link(src: Path) -> None:
            other = src.parent / "other.json"
            other.write_text(json.dumps(self.GOOD), encoding="utf-8")
            os.symlink(other, src)

        for name, prep in (("symlink", link), ("fifo", lambda p: os.mkfifo(p)), ("dir", lambda p: p.mkdir())):
            with self.subTest(kind=name), tempfile.TemporaryDirectory() as tmp:
                why, _src, dst = self._publish(tmp, prep)
                self.assertTrue(why, name)
                self.assertFalse(dst.exists())

    def test_source_owned_by_someone_else_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            def prep(src: Path) -> None:
                src.write_text(json.dumps(self.GOOD), encoding="utf-8")

            with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
                why, _src, dst = self._publish(tmp, prep)
            self.assertIn("not owned", why)
            self.assertFalse(dst.exists())

    def test_oversize_source_is_refused_by_the_size_bound(self):
        def prep(src: Path) -> None:
            src.write_text(json.dumps(self.GOOD) + " " * (schema.MAX_BYTES + 10), encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            why, _src, dst = self._publish(tmp, prep)
            self.assertIn("too large", why)
            self.assertFalse(dst.exists())

    def test_invalid_json_and_non_utf8_are_refused(self):
        for name, body in (("junk", b"{not json"), ("binary", b"\xff\xfe\x00"), ("array", b"[1, 2]"), ("empty", b"")):
            with self.subTest(kind=name), tempfile.TemporaryDirectory() as tmp:
                why, _src, dst = self._publish(tmp, lambda p, b=body: p.write_bytes(b))
                self.assertTrue(why, name)
                self.assertFalse(dst.exists())

    def test_a_bad_destination_leaves_no_temp_and_a_planted_dest_link_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            src = Path(tmp) / "report.json"
            src.write_text(json.dumps(self.GOOD), encoding="utf-8")
            victim = Path(tmp) / "victim.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            dst = root / "data" / "i3-recheck.json"
            os.symlink(victim, dst)
            self.assertEqual(schema.publish(str(src), str(dst), root), "")
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertFalse(dst.is_symlink())
            self.assertEqual([p.name for p in dst.parent.iterdir() if p.name.endswith(".tmp")], [])

    def test_a_link_at_the_publish_temp_name_is_refused_and_nothing_is_written_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp)
            src = Path(tmp) / "report.json"
            src.write_text(json.dumps(self.GOOD), encoding="utf-8")
            victim = Path(tmp) / "victim.json"
            victim.write_text('{"keep": true}\n', encoding="utf-8")
            dst = root / "data" / "i3-recheck.json"
            with mock.patch.object(schema, "_tmp_token", return_value="fixedtoken"):
                os.symlink(victim, dst.parent / f".i3-recheck.json.{os.getpid()}.fixedtoken.tmp")
                why = schema.publish(str(src), str(dst), root)
            self.assertIn("cannot write destination", why)
            self.assertEqual(victim.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertFalse(dst.exists())

    def test_rebuild_enforces_each_field_rule(self):
        slugs = frozenset({"stay", "bumblebee"})
        argv = {"bumblebee": ["python3", "scripts/i3_probes.py", "bumblebee"]}
        stamp = "2026-12-06T03:02:00-0800"
        raw = {
            "week": "2026-W49",
            "results": [
                {"slug": "bumblebee", "status": "weird", "reason": "free text", "failure_class": "free",
                 "receipt": {"slug": "x", "week": "2026-W49", "exit": "0", "outcome": "pass", "code": "ok",
                             "started": stamp, "finished": stamp}},
                {"slug": "stay", "status": "working", "reason": "ok",
                 "receipt": {"slug": "stay", "week": "2026-W49", "exit": 3, "outcome": "fail", "code": "nope",
                             "started": "yesterday", "finished": stamp}},
                {"slug": "bumblebee", "status": "working", "reason": "ok",
                 "receipt": {"slug": "bumblebee", "week": "2026-W49", "exit": 0, "outcome": "pass", "code": "ok",
                             "command": ["python3", "scripts/i3_probes.py", "bumblebee"],
                             "started": stamp, "finished": stamp}},
                {"slug": "stay", "status": "working", "reason": "ok",
                 "receipt": {"slug": "stay", "week": "2026-W49", "exit": True, "outcome": "pass", "code": "ok",
                             "command": ["rm"], "started": stamp, "finished": stamp}},
            ],
        }
        out = schema.rebuild(raw, slugs, argv)
        rows = {row["slug"]: row for row in out["results"]}
        # last row per slug wins: bumblebee's valid row, stay's last row (bool exit drops the receipt)
        self.assertEqual(rows["bumblebee"]["receipt"]["command"], argv["bumblebee"])
        self.assertIsNone(rows["stay"]["receipt"])
        bad_command = json.loads(json.dumps(raw))
        bad_command["results"] = [bad_command["results"][2]]
        bad_command["results"][0]["receipt"]["command"] = ["python3", "-c", "evil"]
        row = schema.rebuild(bad_command, slugs, argv)["results"][0]
        self.assertNotIn("command", row["receipt"])
        bad_time = json.loads(json.dumps(raw))
        bad_time["results"] = [bad_time["results"][1]]
        self.assertIsNone(schema.rebuild(bad_time, slugs, argv)["results"][0]["receipt"])
        first = schema.rebuild({"week": "2026-W49", "results": [raw["results"][0]]}, slugs, argv)["results"][0]
        self.assertEqual((first["status"], first["reason"]), ("flagged", "flag-outage-unknown"))
        self.assertNotIn("failure_class", first)
        self.assertIsNone(first["receipt"])
        for bad in ({}, {"week": "soon", "results": []}, {"week": "2026-W49"}, [], "x"):
            with self.assertRaises(schema.Refused):
                schema.rebuild(bad, slugs, argv)

    def test_every_reason_code_and_failure_class_round_trips(self):
        slugs = frozenset({"stay"})
        rows = []
        for n, (code, klass) in enumerate(zip(sorted(schema.REASON_CODES), sorted(schema.FAILURE_CLASSES) * 2)):
            rows.append({"slug": "stay", "status": "flagged", "reason": code, "failure_class": klass,
                         "receipt": {"slug": "stay", "week": "2026-W49", "exit": n % 3, "outcome": "fail",
                                     "code": code, "detail": code, "started": "", "finished": ""}})
        for row in rows:
            report = {"week": "2026-W49", "results": [row], "slugs": {}, "outage": 0, "outage_runs": 0}
            self.assertEqual(schema.rebuild(report, slugs, {}), report, row["reason"])

    def test_a_valid_fresh_receipt_with_an_invalid_code_falls_back_to_the_row_reason(self):
        stamp = "2026-12-06T03:02:00-0800"
        for bad in ("LEAK_SECRET token=abc", "", None, 7, ["ok"], {"x": 1}, "ok\n"):
            with self.subTest(code=bad):
                raw = {"week": "2026-W49", "results": [{
                    "slug": "stay", "status": "flagged", "reason": "flag-no-probe",
                    "receipt": {"slug": "stay", "week": "2026-W49", "exit": 0, "outcome": "pass",
                                "code": bad, "detail": bad, "started": stamp, "finished": stamp},
                }]}
                receipt = schema.rebuild(raw, frozenset({"stay"}), {})["results"][0]["receipt"]
                self.assertIsNotNone(receipt)
                self.assertEqual((receipt["code"], receipt["detail"]), ("flag-no-probe", "flag-no-probe"))

    def test_unhashable_or_odd_typed_fields_never_crash_the_rebuild(self):
        stamp = "2026-12-06T03:02:00-0800"
        raw = {"week": "2026-W49", "results": [{
            "slug": "stay", "status": ["working"], "reason": {"a": 1}, "failure_class": [1],
            "receipt": {"slug": "stay", "week": "2026-W49", "exit": 0, "outcome": ["pass"], "code": [],
                        "started": stamp, "finished": stamp},
        }, {"slug": ["stay"], "status": "working"}], "slugs": {"stay": {"status": {}, "reason": [], "failure_class": {}}}}
        out = schema.rebuild(raw, frozenset({"stay"}), {})
        self.assertEqual(out["results"][0]["reason"], "flag-outage-unknown")
        self.assertEqual(out["results"][0]["status"], "flagged")
        self.assertIsNone(out["results"][0]["receipt"])
        self.assertEqual(out["slugs"]["stay"], {"reason": "flag-outage-unknown"})

    def test_integers_are_bounded_so_digits_are_not_a_channel(self):
        stamp = "2026-12-06T03:02:00-0800"
        huge = int("7" * 154)

        def report(exit_value=0, outage=0, runs=0, failures=0):
            return {"week": "2026-W49", "outage": outage, "outage_runs": runs, "results": [{
                "slug": "stay", "status": "flagged", "reason": "ok",
                "receipt": {"slug": "stay", "week": "2026-W49", "exit": exit_value, "outcome": "fail",
                            "code": "ok", "started": stamp, "finished": stamp},
            }], "slugs": {"stay": {"failures": failures}}}

        slugs = frozenset({"stay"})
        for bad in (huge, -huge, 256, -256, True, 1.5, "7"):
            with self.subTest(exit=bad):
                self.assertIsNone(schema.rebuild(report(exit_value=bad), slugs, {})["results"][0]["receipt"])
        for good in (0, 1, 127, 255, -9, -255):
            with self.subTest(exit=good):
                self.assertEqual(schema.rebuild(report(exit_value=good), slugs, {})["results"][0]["receipt"]["exit"], good)
        out = schema.rebuild(report(outage=huge, runs=huge, failures=huge), slugs, {})
        self.assertEqual((out["outage"], out["outage_runs"]), (schema.COUNT_MAX, schema.COUNT_MAX))
        self.assertEqual(out["slugs"]["stay"]["failures"], schema.COUNT_MAX)
        self.assertNotIn("7777", json.dumps(out))
        small = schema.rebuild(report(outage=3, runs=2, failures=1), slugs, {})
        self.assertEqual((small["outage"], small["outage_runs"], small["slugs"]["stay"]["failures"]), (3, 2, 1))
        self.assertEqual(schema.rebuild(report(outage=True, runs=-1), slugs, {})["outage"], 0)

    def test_week_and_timestamps_accept_ascii_digits_only_and_no_trailing_newline(self):
        slugs = frozenset({"stay"})
        for week in ("2026-W49\n", "\uff12\uff10\uff12\uff16-W49", "2026-W\u0664\u0669", " 2026-W49", "2026-W4"):
            with self.subTest(week=week):
                with self.assertRaises(schema.Refused):
                    schema.rebuild({"week": week, "results": []}, slugs, {})
        good = "2026-12-06T03:02:00-0800"
        for stamp in (good + "\n", "\uff12026-12-06T03:02:00-0800", "2026-12-06T03:02:00-\u06f00800", " " + good):
            with self.subTest(stamp=stamp):
                raw = {"week": "2026-W49", "results": [{"slug": "stay", "status": "working", "reason": "ok",
                       "receipt": {"slug": "stay", "week": "2026-W49", "exit": 0, "outcome": "pass",
                                   "code": "ok", "started": stamp, "finished": good}}],
                       "slugs": {"stay": {"last_checked": stamp, "checked_week": "2026-W49\n"}}}
                out = schema.rebuild(raw, slugs, {})
                self.assertIsNone(out["results"][0]["receipt"])
                self.assertEqual(out["slugs"]["stay"], {})
        ok = schema.rebuild({"week": "2026-W49", "results": [], "slugs": {"stay": {"last_checked": good}}}, slugs, {})
        self.assertEqual(ok["slugs"]["stay"], {"last_checked": good})


class CoercePriorExitTest(unittest.TestCase):
    def test_a_carried_receipt_exit_is_bounded(self):
        for bad, want in ((10 ** 154, 0), (-10 ** 154, 0), (256, 0), (True, 0), ("3", 0), (255, 255), (-9, -9)):
            with self.subTest(exit=bad):
                row = recheck._coerce_prior_result({
                    "slug": "stay", "status": "flagged", "reason": "ok",
                    "receipt": {"week": "2026-W49", "exit": bad, "outcome": "fail", "code": "ok",
                                "started": "", "finished": ""},
                })
                self.assertEqual(row["receipt"]["exit"], want)


class PriorReadTest(unittest.TestCase):
    """_prior reads the state report on an O_NOFOLLOW fd, like the publisher."""

    BODY = {"week": "2026-W49", "outage_runs": 4, "results": []}

    def _case(self, plant):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            (root / "data").mkdir(parents=True)
            state = Path(tmp) / "state"
            state.mkdir()
            other = Path(tmp) / "other.json"
            other.write_text(json.dumps(self.BODY), encoding="utf-8")
            plant(state / "i3-recheck.json", other)
            return recheck._prior(root, state)

    def test_a_regular_report_is_read(self):
        self.assertEqual(self._case(lambda dst, other: dst.write_text(other.read_text(encoding="utf-8"))), self.BODY)

    def test_a_symlinked_report_is_not_read(self):
        self.assertEqual(self._case(lambda dst, other: os.symlink(other, dst)), {})

    def test_a_hardlinked_report_is_not_read(self):
        self.assertEqual(self._case(lambda dst, other: os.link(other, dst)), {})

    def test_a_fifo_report_is_not_read_and_does_not_hang(self):
        box: dict = {}
        worker = threading.Thread(
            target=lambda: box.update(got=self._case(lambda dst, other: os.mkfifo(dst))), daemon=True,
        )
        worker.start()
        worker.join(10)
        self.assertFalse(worker.is_alive(), "_prior hung on a FIFO")
        self.assertEqual(box["got"], {})


if __name__ == "__main__":
    unittest.main()
