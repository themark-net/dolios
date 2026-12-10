"""One supersede recheck lane against a local bare remote.

The lane may push only data/supersede-watchlist.json. An extra dirty file
parks and leaves the remote where it was. No network and no real model lock.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from tests.lane_key import setUpModule, tearDownModule  # noqa: F401  fake key, fix #53 gate

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "supersede_recheck_lane.sh"

WATCH = {
    "version": 1,
    "candidate_min_parts": 2,
    "recheck_days": 30,
    "projects": [
        {
            "name": "Old Tool",
            "url": "https://example.com/old-tool",
            "what": "A public page to recheck.",
            "coverage": {
                "track": "none",
                "catalog": "none",
                "evaluate": "none",
                "integrate": "none",
            },
            "verdict": "watch",
            "reason": "fixture",
            "last_checked": "2020-01-01",
        }
    ],
}


def git(repo, *args):
    env = os.environ.copy()
    env.update({
        "GIT_AUTHOR_NAME": "Lane",
        "GIT_AUTHOR_EMAIL": "lane@example.com",
        "GIT_COMMITTER_NAME": "Lane",
        "GIT_COMMITTER_EMAIL": "lane@example.com",
        "GIT_TERMINAL_PROMPT": "0",
    })
    subprocess.check_call(["git", *args], cwd=repo, env=env)


def write_grok(path: Path, extra: bool) -> None:
    extra_line = "printf '%s\\n' extra > extra.txt\n" if extra else ""
    path.write_text(
        "#!/bin/sh\n"
        "set -e\n"
        "if [ \"${DOLIOS_MODEL_LOCK_HELD:-}\" != \"1\" ]; then\n"
        "  echo \"model lock not held\" >&2\n"
        "  exit 1\n"
        "fi\n"
        + extra_line
        + "python3 - <<'PY'\n"
        "import json\n"
        "from pathlib import Path\n"
        "p = Path('data/supersede-watchlist.json')\n"
        "doc = json.loads(p.read_text())\n"
        "for proj in doc['projects']:\n"
        "    proj['last_checked'] = '2026-11-08'\n"
        "p.write_text(json.dumps(doc, indent=2) + '\\n')\n"
        "PY\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def make_repo(td: Path):
    seed = td / "seed"
    bare = td / "origin.git"
    clone = td / "clone"
    seed.mkdir()
    subprocess.check_call(["git", "init", "-b", "main", str(seed)])
    git(seed, "config", "user.email", "lane@example.com")
    git(seed, "config", "user.name", "Lane")
    for rel in (
        "scripts/supersede_recheck_lane.sh",
        "scripts/supersede_check.py",
        "scripts/model_lock.sh",
        "scripts/gate_cloud_call.sh",
        "dolioslib/untrusted_text.py",
        "scripts/lane_cage.py",
        "scripts/quarantine_clone.py",  # lane_cage imports root_refusal / SLUG_RE from it
        "scripts/lane_cage_entry.sh",
        "scripts/lane_uds_forward.py",
    ):
        dest = seed / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
        dest.chmod(dest.stat().st_mode | stat.S_IEXEC)
    (seed / "data").mkdir()
    (seed / "data" / "supersede-watchlist.json").write_text(
        json.dumps(WATCH, indent=2) + "\n", encoding="utf-8"
    )
    git(seed, "add", ".")
    git(seed, "commit", "-m", "seed")
    subprocess.check_call(["git", "init", "--bare", str(bare)])
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-u", "origin", "main")
    subprocess.check_call(["git", "--git-dir", str(bare), "symbolic-ref", "HEAD", "refs/heads/main"])
    subprocess.check_call(["git", "clone", str(bare), str(clone)])
    git(clone, "config", "user.email", "lane@example.com")
    git(clone, "config", "user.name", "Lane")
    return clone, bare


def write_ok_prefetch(path: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        "root=\"${DOLIOS_QUARANTINE_DIR:?}\"\n"
        "printf '%s\\n' \"prefetch=ok slug=supersede-recheck projects=1 ok=1 path=${root}/supersede-recheck\"\n",
        encoding="utf-8",
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def run_lane(td: Path, clone: Path, grok: Path, extra=None, proc_timeout=90):
    state = td / "state"
    (state / "supersede").mkdir(parents=True)
    (state / "supersede" / "stale.txt").write_text("Old Tool (1 days)\n", encoding="utf-8")
    qroot = td / "quarantine"
    qroot.mkdir(parents=True, exist_ok=True)
    extra = dict(extra or {})
    env = os.environ.copy()
    env.update({
        "DOLIOS_LOOP_STATE": str(state),
        "DOLIOS_LOOP_REPO": str(clone),
        "DOLIOS_GROK_BIN": str(grok),
        "DOLIOS_MODEL_LOCK": str(td / "model.lock"),
        "GATE_CLOUD_ROOT": str(ROOT),
        "DOLIOS_CLOUD_YES": "1",
        "DOLIOS_CLOUD_MAX_USD": "99",
        "DOLIOS_DCG_DISABLE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "DOLIOS_QUARANTINE_DIR": str(qroot),
    })
    if "DOLIOS_SUPERSEDE_PREFETCH" not in extra:
        prefetch = td / "prefetch-ok.sh"
        write_ok_prefetch(prefetch)
        env["DOLIOS_SUPERSEDE_PREFETCH"] = str(prefetch)
    env.update(extra)
    proc = subprocess.run(
        ["bash", str(clone / "scripts" / "supersede_recheck_lane.sh")],
        cwd=td,
        env=env,
        capture_output=True,
        text=True,
        timeout=proc_timeout,
    )
    return proc, state


def main_sha(bare: Path) -> str:
    return subprocess.check_output(
        ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True
    ).strip()


def write_exec(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def running_podman() -> set[str]:
    try:
        proc = subprocess.run(["podman", "ps", "-q"], capture_output=True, text=True)
    except FileNotFoundError:
        return set()
    if proc.returncode != 0:
        return set()
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


class SupersedeRecheckLaneTest(unittest.TestCase):
    def test_updates_only_the_watchlist_on_the_bare_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True
            ).strip()
            grok = td / "grok"
            write_grok(grok, extra=False)
            proc, state = run_lane(td, clone, grok)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn(
                "dcg-fallback: guard.sh missing; built-in denylist not applied; command unchanged",
                proc.stderr,
            )
            after = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True
            ).strip()
            self.assertNotEqual(after, before)
            remote = subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/supersede-watchlist.json"],
                text=True,
            )
            self.assertIn("2026-11-08", remote)
            names = subprocess.check_output(
                ["git", "--git-dir", str(bare), "diff-tree", "--no-commit-id", "--name-only", "-r", after],
                text=True,
            )
            self.assertEqual(names.strip(), "data/supersede-watchlist.json")
            self.assertFalse((state / "supersede" / "recheck.dispatched").exists())
            self.assertEqual((state / "supersede" / "recheck.done").read_text().strip(), after)
            self.assertEqual((state / "supersede" / "LANDED_recheck").read_text().strip(), after)
            prompt = (state / "supersede" / "recheck.prompt").read_text(encoding="utf-8")
            for name in (
                "catalog-intake-dedupe",
                "catalog-eval-lane",
                "catalog-integrate-lane",
                "catalog-apply-and-ceiling",
                "catalog-loop-operator",
            ):
                self.assertIn(name, prompt)
            self.assertIn("Old Tool", prompt)
            self.assertFalse((state / "supersede" / "wt").exists())

    def test_extra_file_parks_and_does_not_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True
            ).strip()
            grok = td / "grok"
            write_grok(grok, extra=True)
            proc, state = run_lane(td, clone, grok)
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8")
            self.assertIn("unexpected", parked)
            after = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"], text=True
            ).strip()
            self.assertEqual(after, before)
            self.assertTrue((state / "supersede" / "recheck.dispatched").exists())
            self.assertFalse((state / "supersede" / "wt").exists())

    def test_lands_when_the_cage_reads_the_prefetched_readme(self):
        # Fail: the cage has no web tool, so a prompt that says "Public web"
        # never reads a README and never bumps last_checked. Recover: the host
        # prefetch is mounted read-only and the fake grok edits only after it
        # reads that file inside the cage.
        # tests/__init__.py points DOLIOS_PODMAN at fake_podman, which runs the
        # command on the host and never mounts. This test needs the real
        # rootless cage so a write into the quarantine tree is EROFS.
        if shutil.which("podman") is None or subprocess.run(
            ["podman", "image", "exists", "localhost/dolios-test:3.12"],
            capture_output=True,
        ).returncode != 0:
            self.skipTest("rootless podman and localhost/dolios-test:3.12 needed")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            qroot = td / "quarantine"
            tree = qroot / "supersede-recheck"
            proj = tree / "old-tool"
            prefetch = td / "prefetch.sh"
            write_exec(prefetch, f"""#!/bin/sh
set -eu
root="${{DOLIOS_QUARANTINE_DIR:?}}"
mkdir -p "$root/supersede-recheck/old-tool"
printf '%s\\n' 'PREFETCH-README-TOKEN' > "$root/supersede-recheck/old-tool/README.md"
printf '%s\\n' '| project | directory | status | files | reason | url |' > "$root/supersede-recheck/INDEX.md"
printf '%s\\n' '| Old Tool | old-tool | ok | README.md | | https://example.com/old-tool |' >> "$root/supersede-recheck/INDEX.md"
printf '%s\\n' "prefetch=ok slug=supersede-recheck projects=1 ok=1 path=$root/supersede-recheck"
""")
            grok = td / "grok"
            write_exec(grok, r"""#!/bin/sh
set -eu
prompt_file=
prev=
for arg in "$@"; do
  if [ "$prev" = "--prompt-file" ]; then
    prompt_file=$arg
  fi
  prev=$arg
done
export PROMPT_FILE="$prompt_file"
python3 - <<'PY'
import os, re, json, sys
from pathlib import Path
base = os.environ.get("DOLIOS_QUARANTINE_DIR", "")
readme = Path(base) / "supersede-recheck" / "old-tool" / "README.md"
try:
    text = readme.read_text(encoding="utf-8")
except OSError:
    sys.exit(0)
if "PREFETCH-README-TOKEN" not in text:
    sys.exit(0)
probe = Path(base) / "supersede-recheck" / "write-probe"
try:
    probe.write_text("x", encoding="utf-8")
    print("quarantine-write=ok")
except OSError:
    print("quarantine-write=fail")
prompt = Path(os.environ["PROMPT_FILE"]).read_text(encoding="utf-8")
match = re.search(r"set last_checked to (\d{4}-\d{2}-\d{2})", prompt)
if not match:
    sys.exit(0)
doc_path = Path("data/supersede-watchlist.json")
doc = json.loads(doc_path.read_text(encoding="utf-8"))
for proj in doc["projects"]:
    if proj["name"] == "Old Tool":
        proj["last_checked"] = match.group(1)
doc_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
""")
            proc, state = run_lane(td, clone, grok, extra={
                "DOLIOS_QUARANTINE_DIR": str(qroot),
                "DOLIOS_SUPERSEDE_PREFETCH": str(prefetch),
                "DOLIOS_PODMAN": "podman",
            }, proc_timeout=180)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertNotEqual(main_sha(bare), before)
            remote = subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/supersede-watchlist.json"],
                text=True,
            )
            today = subprocess.check_output(
                ["date", "+%Y-%m-%d"],
                text=True,
                env={**os.environ, "TZ": "America/Los_Angeles"},
            ).strip()
            self.assertIn(f'"last_checked": "{today}"', remote)
            prompt = (state / "supersede" / "recheck.prompt").read_text(encoding="utf-8")
            self.assertIn(str(tree), prompt)
            self.assertNotIn("Public web", prompt)
            self.assertIn("INDEX.md", prompt)
            log = (state / "supersede" / "recheck.log").read_text(encoding="utf-8")
            self.assertIn("quarantine-write=fail", log)
            self.assertFalse((proj / "write-probe").exists())

    def test_max_turns_parks_and_keeps_the_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            grok = td / "grok"
            write_exec(grok, "#!/bin/sh\nprintf '%s\\n' 'Error: max turns reached'\n"
                       "printf '%s\\n' 'I will call web_search'\nexit 1\n")
            proc, state = run_lane(td, clone, grok)
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8")
            self.assertTrue(parked.startswith("grok max turns reached"), parked)
            self.assertIn("model asked for web tools the cage withholds", parked)
            self.assertTrue((state / "supersede" / "recheck.dispatched").exists())
            self.assertFalse((state / "supersede" / "recheck.done").exists())
            self.assertEqual(main_sha(bare), before)

    def test_no_change_is_a_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            grok = td / "grok"
            write_exec(grok, "#!/bin/sh\nprintf '%s\\n' 'read only'\nexit 0\n")
            proc, state = run_lane(td, clone, grok)
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8")
            self.assertTrue(parked.startswith("no-change"), parked)
            self.assertIn("1 stale project", parked)
            self.assertFalse((state / "supersede" / "recheck.done").exists())
            self.assertTrue((state / "supersede" / "recheck.dispatched").exists())
            self.assertEqual(main_sha(bare), before)

    def test_timeout_parks_and_leaves_no_container(self):
        # Fail: a hung grok used to be "grok failed" and could leave the
        # container running. Recover: the cage timeout parks "grok timeout"
        # and this test removes any container the kill did not.
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            grok = td / "grok"
            write_exec(grok, "#!/bin/sh\nprintf '%s\\n' 'sleeping'\nsleep 30\nexit 0\n")
            before_ids = running_podman()
            leaked: set[str] = set()
            try:
                proc, state = run_lane(
                    td, clone, grok,
                    extra={"DOLIOS_SUPERSEDE_TIMEOUT": "2"},
                    proc_timeout=90,
                )
            finally:
                leaked = running_podman() - before_ids
                for cid in leaked:
                    subprocess.run(["podman", "rm", "-f", cid], capture_output=True)
            self.assertEqual(leaked, set(), "cage left a container running after timeout")
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8")
            self.assertTrue(parked.startswith("grok timeout"), parked)
            self.assertTrue((state / "supersede" / "recheck.dispatched").exists())
            self.assertEqual(main_sha(bare), before)

    def test_forbidden_tool_parks(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            grok = td / "grok"
            write_exec(grok, "#!/bin/sh\nprintf '%s\\n' 'permission required: web_search'\nexit 1\n")
            proc, state = run_lane(td, clone, grok)
            self.assertNotEqual(proc.returncode, 0)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8")
            self.assertTrue(parked.startswith("grok forbidden tool attempt"), parked)
            self.assertIn("web_search", parked)
            self.assertEqual(main_sha(bare), before)
            self.assertTrue((state / "supersede" / "recheck.dispatched").exists())

    def test_prefetch_failure_parks_before_grok(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            prefetch = td / "prefetch-fail.sh"
            write_exec(prefetch, "#!/bin/sh\nprintf '%s\\n' 'prefetch=fail reason=upstream down'\nexit 1\n")
            grok = td / "grok"
            write_exec(grok, "#!/bin/sh\nprintf '%s\\n' 'GROK-RAN'\nexit 0\n")
            proc, state = run_lane(td, clone, grok, extra={"DOLIOS_SUPERSEDE_PREFETCH": str(prefetch)})
            self.assertNotEqual(proc.returncode, 0)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8")
            self.assertTrue(parked.startswith("host prefetch failed:"), parked)
            self.assertIn("upstream down", parked)
            log = state / "supersede" / "recheck.log"
            blob = proc.stdout + proc.stderr + (log.read_text(encoding="utf-8") if log.exists() else "")
            self.assertNotIn("GROK-RAN", blob)
            self.assertEqual(main_sha(bare), before)
            self.assertTrue((state / "supersede" / "recheck.dispatched").exists())

    def test_prefetch_skip_parks_before_grok(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_repo(td)
            before = main_sha(bare)
            prefetch = td / "prefetch-skip.sh"
            write_exec(
                prefetch,
                "#!/bin/sh\nprintf '%s\\n' 'prefetch=skip reason=no stale project matched the watchlist'\nexit 3\n",
            )
            grok = td / "grok"
            write_exec(grok, "#!/bin/sh\nprintf '%s\\n' 'GROK-RAN'\nexit 0\n")
            proc, state = run_lane(td, clone, grok, extra={"DOLIOS_SUPERSEDE_PREFETCH": str(prefetch)})
            self.assertNotEqual(proc.returncode, 0)
            parked = (state / "supersede" / "recheck.parked").read_text(encoding="utf-8").strip()
            self.assertEqual(parked, "no stale project matched the watchlist")
            log = state / "supersede" / "recheck.log"
            blob = proc.stdout + proc.stderr + (log.read_text(encoding="utf-8") if log.exists() else "")
            self.assertNotIn("GROK-RAN", blob)
            self.assertEqual(main_sha(bare), before)


if __name__ == "__main__":
    unittest.main()
