"""Behavior tests for lane_cage test-image auto-rebuild fail/recover path.

Risk: if localhost/dolios-test:3.12 is untagged or pruned (e.g. single-arg
podman untag), every eval and integrate lane parks with
'lane cage unavailable' until an operator manually retags or rebuilds.

Fail: preflight sees 'podman image exists' fail and immediately aborts.
Recover: preflight acquires an exclusive lock, re-checks 'image exists',
rebuilds the default image from ci/test-image/Containerfile, and verifies
'image exists' again. If rebuild fails, it still raises CageError with
'lane cage unavailable' (no unconfined fallback).
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import lane_cage  # noqa: E402


def _write_podman_stub(bindir: Path, state_dir: Path, *, build_rc: int = 0, build_sleep: float = 0.0) -> Path:
    """Write a real executable podman stub tracking exists/build calls on disk."""
    bindir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    stub = bindir / "podman"
    body = (
        "#!/usr/bin/env python3\n"
        "import sys, time\n"
        "from pathlib import Path\n"
        f"state = Path({str(state_dir)!r})\n"
        "log = state / 'calls.log'\n"
        "marker = state / 'image.exists'\n"
        "args = sys.argv[1:]\n"
        "with log.open('a', encoding='utf-8') as fh:\n"
        "    fh.write(' '.join(args) + '\\n')\n"
        "if args[:2] == ['image', 'exists']:\n"
        "    if marker.is_file() and marker.read_text(encoding='utf-8').strip() == args[2]:\n"
        "        sys.exit(0)\n"
        "    sys.exit(1)\n"
        "if args[:1] == ['build']:\n"
        f"    if {build_sleep!r} > 0:\n"
        f"        time.sleep({build_sleep!r})\n"
        f"    if {build_rc!r} != 0:\n"
        "        sys.stderr.write('simulated podman build failure\\n')\n"
        f"        sys.exit({build_rc!r})\n"
        "    tag = args[args.index('--tag') + 1]\n"
        "    marker.write_text(tag + '\\n', encoding='utf-8')\n"
        "    sys.exit(0)\n"
        "sys.stderr.write(f'unexpected podman args: {args}\\n')\n"
        "sys.exit(99)\n"
    )
    stub.write_text(body, encoding="utf-8")
    stub.chmod(0o755)
    return stub


class TestLaneImageRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self._orig_env = dict(os.environ)
        os.environ["DOLIOS_LANE_IMAGE_BUILD_LOCK"] = str(self.td / "build.lock")
        os.environ.pop("DOLIOS_LANE_AUTO_BUILD", None)
        os.environ.pop("DOLIOS_LANE_CONTAINERFILE", None)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)
        self._td.cleanup()

    def test_missing_default_image_auto_rebuilds_from_containerfile(self) -> None:
        """Missing default image triggers podman build from Containerfile and recovers."""
        state = self.td / "state"
        podman = _write_podman_stub(self.td / "bin", state, build_rc=0)
        lane_cage.preflight(str(podman), lane_cage.DEFAULT_IMAGE)

        calls = (state / "calls.log").read_text(encoding="utf-8").splitlines()
        build_calls = [c for c in calls if c.startswith("build ")]
        self.assertEqual(len(build_calls), 1, calls)
        expected_cf = str(ROOT / "ci" / "test-image" / "Containerfile")
        self.assertIn(f"--file {expected_cf}", build_calls[0])
        self.assertIn(f"--tag {lane_cage.DEFAULT_IMAGE}", build_calls[0])
        self.assertEqual((state / "image.exists").read_text(encoding="utf-8").strip(), lane_cage.DEFAULT_IMAGE)

    def test_concurrent_preflight_builds_only_once(self) -> None:
        """Two parallel lanes missing the image serialize on the lock and build once."""
        state = self.td / "state"
        podman = _write_podman_stub(self.td / "bin", state, build_rc=0, build_sleep=0.25)
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                lane_cage.preflight(str(podman), lane_cage.DEFAULT_IMAGE)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [])

        calls = (state / "calls.log").read_text(encoding="utf-8").splitlines()
        build_calls = [c for c in calls if c.startswith("build ")]
        self.assertEqual(len(build_calls), 1, calls)

    def test_failed_rebuild_still_raises_lane_cage_unavailable(self) -> None:
        """When podman build fails, preflight raises CageError with lane cage unavailable."""
        state = self.td / "state"
        podman = _write_podman_stub(self.td / "bin", state, build_rc=1)
        with self.assertRaises(lane_cage.CageError) as ctx:
            lane_cage.preflight(str(podman), lane_cage.DEFAULT_IMAGE)
        msg = str(ctx.exception)
        self.assertTrue(msg.startswith("lane cage unavailable:"), msg)
        self.assertIn("auto-rebuild failed", msg)
        self.assertIn("simulated podman build failure", msg)

    def test_non_default_image_and_opt_out_do_not_auto_build(self) -> None:
        """Custom image names and DOLIOS_LANE_AUTO_BUILD=0 fail fast without building."""
        state = self.td / "state"
        podman = _write_podman_stub(self.td / "bin", state, build_rc=0)

        with self.assertRaises(lane_cage.CageError) as ctx1:
            lane_cage.preflight(str(podman), "localhost/dolios-test:custom-missing")
        self.assertIn("lane cage unavailable:", str(ctx1.exception))

        os.environ["DOLIOS_LANE_AUTO_BUILD"] = "0"
        with self.assertRaises(lane_cage.CageError) as ctx2:
            lane_cage.preflight(str(podman), lane_cage.DEFAULT_IMAGE)
        self.assertIn("lane cage unavailable:", str(ctx2.exception))

        calls = (state / "calls.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual([c for c in calls if c.startswith("build ")], [], calls)


if __name__ == "__main__":
    unittest.main()
