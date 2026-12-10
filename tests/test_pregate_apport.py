"""Pregate exports APPORT_REPORT_DIR under its scratch, then cleanup removes it.

Fail: a child of scripts/pregate.sh still sees the inherited /var/crash, or
the report directory is under /var, or it is still on disk after the run.
Recover: the export is on the pregate process after TMPDIR is set, so every
later check inherits a 0700 directory under $SCRATCH. The EXIT trap already
deletes $SCRATCH on success and failure. Delete a leftover scratch if a
killed pregate skipped that trap.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREGATE = ROOT / "scripts" / "pregate.sh"


class PregateApportTests(unittest.TestCase):
    def test_pregate_exports_apport_dir_under_scratch_and_removes_it(self) -> None:
        (ROOT / "tmp").mkdir(parents=True, exist_ok=True)
        base = Path(tempfile.mkdtemp(prefix="pregate-apport-", dir=ROOT / "tmp"))
        self.addCleanup(shutil.rmtree, base, True)
        tiny = base / "repo"
        tiny.mkdir()
        scripts = tiny / "scripts"
        scripts.mkdir()
        dest = scripts / "pregate.sh"
        shutil.copy(PREGATE, dest)
        dest.chmod(dest.stat().st_mode | stat.S_IEXEC)
        bin_dir = base / "bin"
        bin_dir.mkdir()
        sink = base / "seen.txt"
        wrapper = bin_dir / "python3"
        wrapper.write_text(
            "#!/bin/sh\n"
            "mode=missing\n"
            "if [ -n \"${APPORT_REPORT_DIR:-}\" ] && [ -d \"$APPORT_REPORT_DIR\" ]; then\n"
            "  mode=$(stat -c %a \"$APPORT_REPORT_DIR\")\n"
            "fi\n"
            "printf '%s %s\\n' \"${APPORT_REPORT_DIR-}\" \"$mode\" >> \"$APPORT_SINK\"\n"
            "exit 0\n",
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        subprocess.run(["git", "init", "-b", "main"], cwd=tiny, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "pregate-apport@example.com"],
            cwd=tiny,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "pregate-apport"],
            cwd=tiny,
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "add", "scripts/pregate.sh"], cwd=tiny, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "init"],
            cwd=tiny,
            check=True,
            capture_output=True,
        )
        state = base / "state"
        env = os.environ.copy()
        env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
        env["APPORT_REPORT_DIR"] = "/var/crash"
        env["APPORT_SINK"] = str(sink)
        env["PREGATE_STATE_ROOT"] = str(state)
        env["PREGATE_MAX_ROOT_LEN"] = "400"
        env["PREGATE_KEEP_RUNS"] = "1"
        env["DOLIOS_CBM_SHADOW"] = "0"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            ["bash", "scripts/pregate.sh", "--in-place", "--base", "HEAD", "--only", "orphans"],
            cwd=tiny,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        blob = proc.stdout + proc.stderr
        self.assertTrue(sink.is_file(), blob)
        good: list[tuple[str, str]] = []
        # Every python3 child, including the background orphan sampler, must see
        # the private report dir. One child that kept /var/crash fails the test.
        bad: list[str] = []
        for line in sink.read_text(encoding="utf-8").splitlines():
            parts = line.split(" ", 1)
            path, mode = (parts + [""])[:2]
            resolved = os.path.realpath(path) if path else ""
            if (
                not path
                or path == "/var/crash"
                or resolved == "/var"
                or resolved.startswith("/var" + os.sep)
            ):
                bad.append(line)
                continue
            if not resolved.startswith(str(state.resolve()) + os.sep):
                continue
            good.append((resolved, mode))
        self.assertFalse(bad, "a child saw no private report dir: %r\n%s" % (bad, blob))
        self.assertTrue(good, "no child saw a scratch report dir:\n%s\n%s" % (sink.read_text(encoding="utf-8"), blob))
        report, mode = good[-1]
        self.assertEqual(mode, "700", good)
        self.assertTrue(report.endswith("/apport"), report)
        scratch = Path(report).parent
        self.assertFalse(scratch.exists(), str(scratch))
        self.assertFalse(Path(report).exists(), report)


if __name__ == "__main__":
    unittest.main()
