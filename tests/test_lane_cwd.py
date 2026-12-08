"""Launch cwd vs prefetch: a start from $HOME must not park the default root.

dolios-catalog-loop.service uses WorkingDirectory=%h. systemd-run inherits that, and
quarantine_clone refuses a destination under the current directory, including
the default root under $HOME/.cache. eval_lane.sh and integrate_lane.sh cd to
the worktree before prefetch; catalog_loop.sh passes --working-directory=$WT.
refuse_reason is unchanged.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import quarantine_clone as qc
from tests.procutil import private_tmp
from tests.test_eval_lane import card, lane_env, make_fixture, write_grok

ROOT = Path(__file__).resolve().parents[1]
PIN = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

# Importable stand-in: lane_prefetch.py imports this module, then runs it.
# refuse_reason matches scripts/quarantine_clone.py (dest under cwd only).
# Constants and helpers are the subset lane_prefetch.py uses. No network.
STUB_CLONE = r'''#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")
URL_RE = re.compile(
    r"^https://(?:github\.com|gitlab\.com|codeberg\.org)/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+?(?:\.git)?/?$"
)
FULL_PIN_RE = re.compile(r"^[0-9a-f]{40}$")
RC_OVERSIZE = 6
RC_TIMEOUT = 7


def refuse_reason(dest: Path, cwd: Path) -> str:
    dest = dest.resolve()
    cwd = cwd.resolve()
    if dest == cwd or cwd in dest.parents:
        return f"destination {dest} is under the current directory (an agent working dir)"
    return ""


def default_root() -> Path:
    if os.environ.get("DOLIOS_QUARANTINE_DIR"):
        return Path(os.environ["DOLIOS_QUARANTINE_DIR"]).expanduser()
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache) / "dolios" / "quarantine"


def root_refusal(root: Path) -> str:
    return ""


def discard(dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)


def tree_bytes(dest: Path) -> int:
    return 1


class RunResult:
    def __init__(self, args, returncode, stdout, stderr, reason=""):
        self.args, self.returncode, self.stdout, self.stderr = args, returncode, stdout, stderr
        self.reason = reason

def run_group(cmd, env=None, cwd=None, timeout=None, watch=None, cap=0, poll=None):
    r = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return RunResult(list(cmd), r.returncode, r.stdout or "", r.stderr or "", "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--url")
    ap.add_argument("--pin")
    ap.add_argument("--root")
    ap.add_argument("--max-bytes", type=int, default=0)
    ap.add_argument("--timeout-secs", type=float, default=0)
    args = ap.parse_args()
    root = Path(args.root).expanduser() if args.root else default_root()
    dest = (root / args.slug).resolve()
    why = refuse_reason(dest, Path.cwd())
    if why:
        print(f"refused: {why}. Use the default quarantine root.", file=sys.stderr)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "QUARANTINE.json").write_text(
        json.dumps({"head": args.pin, "slug": args.slug}) + "\n", encoding="utf-8"
    )
    print(str(dest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _copy_lane_scripts(td: Path) -> Path:
    script_dir = td / "scripts"
    script_dir.mkdir()
    for name in (
        "eval_lane.sh",
        "integrate_lane.sh",
        "lane_git_env.sh",
        "lane_prefetch.sh",
        "lane_prefetch.py",
        "model_lock.sh",
        "gate_cloud_call.sh",
    ):
        src = ROOT / "scripts" / name
        if src.exists():
            shutil.copy2(src, script_dir / name)
            if name.endswith(".sh"):
                os.chmod(script_dir / name, (script_dir / name).stat().st_mode | stat.S_IEXEC)
    (script_dir / "quarantine_clone.py").write_text(STUB_CLONE, encoding="utf-8")
    os.chmod(script_dir / "quarantine_clone.py", 0o755)
    dolioslib = td / "dolioslib"
    dolioslib.mkdir()
    shutil.copy2(ROOT / "dolioslib" / "__init__.py", dolioslib / "__init__.py")
    shutil.copy2(ROOT / "dolioslib" / "untrusted_text.py", dolioslib / "untrusted_text.py")
    return script_dir


class LaneCwdTest(unittest.TestCase):
    def test_drivers_cd_to_wt_before_prefetch(self):
        for rel in ("scripts/eval_lane.sh", "scripts/integrate_lane.sh"):
            lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if 'lane_host_prefetch "$SLUG"' in line:
                    prev = "\n".join(lines[max(0, i - 3):i])
                    self.assertIn('cd "$WT"', prev, rel)
                    break
            else:
                self.fail("no lane_host_prefetch in %s" % rel)

    def test_prefetch_from_home_no_longer_parks(self):
        """eval_lane started with cwd=$HOME must cd to the worktree and prefetch.

        Without the cd, default dest ~/.cache/dolios/quarantine/<slug> is under
        $HOME and quarantine_clone exits 2. The stub uses that same refuse
        check and does not talk to the network.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            fake_home = td / "home"
            fake_home.mkdir()
            script_dir = _copy_lane_scripts(td)
            body = card(
                "widget",
                github="https://github.com/example/widget",
                pin=PIN,
            )
            clone, _bare = make_fixture(td, {"widget": body})
            state = td / "evalstate"
            grok = td / "bin" / "grok"
            write_grok(grok, "#!/bin/sh\nexit 99\n")
            env = lane_env(td, grok)
            env["HOME"] = str(fake_home)
            env.pop("DOLIOS_QUARANTINE_DIR", None)
            env.pop("XDG_CACHE_HOME", None)
            env["GATE_CLOUD_ROOT"] = str(ROOT)
            proc = subprocess.run(
                [
                    "bash", str(script_dir / "eval_lane.sh"),
                    "--root", str(clone),
                    "--state", str(state),
                    "--slug", "widget",
                    "--date", "1205",
                ],
                cwd=str(fake_home),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            progress = state / "progress.md"
            parked = state / "widget.parked"
            texts = proc.stdout + "\n" + proc.stderr
            if progress.is_file():
                texts += "\n" + progress.read_text(encoding="utf-8")
            if parked.is_file():
                texts += "\n" + parked.read_text(encoding="utf-8")
            self.assertNotIn("under the current directory", texts, texts[-4000:])
            self.assertTrue(progress.is_file(), texts[-4000:])
            self.assertIn("prefetch ok", progress.read_text(encoding="utf-8"), texts[-4000:])
            dest = fake_home / ".cache" / "dolios" / "quarantine" / "widget"
            self.assertTrue((dest / "QUARANTINE.json").is_file(), texts[-2000:])
            if parked.is_file():
                reason = parked.read_text(encoding="utf-8")
                self.assertNotIn("under the current directory", reason)
                self.assertNotIn("host prefetch failed", reason)

    def test_refuse_reason_still_rejects_dest_under_home_cwd(self):
        """The cwd guard is not weakened: default dest under $HOME still refuses."""
        # private_tmp lives under /tmp so dest is not inside this git checkout
        # (pregate TMPDIR is, and refuse_reason also rejects dest in a worktree).
        td = private_tmp(self, "dolios-cwd-refuse-")
        home = td / "home"
        home.mkdir()
        dest = home / ".cache" / "dolios" / "quarantine" / "widget"
        dest.parent.mkdir(parents=True)
        why = qc.refuse_reason(dest, home)
        self.assertIn("under the current directory", why)
        wt = td / "wt"
        wt.mkdir()
        self.assertEqual(qc.refuse_reason(dest, wt), "")
