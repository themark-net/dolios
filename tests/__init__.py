"""Offline unit tests for dolioslib (ADR-0017). Run: python3 -m unittest discover -s tests -t ."""

import os as _os

# Tests never export spans to the operator's loopback Phoenix, also when a
# module is run directly with python3 -m unittest (scripts/run_tests.py sets
# the same). tests.test_otel enables tracing per test against its own
# in-process collector. DOLIOS_TEST_OTEL=1 leaves the environment alone.
if _os.environ.get("DOLIOS_TEST_OTEL") != "1":
    _os.environ["DOLIOS_OTEL"] = "0"

# Lane tests drive the real lane scripts, which start agents through
# scripts/lane_cage.py (rootless podman). The container runtime is replaced by
# tests/fixtures/fake_podman.py, which runs the command on the host. Tests of
# the real cage set DOLIOS_PODMAN themselves; DOLIOS_TEST_REAL_PODMAN=1 leaves it alone.
if _os.environ.get("DOLIOS_TEST_REAL_PODMAN") != "1":
    _os.environ.setdefault(
        "DOLIOS_PODMAN",
        _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "fixtures", "fake_podman.py"),
    )

# Lane tests run the real drivers, which prefetch into the quarantine root and
# mount a tree from it into the cage. Keep that root out of the operator's real
# cache: ALWAYS use a fresh private temp dir, even when DOLIOS_QUARANTINE_DIR is
# exported in the shell running the tests. Tests that need a specific root set
# DOLIOS_QUARANTINE_DIR themselves. DOLIOS_TEST_REAL_QUARANTINE=1 opts out.
if _os.environ.get("DOLIOS_TEST_REAL_QUARANTINE") != "1":
    import atexit as _atexit
    import shutil as _shutil
    import tempfile as _tempfile

    # Under /tmp, never TMPDIR: pregate and run_tests.py point TMPDIR inside the
    # checkout, and the quarantine root guard (rightly) refuses any root inside a
    # git worktree. This matches private_tmp in tests/procutil.py.
    _qdir = _tempfile.mkdtemp(prefix="dolios-test-quarantine-", dir="/tmp")
    _os.environ["DOLIOS_QUARANTINE_DIR"] = _qdir

    def _drop_qdir(path=_qdir):
        for _d, _s, _f in _os.walk(path):  # prefetched trees are read-only
            try:
                _os.chmod(_d, 0o700)
            except OSError:
                pass
        _shutil.rmtree(path, ignore_errors=True)

    _atexit.register(_drop_qdir)

# A non-PASS cloud build keeps its doliosb-* worktree outside the fixture.
# tearDown deletes only the fixture, so the gitdir dangles. Sweep those
# orphans when the test process exits. Checked again inside the handler so a
# late DOLIOS_TEST_KEEP_BUILD_WORKTREES=1 still skips. The handler must not
# raise: atexit runs this before the quarantine cleanup (last registered runs
# first) and one handler must not stop the other.
if _os.environ.get("DOLIOS_TEST_KEEP_BUILD_WORKTREES") != "1":
    import atexit as _atexit_wt

    from tests._cloud_worktrees import default_parents as _default_wt_parents
    from tests._cloud_worktrees import sweep_orphans as _sweep_wt_orphans

    _wt_scratch = _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
        "tmp",
    )

    def _sweep_build_worktrees(scratch=_wt_scratch) -> None:
        try:
            if _os.environ.get("DOLIOS_TEST_KEEP_BUILD_WORKTREES") == "1":
                return
            _sweep_wt_orphans(_default_wt_parents(), scratch)
        except Exception:
            return

    _atexit_wt.register(_sweep_build_worktrees)
