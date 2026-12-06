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
import sys
import tempfile
import textwrap
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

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
    ["docker", "exec", "agent-cage-agent", "cat", "/usr/bin/git"],
    ["docker", "exec", "agent-cage-agent", "ls"],
    ["docker", "exec", "agent-cage-agent", "ls", "-l", "/usr/bin"],
    ["docker", "exec", "agent-cage-agent", "ls", "-la", "/bin/ls"],
    ["docker", "inspect", "agent-cage-agent"],
    ["docker", "inspect", "--format", "{{.State.Status}}", "agent-cage-agent"],
    ["docker", "ps"],
    ["docker", "version"],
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
                "PFY_DOCKER_BIN": os.environ.get("PFY_DOCKER_BIN"),
                "PFY_CAGE_AUTO_RECOVER": os.environ.get("PFY_CAGE_AUTO_RECOVER"),
                "PFY_CAGE_CHECK": os.environ.get("PFY_CAGE_CHECK"),
                "PYTHONDONTWRITEBYTECODE": os.environ.get("PYTHONDONTWRITEBYTECODE"),
            }
            os.environ["PATH"] = "/nonexistent"
            os.environ.pop("PFY_DOCKER_BIN", None)
            os.environ["PFY_CAGE_AUTO_RECOVER"] = "0"
            os.environ["PFY_CAGE_CHECK"] = "1"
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
            mass = [
                line for line in first
                if line.startswith("flag\t") and "treated as environment outage" in line
            ]
            self.assertGreaterEqual(len(mass), 5, first)
            sample = mass[0].split("\t", 2)[2]
            self.assertIn("class binary missing", sample)
            self.assertTrue(sample.startswith("mass failure ("), sample)
            self.assertTrue(sample.endswith("treated as environment outage"), sample)
            reasons = {line.split("\t", 2)[2] for line in mass}
            self.assertEqual(reasons, {sample})
            summary = next(line for line in first if line.startswith("summary\t"))
            self.assertIn(f"outage={len(mass)}", summary)
            self.assertIn("demoted=0", summary)
            self.assertTrue(any(line.startswith("outage\t") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in second), second)
            self.assertTrue(all(count == 0 for count in _failures(state).values()), _failures(state))
            report = json.loads((state / "i3-recheck.json").read_text(encoding="utf-8"))
            self.assertEqual(report["outage"], len(mass))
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
            self.assertFalse(any("environment outage" in line for line in first), first)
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
            self.assertTrue(any(line.startswith("flag\tdrop\tfailing 1/2:") for line in first), first)
            self.assertFalse(any(line.startswith("demote\t") for line in first), first)
            self.assertEqual(_failures(state)["drop"], 1)
            second = recheck.recheck(root, state, True, NOW)
            self.assertTrue(
                any("failing (forced, not counted)" in line for line in second),
                second,
            )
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
            old = os.environ.get("PFY_I3_RECHECK_FORCE")
            os.environ["PFY_I3_RECHECK_FORCE"] = "1"
            try:
                first = recheck.main(["--root", str(root), "--state", str(state)])
                second = recheck.main(["--root", str(root), "--state", str(state)])
            finally:
                if old is None:
                    os.environ.pop("PFY_I3_RECHECK_FORCE", None)
                else:
                    os.environ["PFY_I3_RECHECK_FORCE"] = old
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
            self.assertTrue(any(line.startswith("flag\tdrop\tfailing 1/2:") for line in failed), failed)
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
            self.assertTrue(any(line.startswith("flag\tdrop\tfailing 1/2:") for line in again), again)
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
                "PFY_DOCKER_BIN": os.environ.get("PFY_DOCKER_BIN"),
                "PFY_CAGE_AUTO_RECOVER": os.environ.get("PFY_CAGE_AUTO_RECOVER"),
            }
            os.environ["PATH"] = str(binary.parent)
            os.environ["PFY_DOCKER_BIN"] = str(binary)
            os.environ["PFY_CAGE_AUTO_RECOVER"] = "0"
            try:
                lines = recheck.recheck(root, root / "state", True, NOW)
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            self.assertTrue(any(line.startswith(f"flag\t{slug}\tcage-down:") for line in lines), lines)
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
            "PFY_DOCKER_BIN": os.environ.get("PFY_DOCKER_BIN"),
            "PFY_CAGE_AUTO_RECOVER": os.environ.get("PFY_CAGE_AUTO_RECOVER"),
            "EGRESS_FAIL": os.environ.get("EGRESS_FAIL"),
        }
        os.environ["PFY_DOCKER_BIN"] = str(binary)
        os.environ["PFY_CAGE_AUTO_RECOVER"] = "0"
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

    def test_failure_and_bad_stamps_are_not_a_cache(self):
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
                stamp = state / cage.EGRESS_STAMP
                self.assertFalse(stamp.is_file())
                os.environ.pop("EGRESS_FAIL", None)
                log.write_text("", encoding="utf-8")
                state.mkdir(parents=True, exist_ok=True)
                stamp.mkdir()
                self.assertEqual(cage.inspect_cage(state)[0], 0)
                self.assertEqual(cage.inspect_cage(state)[0], 0)
                self.assertEqual(_exec_lines(log), 2)
                log.write_text("", encoding="utf-8")
                stamp.rmdir()
                stamp.write_text("nope\n", encoding="utf-8")
                future = time.time() + 3600
                os.utime(stamp, (future, future))
                self.assertEqual(cage.inspect_cage(state)[0], 0)
                self.assertEqual(_exec_lines(log), 1)
            finally:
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
                    any(line.startswith(f"flag\t{slug}\trefused:") for line in lines),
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
            for _slug, argv in rows:
                self.assertIsNone(recheck.command_refusal(argv), argv)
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


if __name__ == "__main__":
    unittest.main()
