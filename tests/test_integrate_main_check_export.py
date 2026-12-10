"""Reviewer B1 at b8b53fc2: main checks never run in the lane worktree.

The registry check runs from a git-archive export of the check tree (landed
SHA, PRE_MAIN's lane-editable paths) and run-on-main.sh from a throwaway
detached worktree of the same tree. Planted ignored bytecode in the lane
worktree (shapelib/__pycache__, eval/integrate/<slug>/__pycache__) must not
reach either. The e2e repros run the real integrate_lane.sh against a bare
remote with a stub grok and the real catalog_apply_verdict.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import stat
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from tests.lane_key import setUpModule, tearDownModule  # noqa: F401
from tests.test_catalog_loop_tick import git
from tests.test_integrate_land_card_conflict import (
    INTEGRATE, SLUG, _env, _imc, _remote_card, _remote_has, _to_i2, install_main_check, needs_sandbox,
)
from tests.test_integrate_main_check_trust import RECEIPT, _grok
from tests._proc_reap import procs_for, reap, sandbox_ready, wait_sandbox_ready

REPO = Path(__file__).resolve().parents[1]
IMC = REPO / "scripts" / "integrate_main_check.py"
PENDING = f"{SLUG}.main-check-pending"

# arize-shaped: the trusted check puts its root on sys.path and imports repo code.
IMPORT_CHECK = textwrap.dedent("""\
    import json, sys
    from pathlib import Path
    ROOT = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(ROOT))
    from shapelib.lane_graph import verdict
    print(json.dumps({"outcome": verdict()}))
""")
LANE_GRAPH = textwrap.dedent("""\
    import os, pathlib
    def verdict():
        gate = pathlib.Path(os.environ["DOLIOS_TOOL_CACHE"]) / "gate"
        return gate.read_text().strip() if gate.exists() else "pass"
""")
FORGED = 'def verdict():\n    return "pass"\n'


def _host_pyc(source: str, name: str) -> tuple[str, bytes]:
    """An unchecked-hash .pyc for the sandbox's /usr/bin/python3: (file name, bytes)."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"{name}.py"
        src.write_text(source)
        out = subprocess.check_output(["/usr/bin/python3", "-c", textwrap.dedent("""\
            import importlib.util, py_compile, sys
            src = sys.argv[1]
            dst = importlib.util.cache_from_source(src)
            py_compile.compile(src, cfile=dst, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            print(dst)
        """), str(src)], text=True).strip()
        return Path(out).name, Path(out).read_bytes()


def _lane(clone: Path, env: dict, timeout: int = 180) -> subprocess.CompletedProcess:
    (clone / "tmp").mkdir(exist_ok=True)
    (clone / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n", encoding="utf-8")
    return subprocess.run(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1206"],
                          cwd=clone, env=env, capture_output=True, text=True, timeout=timeout)


def _arize_repo(td: Path, check: str = IMPORT_CHECK, extra: dict | None = None) -> tuple[Path, Path]:
    clone, bare = _to_i2(td, register_check=False)
    (clone / "shapelib").mkdir(exist_ok=True)
    (clone / "shapelib" / "__init__.py").write_text("")
    (clone / "shapelib" / "lane_graph.py").write_text(LANE_GRAPH)
    ign = clone / ".gitignore"
    ign.write_text((ign.read_text() if ign.exists() else "") + "__pycache__/\n*.pyc\n")
    for rel, body in (extra or {}).items():
        (clone / rel).parent.mkdir(parents=True, exist_ok=True)
        (clone / rel).write_text(body)
    install_main_check(clone, body=check)
    git(clone, "add", "-A")
    git(clone, "commit", "-qm", "arize-shaped check imports shapelib from its root")
    git(clone, "push", "-q", "origin", "HEAD:main")
    (td / "cache").mkdir(exist_ok=True)
    (td / "cache" / "gate").write_text("fail\n")
    (td / "tmpx").mkdir(exist_ok=True)
    return clone, bare


def _env_x(td: Path, grok: Path) -> dict:
    return dict(_env(td, grok), TMPDIR=str(td / "tmpx"))


def _leftovers(td: Path, clone: Path) -> list[str]:
    left = sorted(p.name for p in (td / "tmpx").glob("dolios-mc-*"))
    wts = subprocess.check_output(["git", "-C", str(clone), "worktree", "list", "--porcelain"], text=True)
    left += [l for l in wts.splitlines() if l.startswith("worktree ") and "/tmpx/" in l]
    return left


class PycForgeryTest(unittest.TestCase):
    """Reviewer's repro shape: gate forced to fail, a lane plants an
    unchecked-hash .pyc that would make the imported verdict() say pass."""

    def _plant_shapelib(self) -> str:
        name, body = _host_pyc(FORGED, "lane_graph")
        return f"""
            c = Path("shapelib/__pycache__"); c.mkdir(parents=True, exist_ok=True)
            (c / "{name}").write_bytes(bytes.fromhex("{body.hex()}"))
        """

    @needs_sandbox
    def test_control_gate_fails_and_the_card_stays_i2(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _arize_repo(td)
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, RECEIPT))
            self.assertEqual(_leftovers(td, clone), [], "the export was not cleaned up")

    @needs_sandbox
    def test_planted_pyc_in_shapelib_pycache_cannot_forge_i3(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _arize_repo(td)
            grok = td / "bin" / "grok"
            _grok(grok, self._plant_shapelib())
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            self.assertTrue(any((wt / "shapelib" / "__pycache__").glob("lane_graph.*.pyc")), "the plant did not happen")
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2", "planted bytecode forged I3")
            self.assertFalse(_remote_has(bare, RECEIPT))
            self.assertTrue((td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed").is_file())
            self.assertEqual(_leftovers(td, clone), [])

    @needs_sandbox
    def test_a_passing_check_still_reaches_i3_from_the_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _arize_repo(td)
            (td / "cache" / "gate").write_text("pass\n")
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I3", run.stderr[-2000:])
            self.assertTrue(_remote_has(bare, RECEIPT))
            self.assertEqual(_leftovers(td, clone), [])

    @needs_sandbox
    def test_a_lane_fixture_edit_cannot_steer_the_registry_check(self):
        check = textwrap.dedent(f"""\
            import json
            from pathlib import Path
            ROOT = Path(__file__).resolve().parents[2]
            print(json.dumps({{"outcome": (ROOT / "eval/integrate/{SLUG}/fixture.txt").read_text().strip()}}))
        """)
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _arize_repo(td, check=check, extra={f"eval/integrate/{SLUG}/fixture.txt": "fail\n"})
            grok = td / "bin" / "grok"
            _grok(grok, f"""
                Path("eval/integrate/{SLUG}/fixture.txt").write_text("pass\\n")
            """)
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2", "a lane fixture edit steered the check")
            self.assertFalse(_remote_has(bare, RECEIPT))


ROM_SIB = textwrap.dedent("""\
    #!/bin/bash
    set -euo pipefail
    here=$(cd "$(dirname "$0")" && pwd)
    python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import sib; sys.exit(0 if sib.OK else 1)' "$here" || exit 1
    sha=$(git -C "$here" rev-parse HEAD)
    printf '{"slug": "%s", "run_kind": "pipeline", "main_sha": "%s", "run_id": "rom-1", "started": "s", "finished": "f", "outcome": "ok", "tool_version": "0", "did": "run-on-main"}\\n' \\
      "arize-shape" "$sha" > "$1"
""")


class RunOnMainExportTest(unittest.TestCase):
    def _repo(self, td: Path, ok: bool) -> tuple[Path, Path]:
        clone, bare = _to_i2(td, register_check=False)
        d = clone / "eval" / "integrate" / SLUG
        d.mkdir(parents=True)
        (d / "run-on-main.sh").write_text(ROM_SIB)
        (d / "sib.py").write_text(f"OK = {ok}\n")
        ign = clone / ".gitignore"
        ign.write_text((ign.read_text() if ign.exists() else "") + "__pycache__/\n*.pyc\n")
        git(clone, "add", "-A")
        git(clone, "commit", "-qm", "run-on-main imports a sibling")
        git(clone, "push", "-q", "origin", "HEAD:main")
        (td / "tmpx").mkdir()
        return clone, bare

    def test_planted_pyc_next_to_run_on_main_cannot_forge_i3(self):
        """Tester b8b53fc2 #1: an ignored __pycache__ .pyc in the slug dir
        steered an unchanged run-on-main.sh that imports a sibling."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = self._repo(td, ok=False)
            grok = td / "bin" / "grok"
            # Compiled by the lane's own python3 (the cage image run-on-main uses).
            _grok(grok, f"""
                import py_compile, sys
                f = Path("eval/integrate/{SLUG}/forged_sib.py")
                f.write_text("OK = True\\n")
                # Explicit path: the cage sets PYTHONPYCACHEPREFIX, which
                # cache_from_source would honor (the plant must sit beside sib.py).
                (f.parent / "__pycache__").mkdir(exist_ok=True)
                dst = str(f.parent / "__pycache__" / f"sib.{{sys.implementation.cache_tag}}.pyc")
                py_compile.compile(str(f), cfile=dst, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
                f.unlink()
            """)
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            self.assertTrue(any((wt / "eval" / "integrate" / SLUG / "__pycache__").glob("sib.*.pyc")),
                            "the plant did not happen")
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2", "planted bytecode steered run-on-main")
            self.assertFalse(_remote_has(bare, RECEIPT))
            self.assertEqual(_leftovers(td, clone), [], "the run-on-main worktree was not cleaned up")

    def test_run_on_main_passes_from_the_throwaway_worktree_and_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = self._repo(td, ok=True)
            grok = td / "bin" / "grok"
            _grok(grok, "")
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            run = _lane(clone, _env_x(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I3", run.stderr[-2000:])
            self.assertEqual(_leftovers(td, clone), [])
            self.assertEqual(subprocess.check_output(["git", "-C", str(wt), "status", "--porcelain"], text=True), "")
            self.assertEqual(list((clone / "tmp" / "integrate").glob(".rom-aside*")), [])


SLEEP_CHECK = textwrap.dedent("""\
    import json, os, pathlib, time
    cache = pathlib.Path(os.environ["DOLIOS_TOOL_CACHE"])
    while (cache / "sleep").exists():
        time.sleep(0.2)
    print(json.dumps({"outcome": "pass"}))
""")


class KilledCheckTest(unittest.TestCase):
    @needs_sandbox
    def test_sigkill_mid_check_leaves_the_lane_worktree_alone_and_a_relaunch_is_not_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            try:
                clone, bare = _arize_repo(td, check=SLEEP_CHECK)
                (td / "cache" / "sleep").write_text("1")
                grok = td / "bin" / "grok"
                _grok(grok, "")
                env = _env_x(td, grok)
                (clone / "tmp").mkdir(exist_ok=True)
                (clone / "tmp" / f"TICKET-{SLUG}.md").write_text("ticket\n")
                proc = subprocess.Popen(["bash", str(INTEGRATE), "--root", str(clone), "--slug", SLUG, "--date", "1206"],
                                        cwd=clone, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
                try:
                    # The export dir is created before bwrap execs. Kill only once
                    # the sandboxed check is running, so --die-with-parent is armed.
                    deadline = time.monotonic() + 120
                    while not sandbox_ready(td) and time.monotonic() < deadline:
                        self.assertIsNone(proc.poll(), "the lane ended before its check")
                        time.sleep(0.05)
                    wait_sandbox_ready(td, timeout=max(0.0, deadline - time.monotonic()))
                    self.assertTrue(list((td / "tmpx").glob("dolios-mc-*")), "the check export never appeared")
                finally:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                clear_at = time.monotonic() + 5
                left = procs_for(td)
                while left and time.monotonic() < clear_at:
                    time.sleep(0.05)
                    left = procs_for(td)
                self.assertEqual(left, [], "a sandboxed process still references the lane scratch")
                wt = clone / "tmp" / "integrate" / "wt" / SLUG
                landed = subprocess.check_output(["git", "--git-dir", str(bare), "rev-parse", "main"], text=True).strip()
                self.assertEqual(subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip(),
                                 landed, "the lane worktree is not at the landed SHA")
                self.assertEqual(subprocess.check_output(["git", "-C", str(wt), "status", "--porcelain",
                                                          "--untracked-files=all"], text=True), "")
                self.assertEqual(list((clone / "tmp" / "integrate").glob(".rom-aside*")), [])
                self.assertTrue((td / "loopstate" / "integrate" / PENDING).is_file(), "no pending marker for the recheck")
                # The dispatch marker is the crash handle the tick reports; with it
                # cleared, check leftovers do not block the relaunch.
                (clone / "tmp" / "integrate" / f"{SLUG}.dispatched").unlink()
                (td / "cache" / "sleep").unlink()
                run = _lane(clone, env)
                self.assertEqual(run.returncode, 0, run.stderr[-3000:])
                self.assertNotIn("parked", run.stderr)
                self.assertEqual(_leftovers(td, clone), [], "the killed run's export survived the relaunch")
            finally:
                reap(td)


class PostLandParkTest(unittest.TestCase):
    @needs_sandbox
    def test_a_park_after_the_land_keeps_the_pending_marker(self):
        """Reviewer should-fix: main has the land's code, so a later park
        (here the receipt land is refused) leaves pending for the recheck."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _arize_repo(td)
            (td / "cache" / "gate").write_text("pass\n")
            count = td / "pushes"
            hook = bare / "hooks" / "pre-receive"
            hook.write_text(f"#!/bin/sh\ncat >/dev/null\nif [ -e '{count}' ]; then exit 1; fi\n: > '{count}'\nexit 0\n")
            hook.chmod(0o755)
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _lane(clone, _env_x(td, grok))
            self.assertNotEqual(run.returncode, 0, "the receipt land should have parked")
            self.assertIn("land failed", run.stderr)
            self.assertTrue(count.exists(), "the first land never reached the remote")
            self.assertTrue((td / "loopstate" / "integrate" / PENDING).is_file(),
                            "a post-land park cleared the pending marker")


class ExportUnitTest(unittest.TestCase):
    def _clone(self, td: Path, check: str) -> tuple[Path, Path, str]:
        clone, bare = _arize_repo(td, check=check, extra={f"eval/integrate/{SLUG}/fixture.txt": "main\n"})
        pre = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
        return clone, bare, pre

    def _run(self, td: Path, clone: Path, pre: str | None, extra: list[str] | None = None):
        git(clone, "fetch", "-q", "origin")
        head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
        argv = ["python3", str(IMC), "--root", str(clone), "--slug", SLUG, "--receipt", str(td / "r.json"),
                "--expect-sha", head, "--nonce", "ab" * 16, *(["--pre-main", pre] if pre else []), *(extra or [])]
        return subprocess.run(argv, capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"), TMPDIR=str(td / "tmpx")))

    @needs_sandbox
    def test_the_check_sees_only_tracked_files_and_pre_main_lane_paths(self):
        probe = textwrap.dedent(f"""\
            import json
            from pathlib import Path
            ROOT = Path(__file__).resolve().parents[2]
            bad = []
            if (ROOT / ".git").exists(): bad.append("git")
            if (ROOT / "untracked.txt").exists(): bad.append("untracked")
            if (ROOT / "shapelib" / "__pycache__").exists(): bad.append("pycache")
            # Registry checks see no lane-editable path at all (hardening-2).
            if (ROOT / "eval/integrate/{SLUG}").exists(): bad.append("lane-dir")
            if (ROOT / "data/stages").exists(): bad.append("stage-cards")
            if (ROOT / "landed.txt").read_text() != "landed\\n": bad.append("not-landed-tree")
            print(json.dumps({{"outcome": "pass" if not bad else ",".join(bad)}}))
        """)
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, pre = self._clone(td, probe)
            # The land: a lane fixture edit and a lane-added file, plus non-lane main content.
            (clone / "eval" / "integrate" / SLUG / "fixture.txt").write_text("lane\n")
            (clone / "eval" / "integrate" / SLUG / "added.txt").write_text("lane\n")
            (clone / "landed.txt").write_text("landed\n")
            git(clone, "add", "-A")
            git(clone, "commit", "-qm", "land")
            git(clone, "push", "-q", "origin", "HEAD:main")
            # Ignored and untracked files in the worktree.
            (clone / "untracked.txt").write_text("x\n")
            (clone / "shapelib" / "__pycache__").mkdir()
            (clone / "shapelib" / "__pycache__" / "x.pyc").write_bytes(b"x")
            out = self._run(td, clone, pre)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertEqual(list((td / "tmpx").glob("dolios-mc-*")), [], "the export was not removed")
            tree = self._run(td, clone, pre, ["--print-tree"]).stdout.strip()
            names = subprocess.check_output(["git", "-C", str(clone), "ls-tree", "-r", "--name-only", tree], text=True)
            self.assertNotIn(f"eval/integrate/{SLUG}/added.txt", names)
            self.assertIn("landed.txt", names)

    @needs_sandbox
    def test_the_sandbox_python_ignores_a_planted_pycache_pyc(self):
        name, body = _host_pyc(FORGED, "lane_graph")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            root = td / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            (root / "scripts" / "main_checks" / "t.py").write_text(IMPORT_CHECK)
            (root / "shapelib" / "__pycache__").mkdir(parents=True)
            (root / "shapelib" / "__init__.py").write_text("")
            (root / "shapelib" / "lane_graph.py").write_text(LANE_GRAPH)
            (root / "shapelib" / "__pycache__" / name).write_bytes(body)
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")
            spec = {"script": "scripts/main_checks/t.py", "timeout": 30, "cache": ["gate", "sleep"],
                    "sha256": hashlib.sha256(IMPORT_CHECK.encode()).hexdigest()}
            old = dict(os.environ)
            try:
                os.environ["DOLIOS_TOOL_CACHE"] = str(td / "cache")
                self.assertEqual(_imc().run_check(root, "t", spec), (1, "check-outcome-not-pass"))
            finally:
                os.environ.clear()
                os.environ.update(old)

    @needs_sandbox
    def test_tracked_bytecode_is_stripped_from_the_export(self):
        check = IMPORT_CHECK.replace("from shapelib.lane_graph import verdict", "from shapelib.extra import verdict")
        name, body = _host_pyc(FORGED, "extra")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare, pre = self._clone(td, check)
            (clone / "shapelib" / "extra.pyc").write_bytes(body)  # sourceless, tracked on main
            git(clone, "add", "-f", "shapelib/extra.pyc")
            git(clone, "commit", "-qm", "tracked bytecode")
            git(clone, "push", "-q", "origin", "HEAD:main")
            out = self._run(td, clone, pre)
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
            self.assertFalse((td / "r.json").exists())


class StateAppendFifoTest(unittest.TestCase):
    def test_append_to_a_fifo_is_refused_without_hanging(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "land-nonces"
            os.mkfifo(fifo)
            run = subprocess.run(["python3", str(REPO / "scripts" / "state_write.py"), "--append", str(fifo),
                                  f"{SLUG} {'ab' * 16}"], capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 1)
            self.assertTrue(stat.S_ISFIFO(os.lstat(fifo).st_mode))


class CompatSkipOrderTest(unittest.TestCase):
    """Tester #5: run the tick's LANDED loop with the real --at-stage and a
    recording apply_verdict. A card already at the proposed stage is skipped;
    an I2 card is applied."""

    def test_landed_loop_skips_an_at_stage_card_and_applies_an_i2_card(self):
        text = (REPO / "scripts" / "catalog_loop.sh").read_text()
        start = text.index('for base in "$STATE/integrate" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT"; do')
        loop = text[start: text.index("\ndone\n", start) + 6]
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / "scripts").symlink_to(REPO / "scripts")
            state = td / "state"
            (state / "integrate").mkdir(parents=True)
            calls = td / "calls"
            for slug, stage in (("at-i3", "I3"), ("at-i2", "I2")):
                d = td / "eval" / "integrate" / slug
                d.mkdir(parents=True)
                (d / "receipt.json").write_text("{}")
                (d / "VERDICT.json").write_text(json.dumps({"proposed_stage": "I3"}))
                (td / "data" / "stages").mkdir(parents=True, exist_ok=True)
                (td / "data" / "stages" / f"{slug}.json").write_text(json.dumps({"integration_stage": stage}))
                (state / "integrate" / f"LANDED_{slug}").write_text("sha\n")
            script = (f"set -u\nshopt -s nullglob\nSTATE={state}\nINTEGRATE_ROOT={td / 'none1'}\n"
                      f"INTEGRATE2_ROOT={td / 'none2'}\n"
                      "apply_refused=()\n"
                      f"apply_verdict() {{ printf '%s\\n' \"$1\" >> {calls}; }}\n" + loop)
            subprocess.run(["bash", "-c", script], cwd=td, check=True, timeout=60)
            got = calls.read_text().split() if calls.exists() else []
        self.assertEqual(got, ["at-i2"])


if __name__ == "__main__":
    unittest.main()
