"""Offline unit tests for dolioslib (ADR-0017). Run: python3 -m unittest discover -s tests -t ."""

import os as _os

# Tests never export spans to the operator's loopback Phoenix, also when a
# module is run directly with python3 -m unittest (scripts/run_tests.py sets
# the same). tests.test_otel enables tracing per test against its own
# in-process collector. DOLIOS_TEST_OTEL=1 leaves the environment alone.
if _os.environ.get("DOLIOS_TEST_OTEL") != "1":
    _os.environ["DOLIOS_OTEL"] = "0"

# Hosted rows in data/model-prices.json count as stale after 45 days, and a
# clock before the fetch date counts as stale too. Without a pin, fresh-price
# paths (cost gates, lane drivers, compares) would depend on the wall clock and
# stop before the behavior under test once it moves past the 45-day window or
# sits before the fetch date. Pin the price clock to the newest paid fetched
# date in the committed table, read at import, so a catalog-loop refresh of
# those dates cannot leave the pin behind the fetch date (a hardcoded pin did
# exactly that when the loop moved the dates forward one day). The $0 local
# row is never stale and is ignored. Staleness tests pass today= explicitly
# and are unaffected. DOLIOS_TEST_REAL_PRICE_CLOCK=1 leaves the wall clock
# alone.
def _suite_price_today(prices_path: str | None = None) -> str | None:
    """Newest paid ``fetched`` date (YYYY-MM-DD) in data/model-prices.json.

    Returns None when the table cannot be read or has no dated paid row, so
    the caller leaves the clock unpinned rather than pinning a guess.
    """
    import json as _json
    import re as _re

    if prices_path is None:
        prices_path = _os.path.join(
            _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
            "data",
            "model-prices.json",
        )
    try:
        with open(prices_path, encoding="utf-8") as fh:
            data = _json.load(fh)
    except (OSError, ValueError):
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, dict):
        return None
    newest = None
    for row in models.values():
        if not isinstance(row, dict):
            continue
        if str(row.get("provider") or "").strip().lower() == "local":
            continue
        fetched = row.get("fetched")
        if not isinstance(fetched, str) or not _re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fetched):
            continue
        if newest is None or fetched > newest:
            newest = fetched
    return newest


if _os.environ.get("DOLIOS_TEST_REAL_PRICE_CLOCK") != "1":
    _pin = _suite_price_today()
    if _pin is not None:
        _os.environ.setdefault("DOLIOS_PRICE_TODAY", _pin)
    del _pin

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

    from tests._cloud_worktrees import REGISTRY_ENV as _WT_REGISTRY_ENV
    from tests._cloud_worktrees import default_parents as _default_wt_parents
    from tests._cloud_worktrees import new_registry as _new_wt_registry
    from tests._cloud_worktrees import registered_paths as _registered_wt_paths
    from tests._cloud_worktrees import sweep_orphans as _sweep_wt_orphans

    # Per-process registry. Build scripts started by this process append the
    # doliosb-* worktrees they create; the exit sweep removes only those. A
    # child interpreter (a nested test run) inherits the registry of its parent.
    if not (_os.environ.get(_WT_REGISTRY_ENV) or "").strip():
        try:
            _os.environ[_WT_REGISTRY_ENV] = _new_wt_registry()
            _os.environ[_WT_REGISTRY_ENV + "_OWNER"] = str(_os.getpid())
        except OSError:
            pass

    _wt_scratch = _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
        "tmp",
    )

    def _sweep_build_worktrees(scratch=_wt_scratch) -> None:
        try:
            if _os.environ.get("DOLIOS_TEST_KEEP_BUILD_WORKTREES") == "1":
                return
            _sweep_wt_orphans(_default_wt_parents(), scratch, _registered_wt_paths())
        except Exception:
            return

    def _drop_wt_registry(env_name=_WT_REGISTRY_ENV) -> None:
        # Only the process that made the registry removes it (children inherit it).
        try:
            name = (_os.environ.get(env_name) or "").strip()
            folder = _os.path.dirname(name)
            if name and _os.path.basename(folder).startswith("dolios-wt-registry-"):
                # The owner pid travels in the environment, so a child
                # interpreter that inherited the registry does not delete it.
                if _os.stat(folder).st_uid == _os.getuid() and _os.environ.get(env_name + "_OWNER") == str(_os.getpid()):
                    _shutil.rmtree(folder, ignore_errors=True)
        except Exception:
            return

    # Registered first, so it runs last (atexit is last-in first-out): the
    # sweep above still finds the registry.
    _atexit_wt.register(_drop_wt_registry)
    _atexit_wt.register(_sweep_build_worktrees)
