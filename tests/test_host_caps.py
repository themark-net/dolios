"""scripts/host_caps.py: host capability tags, host-not-supported, tool-hidden runs.

Fail-recover framing: each test names the failure it guards and what the
receipt must say instead.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "host_caps.py"


def _hc():
    spec = importlib.util.spec_from_file_location("hc_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HC = _hc()


def caps(bwrap=True, pasta=True, bus=True, purpose=(), nnp=0):
    return {"ok": {"bwrap": bwrap, "pasta": pasta, "user-bus": bus}, "hidden_on_purpose": list(purpose),
            "no_new_privs": nnp}


PASTA_FAIL = textwrap.dedent("""\
    test_real_module (tests.test_x.T.test_real_module) ... FAIL

    ======================================================================
    FAIL: test_real_module (tests.test_x.T.test_real_module)
    ----------------------------------------------------------------------
    AssertionError: 'pasta cannot exec' unexpectedly found in 'skipped pasta cannot exec a command here'

    ----------------------------------------------------------------------
    Ran 1 test in 0.1s

    FAILED (failures=1)
    """)
REAL_FAIL = PASTA_FAIL.replace("'pasta cannot exec' unexpectedly found in 'skipped pasta cannot exec a command here'",
                               "AssertionError: 3 != 4")


class ClassifyTest(unittest.TestCase):
    def test_missing_tool_on_host_is_host_not_supported_not_fail(self):
        """Fail: T3 on a pasta-less box scored FAIL. Recover: host-not-supported naming pasta."""
        got = HC.classify(1, PASTA_FAIL, caps(pasta=False))
        self.assertEqual(got["status"], "host-not-supported")
        self.assertEqual(got["host_missing"], ["pasta"])

    def test_same_text_on_a_host_with_the_tool_stays_fail(self):
        """Fail: a host gap excuse hides a real failure on nimo. Recover: FAIL."""
        self.assertEqual(HC.classify(1, PASTA_FAIL, caps())["status"], "FAIL")

    def test_tool_hidden_on_purpose_stays_fail(self):
        """Fail: a variant that hides pasta to model CI excuses itself. Recover: FAIL."""
        self.assertEqual(HC.classify(1, PASTA_FAIL, caps(pasta=False, purpose=["pasta"]))["status"], "FAIL")

    def test_unrelated_failure_on_a_gappy_host_is_fail(self):
        self.assertEqual(HC.classify(1, REAL_FAIL, caps(pasta=False, bwrap=False, bus=False))["status"], "FAIL")

    def test_mixed_blocks_fail_closed(self):
        self.assertEqual(HC.classify(1, PASTA_FAIL + "\n" + REAL_FAIL, caps(pasta=False))["status"], "FAIL")

    def test_nonzero_rc_without_failure_blocks_fails_closed(self):
        """Fail: a crash before unittest prints anything looks host-caused. Recover: FAIL."""
        self.assertEqual(HC.classify(1, "Traceback: ImportError", caps(pasta=False))["status"], "FAIL")
        self.assertEqual(HC.classify(0, "", caps())["status"], "PASS")

    def test_view_collateral_is_variant_not_supported(self):
        """Fail: the bwrap view sets no_new_privs, pasta exec dies, and that scores FAIL.
        Recover: variant-not-supported, which never decides the matrix verdict."""
        inner = caps(bwrap=False, pasta=False, purpose=["bwrap"], nnp=1)
        got = HC.classify(1, PASTA_FAIL, inner, host=caps())
        self.assertEqual(got["status"], "variant-not-supported")
        self.assertIn("nnp", got["collateral"])
        rows = [{"status": "PASS"}, {"status": "variant-not-supported"}]
        self.assertEqual(HC.matrix_verdict(rows), "PASS")
        self.assertEqual(HC.matrix_verdict(rows + [{"status": "FAIL"}]), "FAIL")
        self.assertEqual(HC.matrix_verdict([{"status": "host-not-supported"}, {"status": "variant-unavailable"}]),
                         "host-not-supported")


class IneffectiveHideTest(unittest.TestCase):
    def test_path_hide_that_leaves_the_tool_reachable_is_flagged(self):
        """Fail: a PATH-only hide on a host whose code finds bwrap by absolute path scores the
        test's own PATH assumption as FAIL (seen on nimo, test_pregate_pasta operate test).
        Recover: the row is variant-not-supported with hide_ineffective."""
        self.assertEqual(HC.ineffective_hide(["bwrap"], "path", caps(bwrap=True)), ["bwrap"])
        self.assertEqual(HC.ineffective_hide(["bwrap"], "path", caps(bwrap=False)), [])
        self.assertEqual(HC.ineffective_hide(["bwrap"], "fs", caps(bwrap=True)), [])
        self.assertEqual(HC.ineffective_hide([], None, caps()), [])


class ProbeTest(unittest.TestCase):
    def test_probe_tags_every_capability(self):
        got = HC.probe(fast=True)
        tags = {t.split(":")[0] for t in got["tags"]}
        self.assertEqual(tags, {"bwrap", "pasta", "user-bus", "nnp"})
        self.assertEqual(set(got["ok"]), {"bwrap", "pasta", "user-bus"})

    def test_probe_cli_is_json(self):
        out = subprocess.run([sys.executable, str(SCRIPT), "probe", "--fast"], capture_output=True, text=True,
                             timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("tags", json.loads(out.stdout))


class HideTest(unittest.TestCase):
    def test_path_mirror_drops_hidden_tools_only(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "bin"
            src.mkdir()
            for name in ("bwrap", "pasta", "passt", "git"):
                p = src / name
                p.write_text("#!/bin/sh\n")
                p.chmod(0o755)
            mirror = HC.path_mirror(Path(td) / "m", ["bwrap", "pasta"], str(src))
            self.assertEqual(sorted(os.listdir(mirror)), ["git"])

    def test_path_variant_hides_bwrap_from_which(self):
        """Fail: path-hide-bwrap still shows bwrap on PATH. Recover: shutil.which is None inside."""
        with tempfile.TemporaryDirectory() as td:
            _, env = HC.hidden_env(["bwrap"], "path", Path(td))
            out = subprocess.run([sys.executable, "-c", "import shutil; print(shutil.which('bwrap'))"],
                                 env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(out.stdout.strip(), "None")
            self.assertEqual(env[HC.HIDDEN_ENV], "bwrap")

    def test_fs_variant_shim_rewraps_the_user_unit(self):
        """Fail: pregate_pasta_rerun.sh starts a systemd user unit that sees the real
        bwrap, so the hide leaks. Recover: the shim on the mirror starts /bin/sh, which
        execs bwrap with the same mask around the unit's command."""
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "fakebin"
            fake.mkdir()
            sd = fake / "systemd-run"
            sd.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
            sd.chmod(0o755)
            old = os.environ["PATH"]
            os.environ["PATH"] = f"{fake}{os.pathsep}{old}"
            try:
                prefix, env = HC.hidden_env(["bwrap"], "fs", Path(td) / "s")
            finally:
                os.environ["PATH"] = old
            if prefix is None:
                self.skipTest("no usable bwrap here to build the fs view")
            shim = Path(env["PATH"]) / "systemd-run"
            out = subprocess.run([str(shim), "--user", "--", "python3", "-V"], capture_output=True, text=True,
                                 timeout=30)
            argv = out.stdout.splitlines()
            i = argv.index("--")
            self.assertEqual(argv[i + 1:i + 3], ["/bin/sh", "-c"])
            self.assertIn("/dev/null", argv)
            self.assertEqual(argv[-2:], ["python3", "-V"])

    def test_fs_variant_masks_bwrap_inside_the_view(self):
        if not (HC.probe(fast=True)["ok"]["bwrap"]):
            self.skipTest("no usable bwrap here to build the fs view")
        with tempfile.TemporaryDirectory() as td:
            prefix, env = HC.hidden_env(["bwrap"], "fs", Path(td))
            if prefix is None:
                self.skipTest("bwrap cannot build a --dev-bind / view here")
            out = subprocess.run(prefix + [sys.executable, str(SCRIPT), "probe", "--fast"], env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            inner = json.loads(out.stdout)
            self.assertFalse(inner["ok"]["bwrap"])
            self.assertEqual(inner["hidden_on_purpose"], ["bwrap"])


class ReceiptTest(unittest.TestCase):
    def test_run_tests_receipt_carries_host_caps_and_host_class(self):
        """Fail: a receipt with a host-gap failure looks like a code FAIL. Recover:
        host_caps is recorded and the row's host_class follows classify; rc stays 1."""
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "tests").mkdir()
            (repo / "tests" / "__init__.py").write_text("")
            (repo / "tests" / "test_gap.py").write_text(textwrap.dedent("""\
                import unittest
                class T(unittest.TestCase):
                    def test_gap(self):
                        self.fail("pasta cannot exec a command here")
                """))
            receipt = repo / "r.json"
            out = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_tests.py"), "--root", str(repo),
                                  "--receipt", str(receipt), "-j", "1", "tests.test_gap"],
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
            doc = json.loads(receipt.read_text())
            self.assertIn("tags", doc["host_caps"])
            want = "FAIL" if doc["host_caps"]["ok"]["pasta"] else "host-not-supported"
            self.assertEqual(doc["results"][0]["host_class"], want)
            self.assertEqual(doc["rc"], 1)


if __name__ == "__main__":
    unittest.main()
