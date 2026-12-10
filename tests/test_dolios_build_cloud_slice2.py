"""Exit tests for the short build worktree and the tests/ write default.

Slice 2. Ordinary files under tests/ may change without --writable-test.
Protected gate and eval files still fail tests-tampered unless the flag
names them. A deep repo still gets a harness2 socket under 107 bytes.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = ROOT / "tmp" / "cloud-build-tests"
CLOUD = ROOT / "scripts" / "dolios_build_cloud.py"
# Box in tests/test_harness2_local_sandbox.py puts the relay socket at
# <repo>/tmp/s/<12-char name>/h/wt/tmp/state/r/s. sun_path holds 107 bytes.
SOCKET_TAIL = Path("tmp") / "s" / ("n" * 12) / "h" / "wt" / "tmp" / "state" / "r" / "s"
SUN_PATH_MAX = 107


def _run(
    argv: list[str],
    cwd: Path,
    env: dict | None = None,
    timeout: float = 60,
) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    merged["TMPDIR"] = str(SCRATCH)
    merged["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        merged.update(env)
    if env is None or "DOLIOS_BUILD_YES" not in env:
        merged["DOLIOS_BUILD_YES"] = "1"
    return subprocess.run(
        argv,
        cwd=cwd,
        env=merged,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return _run(["git", *args], repo)


def _write_exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _init_repo(path: Path) -> Path:
    # An interrupted run leaves this path with an init commit already in it.
    # git commit -m init then exits 1 with an empty stderr. Start clean.
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)
    init = _git(path, "init", "-b", "main")
    if init.returncode != 0:
        raise RuntimeError(init.stderr)
    _git(path, "config", "user.email", "cloud-test@example.com")
    _git(path, "config", "user.name", "cloud-test")
    (path / "README.md").write_text("fixture\n", encoding="utf-8")
    (path / ".gitignore").write_text(
        "tmp/\npipelines/dogfood/build-cloud/\n",
        encoding="utf-8",
    )
    _git(path, "add", "README.md", ".gitignore")
    committed = _git(path, "commit", "-m", "init")
    if committed.returncode != 0:
        raise RuntimeError(committed.stderr)
    return path


def _commit(repo: Path, *paths: str) -> None:
    added = _git(repo, "add", "--", *paths)
    if added.returncode != 0:
        raise RuntimeError(added.stderr)
    committed = _git(repo, "commit", "-m", "seed")
    if committed.returncode != 0:
        raise RuntimeError(committed.stderr)


def _hidden(path: Path) -> bool:
    try:
        text = os.path.realpath(path)
    except OSError:
        text = str(path)
    for root in ("/tmp", "/run"):
        if text == root or text.startswith(root + os.sep):
            return True
    return False


def _worktrees(repo: Path) -> list[Path]:
    proc = _git(repo, "worktree", "list", "--porcelain")
    found = []
    for line in (proc.stdout or "").splitlines():
        if line.startswith("worktree "):
            found.append(Path(line.split(" ", 1)[1]))
    return found


def _main_checkout_tmp() -> Path | None:
    """Parent of the git common dir, plus tmp/. Matches the runner's scratch."""
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    common = (proc.stdout or "").strip()
    if proc.returncode != 0 or not common:
        return None
    return Path(common).parent / "tmp"


def _doliosb_dirs() -> set[Path]:
    """Short-root directories this user may have just created.

    Includes /var/tmp so a regression back to that parent is visible, plus
    the repo tmp/, the main checkout tmp/, and $TMPDIR.
    """
    roots = [Path("/var/tmp"), Path.home() / ".cache", ROOT / "tmp", SCRATCH]
    tmpdir = (os.environ.get("TMPDIR") or "").strip()
    if tmpdir:
        roots.append(Path(tmpdir).expanduser())
    main_tmp = _main_checkout_tmp()
    if main_tmp is not None:
        roots.append(main_tmp)
    xdg = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg:
        roots.append(Path(xdg).expanduser())
    override = (os.environ.get("DOLIOS_BUILD_WORKTREE_ROOT") or "").strip()
    if override:
        roots.append(Path(override).expanduser())
    found: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.glob("doliosb-*"):
            if path.is_dir():
                found.add(path.resolve())
    return found


def _under_var(path: Path) -> bool:
    try:
        text = os.path.realpath(path)
    except OSError:
        text = str(path)
    return text == "/var" or text.startswith("/var" + os.sep)


def _load_cloud():
    spec = importlib.util.spec_from_file_location("dolios_build_cloud_slice2_under_test", CLOUD)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load the cloud runner")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _BuildCase(unittest.TestCase):
    def setUp(self) -> None:
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.repo = _init_repo(SCRATCH / self.id().replace(".", "_"))
        self.side = SCRATCH / (self.id().replace(".", "_") + "-side")
        self.side.mkdir(parents=True, exist_ok=True)
        self.kept: list[Path] = []
        self._repos = [self.repo]

    def tearDown(self) -> None:
        seen: set[str] = set()
        for repo in list(self._repos):
            if not repo.exists():
                continue
            for path in _worktrees(repo):
                try:
                    same = path.resolve() == repo.resolve()
                except OSError:
                    same = False
                if same:
                    continue
                key = str(path)
                if key in seen:
                    continue
                seen.add(key)
                _git(repo, "worktree", "remove", "--force", str(path))
                shutil.rmtree(path, ignore_errors=True)
        for path in self.kept:
            shutil.rmtree(path, ignore_errors=True)
        for repo in self._repos:
            shutil.rmtree(repo, ignore_errors=True)
        shutil.rmtree(self.side, ignore_errors=True)

    def _receipt(self) -> dict:
        path = list((self.repo / "pipelines" / "dogfood" / "build-cloud").glob("*/receipt.json"))[0]
        return json.loads(path.read_text(encoding="utf-8"))

    def _grok(self, body: str) -> Path:
        return _write_exe(self.side / "grok.py", body)

    def _gate(self, body: str) -> Path:
        return _write_exe(self.side / "gate.py", body)

    def _build(self, task: str, grok: Path, gate: Path, extra: list[str] | None = None) -> subprocess.CompletedProcess:
        argv = [
            sys.executable,
            str(CLOUD),
            task,
            "--repo",
            str(self.repo),
            "--retries",
            "0",
            "--no-review",
            "--timeout",
            "30",
            "--test-cmd",
            "%s %s" % (sys.executable, gate),
            "--grok-cmd",
            str(grok),
        ]
        argv.extend(extra or [])
        return _run(argv, self.repo, timeout=60)


class OrdinaryTestWriteTests(_BuildCase):
    def test_ordinary_test_edit_lands_without_writable_test(self) -> None:
        # Fail: an edit of tests/test_keep.py is tests-tampered unless the
        # flag names it, so the task cannot update an ordinary test.
        # Recover: files under tests/ that are not gate files may change.
        # The gate sees the new assertion and the commit keeps it.
        tests = self.repo / "tests"
        tests.mkdir()
        (tests / "test_keep.py").write_text(
            "def test_keep():\n    assert True\n",
            encoding="utf-8",
        )
        _commit(self.repo, "tests/test_keep.py")
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path('tests/test_keep.py').write_text("
            "'def test_keep():\\n    assert 1 == 1\\n', encoding='utf-8')\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "text = Path('tests/test_keep.py').read_text(encoding='utf-8')\n"
            "if 'assert 1 == 1' not in text:\n"
            "    print('GATE-NEED-EDIT')\n"
            "    raise SystemExit(1)\n"
            "print('GATE-OK')\n"
            "raise SystemExit(0)\n"
        )
        proc = self._build("update the ordinary test", grok, gate)
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        payload = self._receipt()
        self.assertEqual(payload["reason"], "ok", payload)
        shown = _git(self.repo, "show", payload["commit"] + ":tests/test_keep.py")
        self.assertIn("assert 1 == 1", shown.stdout)

    def test_new_test_file_lands_without_writable_test(self) -> None:
        # Fail: a new tests/test_added.py is tests-tampered and never committed.
        # Recover: a new file under tests/ is allowed. The gate requires it.
        tests = self.repo / "tests"
        tests.mkdir()
        (tests / "test_keep.py").write_text(
            "def test_keep():\n    assert True\n",
            encoding="utf-8",
        )
        _commit(self.repo, "tests/test_keep.py")
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path('tests').mkdir(exist_ok=True)\n"
            "Path('tests/test_added.py').write_text("
            "'def test_added():\\n    assert True\\n', encoding='utf-8')\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "if not Path('tests/test_added.py').is_file():\n"
            "    print('GATE-NEED-NEW-TEST')\n"
            "    raise SystemExit(1)\n"
            "print('GATE-OK')\n"
            "raise SystemExit(0)\n"
        )
        proc = self._build("add a test", grok, gate)
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        payload = self._receipt()
        self.assertEqual(payload["reason"], "ok", payload)
        names = _git(self.repo, "ls-tree", "-r", "--name-only", payload["commit"]).stdout.splitlines()
        self.assertIn("tests/test_added.py", names)
        kept = _git(self.repo, "show", payload["commit"] + ":tests/test_keep.py")
        self.assertEqual(kept.stdout, "def test_keep():\n    assert True\n")


class ProtectedGateWriteTests(_BuildCase):
    def _expect_tamper(self, rel: str, body: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        _commit(self.repo, rel)
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path(%r).write_text('changed = True\\n', encoding='utf-8')\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n" % rel
        )
        gate = self._gate(
            "#!/usr/bin/env python3\n"
            "print('GATE-SHOULD-NOT-RERUN')\n"
            "raise SystemExit(0)\n"
        )
        proc = self._build("do not edit the protected file", grok, gate)
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 1, text)
        payload = self._receipt()
        self.assertEqual(payload["reason"], "tests-tampered", payload)
        self.assertIsNone(payload["commit"])
        self.assertIsNone(payload["gate"]["after"])
        self.assertNotIn("\ncloud/", "\n" + _git(self.repo, "branch", "--list").stdout)

    def test_eval_harness_edit_is_tests_tampered(self) -> None:
        # Fail: examples/eval-harness/marker.py is not a base test, so the
        # edit is committed and the eval gate can be rewritten.
        # Recover: that tree stays hashed. Restore the file or pass
        # --writable-test for it. No branch is published.
        self._expect_tamper("examples/eval-harness/marker.py", "marker = 1\n")

    def test_pregate_edit_is_tests_tampered(self) -> None:
        # Fail: scripts/pregate.sh is outside the test snapshot, so a build
        # can rewrite the gate hash check and land it.
        # Recover: pregate stays hashed unless --writable-test names it.
        self._expect_tamper("scripts/pregate.sh", "#!/bin/sh\necho ok\n")

    def test_workflow_edit_is_tests_tampered(self) -> None:
        # Fail: a workflow file is not hashed, so the build can change CI.
        # Recover: .github/workflows stays tests-tampered without the flag.
        self._expect_tamper(".github/workflows/ci.yml", "name: ci\n")

    def test_gate_basename_under_tests_is_tests_tampered(self) -> None:
        # Fail: tests/conftest.py is treated as an ordinary test and the
        # build commits a conftest that exits 0.
        # Recover: gate basenames stay hashed even under tests/.
        self._expect_tamper("tests/conftest.py", "def pytest_configure(config):\n    return None\n")

    def test_writable_test_unlocks_the_named_protected_file(self) -> None:
        # Fail: --writable-test is ignored for a protected file, so the
        # named eval file stays tests-tampered and nothing lands.
        # Recover: the flag unlocks that one file. A second protected file
        # that was not named stays as it was.
        harness = self.repo / "examples" / "eval-harness"
        harness.mkdir(parents=True)
        (harness / "marker.py").write_text("marker = 1\n", encoding="utf-8")
        (harness / "other.py").write_text("other = 1\n", encoding="utf-8")
        _commit(self.repo, "examples/eval-harness/marker.py", "examples/eval-harness/other.py")
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path('examples/eval-harness/marker.py').write_text("
            "'marker = 2\\n', encoding='utf-8')\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "text = Path('examples/eval-harness/marker.py').read_text(encoding='utf-8')\n"
            "other = Path('examples/eval-harness/other.py').read_text(encoding='utf-8')\n"
            "if text != 'marker = 2\\n' or other != 'other = 1\\n':\n"
            "    print('GATE-NEED-UNLOCK')\n"
            "    raise SystemExit(1)\n"
            "print('GATE-OK')\n"
            "raise SystemExit(0)\n"
        )
        proc = self._build(
            "update the named eval file",
            grok,
            gate,
            extra=["--writable-test", "examples/eval-harness/marker.py"],
        )
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        payload = self._receipt()
        self.assertEqual(payload["reason"], "ok", payload)
        shown = _git(self.repo, "show", payload["commit"] + ":examples/eval-harness/marker.py")
        self.assertEqual(shown.stdout, "marker = 2\n")
        other = _git(self.repo, "show", payload["commit"] + ":examples/eval-harness/other.py")
        self.assertEqual(other.stdout, "other = 1\n")

    def test_new_eval_file_is_tests_tampered(self) -> None:
        # Fail: a new file under examples/eval-harness is not in the base
        # snapshot, so it is committed and the eval set grows.
        # Recover: a new protected path is tests-tampered. Nothing lands.
        harness = self.repo / "examples" / "eval-harness"
        harness.mkdir(parents=True)
        (harness / "marker.py").write_text("marker = 1\n", encoding="utf-8")
        _commit(self.repo, "examples/eval-harness/marker.py")
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path('examples/eval-harness/cheat.py').write_text("
            "'cheat = True\\n', encoding='utf-8')\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate(
            "#!/usr/bin/env python3\n"
            "print('GATE-SHOULD-NOT-RERUN')\n"
            "raise SystemExit(0)\n"
        )
        proc = self._build("do not add an eval file", grok, gate)
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 1, text)
        payload = self._receipt()
        self.assertEqual(payload["reason"], "tests-tampered", payload)
        self.assertIsNone(payload["commit"])
        self.assertIsNone(payload["gate"]["after"])


class ShortWorktreeTests(_BuildCase):
    def test_deep_repo_keeps_a_short_socket_and_sandbox_tests_pass(self) -> None:
        # Fail: the worktree is <deep-repo>/tmp/cloud-build/<stamp>, so
        # state/r/s is longer than 107 bytes and the harness2 suite cannot
        # bind its socket. A /var/tmp worktree also makes Apport pop a dialog
        # for every failing test.
        # Recover: the worktree is a 0700 directory outside /tmp, /run, and
        # /var, removed unless --keep-worktree. The sandbox suite passes there.
        deep = self.side / ("d" * 90) / "repo"
        self.repo = _init_repo(deep)
        self._repos.append(self.repo)
        self.assertGreater(len(str(self.repo)), SUN_PATH_MAX)
        # The sandbox imports examples/x-intake-local/smoke.py. A checkout
        # that only has harness2-local fails that import before it binds.
        for name in ("harness2-local", "x-intake-local"):
            shutil.copytree(
                ROOT / "examples" / name,
                self.repo / "examples" / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        tests = self.repo / "tests"
        tests.mkdir()
        shutil.copy(
            ROOT / "tests" / "test_harness2_local_sandbox.py",
            tests / "test_harness2_local_sandbox.py",
        )
        _commit(self.repo, "examples", "tests")
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate("#!/usr/bin/env python3\nprint('GATE-OK')\nraise SystemExit(0)\n")
        proc = self._build(
            "add kept",
            grok,
            gate,
            extra=["--keep-worktree"],
        )
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        payload = self._receipt()
        self.assertEqual(payload["reason"], "ok", payload)
        self.assertFalse(payload["worktree_removed"])
        extras = [path for path in _worktrees(self.repo) if path.resolve() != self.repo.resolve()]
        self.kept.extend(extras)
        self.assertEqual(len(extras), 1, _git(self.repo, "worktree", "list").stdout)
        worktree = extras[0]
        sock = worktree / SOCKET_TAIL
        self.assertLessEqual(len(str(sock)), SUN_PATH_MAX, str(sock))
        self.assertLessEqual(len(os.fsencode(str(sock))), SUN_PATH_MAX, str(sock))
        self.assertFalse(_hidden(worktree), str(worktree))
        self.assertFalse(_under_var(worktree), str(worktree))
        self.assertTrue(worktree.name.startswith("doliosb-"), worktree.name)
        self.assertEqual(stat.S_IMODE(worktree.stat().st_mode), 0o700)
        self.assertEqual(worktree.stat().st_uid, os.getuid())
        self.assertFalse(str(worktree.resolve()).startswith(str(self.repo.resolve())))
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["TMPDIR"] = str(worktree / "tmp")
        suite = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_harness2_local_sandbox"],
            cwd=worktree,
            env=env,
            text=True,
            capture_output=True,
            timeout=900,
            check=False,
        )
        tail = ((suite.stdout or "") + (suite.stderr or ""))[-4000:]
        self.assertEqual(suite.returncode, 0, tail)

    def test_short_worktree_is_removed_when_keep_is_off(self) -> None:
        # Fail: the short directory is left behind after a PASS, so later
        # runs share a tree or fill the short root.
        # Recover: without --keep-worktree the directory is gone and git
        # lists only the caller repo.
        before = _doliosb_dirs()
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate("#!/usr/bin/env python3\nprint('GATE-OK')\nraise SystemExit(0)\n")
        proc = self._build("add kept", grok, gate)
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        payload = self._receipt()
        self.assertTrue(payload["worktree_removed"], payload)
        listed = _worktrees(self.repo)
        self.assertEqual(len(listed), 1, listed)
        self.assertFalse((self.repo / "tmp" / "cloud-build").exists())
        after = _doliosb_dirs()
        self.assertEqual(after - before, set())


class ShortRootSelectionTests(unittest.TestCase):
    def test_short_worktree_path_never_uses_var_and_honors_a_good_tmpdir(self) -> None:
        # Fail: TMPDIR=/var/tmp/x or an unset TMPDIR still returns
        # /var/tmp/doliosb-*, and a short TMPDIR outside /var is ignored.
        # Recover: skip TMPDIR when it is under /var, /tmp, or /run; use a
        # TMPDIR that is outside those roots. The returned path is never
        # under /var, so Apport does not own the script path.
        mod = _load_cloud()
        keys = ("TMPDIR", "XDG_RUNTIME_DIR", "DOLIOS_BUILD_WORKTREE_ROOT")
        saved = {key: os.environ.get(key) for key in keys}
        base = _main_checkout_tmp() or (ROOT / "tmp")
        base.mkdir(parents=True, exist_ok=True)
        good = Path(tempfile.mkdtemp(prefix="da", dir=str(base)))
        self.addCleanup(shutil.rmtree, good, True)
        try:
            os.environ.pop("DOLIOS_BUILD_WORKTREE_ROOT", None)
            os.environ["TMPDIR"] = "/var/tmp/x"
            blocked = Path(mod.short_worktree_path("blocked"))
            self.assertFalse(_under_var(blocked), str(blocked))
            self.assertFalse(str(blocked).startswith("/var/tmp"), str(blocked))

            os.environ.pop("TMPDIR", None)
            unset = Path(mod.short_worktree_path("unset"))
            self.assertFalse(_under_var(unset), str(unset))
            self.assertFalse(str(unset).startswith("/var/tmp"), str(unset))

            os.environ["TMPDIR"] = str(good)
            chosen = Path(mod.short_worktree_path("good"))
            self.assertFalse(_under_var(chosen), str(chosen))
            self.assertEqual(chosen.parent.resolve(), good.resolve(), str(chosen))
            self.assertTrue(chosen.name.startswith("doliosb-"), chosen.name)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class LongEnvStillFindsShortRootTests(unittest.TestCase):
    def test_long_checkout_tmpdir_and_home_still_get_a_sandbox_visible_socket_root(self) -> None:
        # Fail: on a long checkout (GHA: a ~/work/dolios/dolios style path) with a
        # test-set TMPDIR and HOME under that checkout, every env-derived parent is
        # too long for the harness2 socket and the build ends in worktree-failed.
        # Recover: the account's real ~/.cache is a candidate too, so a short
        # parent outside /var, /tmp and /run is still found.
        mod = _load_cloud()
        keys = ("TMPDIR", "HOME", "XDG_RUNTIME_DIR", "DOLIOS_BUILD_WORKTREE_ROOT")
        saved = {key: os.environ.get(key) for key in keys}
        long_root = Path("/ci/runner-home/work/dolios/dolios")
        saved_root = mod._dolios_main_root
        try:
            os.environ.pop("DOLIOS_BUILD_WORKTREE_ROOT", None)
            os.environ.pop("XDG_RUNTIME_DIR", None)
            os.environ["TMPDIR"] = str(long_root / "tmp" / "cost-gate-tests")
            os.environ["HOME"] = str(long_root / "tmp" / "cost-gate-tests" / "side" / "home")
            mod._dolios_main_root = lambda: long_root
            got = Path(mod.short_worktree_path(mod._stamp()))
            self.assertTrue(mod._socket_fits(got), str(got))
            self.assertFalse(_under_var(got), str(got))
            self.assertFalse(mod._under_hidden_root(got), str(got))
        finally:
            mod._dolios_main_root = saved_root
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class OverrideUnderVarTests(unittest.TestCase):
    def test_override_under_var_is_ignored(self) -> None:
        # Fail: DOLIOS_BUILD_WORKTREE_ROOT=/var/tmp/<x> is returned as is, so the
        # build worktree is under /var and Apport pops a dialog on failures.
        # Recover: an override under /var is skipped and the normal search runs.
        mod = _load_cloud()
        keys = ("TMPDIR", "XDG_RUNTIME_DIR", "DOLIOS_BUILD_WORKTREE_ROOT")
        saved = {key: os.environ.get(key) for key in keys}
        try:
            os.environ.pop("TMPDIR", None)
            os.environ["DOLIOS_BUILD_WORKTREE_ROOT"] = "/var/tmp/override-x"
            got = Path(mod.short_worktree_path("ovr"))
            self.assertFalse(_under_var(got), str(got))
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class ApportReportDirTests(_BuildCase):
    def test_child_apport_dir_is_private_and_removed_with_the_scratch(self) -> None:
        # Fail: the gate or grok child inherits APPORT_REPORT_DIR=/var/crash
        # (or any directory under /var), or the report dir and doliosb scratch
        # are still on disk after a passing run.
        # Recover: both children get a 0700 directory inside the scratch and
        # outside /var. drop_worktree removes that tree on PASS, and the
        # report dir goes with it.
        grok_sink = self.side / "grok-apport.txt"
        gate_sink = self.side / "gate-apport.txt"
        grok = self._grok(
            "#!/usr/bin/env python3\n"
            "import os\n"
            "from pathlib import Path\n"
            "Path(os.environ['GROK_APPORT_SINK']).write_text("
            "os.environ.get('APPORT_REPORT_DIR', '') + '\\n', encoding='utf-8')\n"
            "Path('kept.py').write_text('value = 1\\n', encoding='utf-8')\n"
            "raise SystemExit(0)\n"
        )
        gate = self._gate(
            "#!/usr/bin/env python3\n"
            "import os\n"
            "import stat\n"
            "from pathlib import Path\n"
            "val = os.environ.get('APPORT_REPORT_DIR', '')\n"
            "mode = ''\n"
            "if val:\n"
            "    mode = oct(stat.S_IMODE(os.stat(val).st_mode))\n"
            "Path(os.environ['GATE_APPORT_SINK']).write_text("
            "val + '\\n' + mode + '\\n', encoding='utf-8')\n"
            "print('GATE-OK')\n"
            "raise SystemExit(0)\n"
        )
        saved = os.environ.get("APPORT_REPORT_DIR")
        os.environ["APPORT_REPORT_DIR"] = "/var/crash"
        os.environ["GROK_APPORT_SINK"] = str(grok_sink)
        os.environ["GATE_APPORT_SINK"] = str(gate_sink)
        before = _doliosb_dirs()
        try:
            proc = self._build("add kept", grok, gate)
        finally:
            if saved is None:
                os.environ.pop("APPORT_REPORT_DIR", None)
            else:
                os.environ["APPORT_REPORT_DIR"] = saved
            os.environ.pop("GROK_APPORT_SINK", None)
            os.environ.pop("GATE_APPORT_SINK", None)
        text = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, text)
        payload = self._receipt()
        self.assertTrue(payload["worktree_removed"], payload)
        self.assertEqual(grok_sink.read_text(encoding="utf-8").splitlines()[0], _seen_report(gate_sink))
        report = Path(_seen_report(gate_sink))
        mode = gate_sink.read_text(encoding="utf-8").splitlines()[1]
        self.assertNotEqual(str(report), "/var/crash")
        self.assertFalse(_under_var(report), str(report))
        self.assertIn("doliosb-", str(report))
        self.assertFalse(str(report.resolve()).startswith(str(self.repo.resolve())))
        self.assertEqual(mode, "0o700", mode)
        self.assertFalse(report.exists(), str(report))
        after = _doliosb_dirs()
        self.assertEqual(after - before, set(), sorted(str(path) for path in after - before))


def _seen_report(sink: Path) -> str:
    lines = sink.read_text(encoding="utf-8").splitlines()
    if not lines or not lines[0].strip():
        raise AssertionError("child did not receive APPORT_REPORT_DIR: %r" % sink.read_text(encoding="utf-8"))
    return lines[0].strip()


if __name__ == "__main__":
    unittest.main()
