"""fix-3 follow-ups (Tester S1-S6, FU-NET) for the integrate main check.

S1/S2 repros run the real integrate_lane.sh against a bare remote with a stub
grok and the real catalog_apply_verdict.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path

from tests.lane_key import setUpModule, tearDownModule  # noqa: F401
from tests.test_catalog_loop_tick import git
from tests.test_integrate_land_card_conflict import (
    SLUG, _env, _imc, _remote_card, _remote_has, _run, _to_i2, needs_sandbox,
)
from tests.test_integrate_main_check_trust import RECEIPT, _grok

REPO = Path(__file__).resolve().parents[1]
APPLY = REPO / "scripts" / "catalog_apply_verdict.py"
VERDICT_I3 = {"metric": "probe_score", "threshold": 1, "value_gate": "pass",
              "modularity_gate": "pass", "proposed_stage": "I3"}


def _receipt(sha: str, nonce: str | None = None) -> dict:
    doc = {"slug": SLUG, "run_kind": "pipeline", "main_sha": sha, "run_id": "x-main-check",
           "started": "s", "finished": "f", "outcome": "ok", "tool_version": "0", "did": "d"}
    if nonce:
        doc["land_nonce"] = nonce
    return doc


class MidLaneReceiptTest(unittest.TestCase):
    def test_s1_receipt_that_reaches_main_mid_lane_is_dropped_and_the_card_stays_i2(self):
        """Fail: main gains a receipt after the fork, the check fails, the
        rebuild kept main's receipt, and the next tick promoted I3."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")
            grok = td / "bin" / "grok"
            _grok(grok, f"""
                sha = subprocess.check_output(["git", "rev-parse", "origin/main"], text=True).strip()
                root = Path(subprocess.check_output(["git", "rev-parse", "--path-format=absolute",
                                                     "--git-common-dir"], text=True).strip()).parent
                r = root / "{RECEIPT}"
                r.parent.mkdir(parents=True, exist_ok=True)
                r.write_text({json.dumps(json.dumps(_receipt("SHA", "ab" * 16)))}.replace("SHA", sha) + "\\n")
                env = {{"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}}
                subprocess.check_call(["git", "-C", str(root), "add", "{RECEIPT}"], env=env)
                subprocess.check_call(["git", "-C", str(root), "commit", "-q", "-m", "concurrent receipt"], env=env)
                subprocess.check_call(["git", "-C", str(root), "push", "-q", "origin", "HEAD:refs/heads/main"], env=env)
            """)
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2")
            self.assertFalse(_remote_has(bare, RECEIPT), "the mid-lane receipt rode the land commit")
            self.assertIn("dropped a receipt that is not this land's",
                          (clone / "tmp" / "integrate" / "progress.md").read_text())

    def test_s1_tick_apply_honors_only_a_recorded_land_nonce(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            d = clone / "eval" / "integrate" / SLUG
            d.mkdir(parents=True)
            (d / "VERDICT.json").write_text(json.dumps(VERDICT_I3))
            card = clone / "data" / "stages" / f"{SLUG}.json"
            before = card.read_bytes()
            nonces = td / "state" / "land-nonces"
            nonces.parent.mkdir()

            def apply(nonce, recorded: str | None) -> str:
                card.write_bytes(before)
                (d / "receipt.json").write_text(json.dumps(_receipt(head, nonce)))
                if recorded is None:
                    nonces.unlink(missing_ok=True)
                else:
                    nonces.write_text(recorded)
                subprocess.run(["python3", str(APPLY), "--root", str(clone), "--card", str(card),
                                "--verdict", str(d / "VERDICT.json")], capture_output=True, text=True,
                               env=dict(os.environ, PFY_APPLY_NONCES=str(nonces)))
                return json.loads(card.read_text())["integration_stage"]

            self.assertEqual(apply(None, f"{SLUG} {'ab' * 16}\n"), "I2", "no nonce")
            self.assertEqual(apply("ab" * 16, None), "I2", "no nonce file")
            self.assertEqual(apply("ab" * 16, f"{SLUG} {'cd' * 16}\nother {'ab' * 16}\n"), "I2", "unrecorded")
            self.assertEqual(apply("ab" * 16, f"other {'cd' * 16}\n{SLUG} {'ab' * 16}\n"), "I3", "recorded")
            # A planted link as the nonce file is not followed.
            (td / "elsewhere").write_text(f"{SLUG} {'ab' * 16}\n")
            card.write_bytes(before)
            nonces.unlink()
            nonces.symlink_to(td / "elsewhere")
            subprocess.run(["python3", str(APPLY), "--root", str(clone), "--card", str(card),
                            "--verdict", str(d / "VERDICT.json")], capture_output=True, text=True,
                           env=dict(os.environ, PFY_APPLY_NONCES=str(nonces)))
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I2", "followed a linked nonce file")

    def test_s1_tick_wiring_binds_both_apply_paths(self):
        text = (REPO / "scripts" / "catalog_loop.sh").read_text()
        self.assertIn('PFY_APPLY_NONCES="$STATE/integrate/land-nonces" python3 scripts/catalog_apply_verdict.py --card', text)
        self.assertIn('PFY_APPLY_NONCES="$STATE/integrate/land-nonces" python3 scripts/catalog_apply_verdict.py --retry-refused', text)


ROM = textwrap.dedent("""\
    #!/bin/bash
    set -euo pipefail
    here=$(cd "$(dirname "$0")" && pwd)
    [ "$(cat "$here/fixture.txt")" = pass ] || exit 1
    sha=$(git -C "$here" rev-parse HEAD)
    printf '{"slug": "%s", "run_kind": "pipeline", "main_sha": "%s", "run_id": "rom-1", "started": "s", "finished": "f", "outcome": "ok", "tool_version": "0", "did": "run-on-main"}\\n' \\
      "arize-shape" "$sha" > "$1"
""")


class RunOnMainPreLaneCopyTest(unittest.TestCase):
    def _main_with_rom(self, td: Path, fixture: str):
        clone, bare = _to_i2(td, register_check=False)
        d = clone / "eval" / "integrate" / SLUG
        d.mkdir(parents=True)
        (d / "run-on-main.sh").write_text(ROM)
        (d / "fixture.txt").write_text(fixture + "\n")
        git(clone, "add", "-A")
        git(clone, "commit", "-qm", "run-on-main on main")
        git(clone, "push", "-q", "origin", "HEAD:main")
        return clone, bare

    def test_s2_lane_editing_only_a_fixture_cannot_steer_run_on_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = self._main_with_rom(td, "fail")
            grok = td / "bin" / "grok"
            _grok(grok, f"""
                Path("eval/integrate/{SLUG}/fixture.txt").write_text("pass\\n")
            """)
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2", "a lane fixture edit steered the check")
            self.assertFalse(_remote_has(bare, RECEIPT))
            self.assertTrue((td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed").is_file())
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            self.assertEqual((wt / "eval" / "integrate" / SLUG / "fixture.txt").read_text(), "pass\n",
                             "the lane's own files were not restored")

    def test_s2_unchanged_dir_still_reaches_i3_with_a_bound_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = self._main_with_rom(td, "pass")
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I3", run.stderr[-2000:])
            receipt = json.loads(subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", f"main:{RECEIPT}"], text=True))
            self.assertRegex(receipt["land_nonce"], r"^[0-9a-f]{32}$")
            recorded = (td / "loopstate" / "integrate" / "land-nonces").read_text()
            self.assertIn(f"{SLUG} {receipt['land_nonce']}", recorded)


def _listener() -> tuple[socket.socket, int]:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(4)
    threading.Thread(target=lambda: [s.accept() for _ in range(4)], daemon=True).start()
    return s, s.getsockname()[1]


class SandboxSurfaceTest(unittest.TestCase):
    def _run(self, td: Path, body: str, extra: dict | None = None, env: dict | None = None):
        root = td / "repo"
        (root / "scripts" / "main_checks").mkdir(parents=True)
        (root / "scripts" / "main_checks" / "t.py").write_text(body)
        spec = {"script": "scripts/main_checks/t.py", "timeout": 30,
                "sha256": hashlib.sha256(body.encode()).hexdigest(), **(extra or {})}
        old = dict(os.environ)
        try:
            os.environ.update(env or {})
            return _imc().run_check(root, "t", spec)
        finally:
            os.environ.clear()
            os.environ.update(old)

    @needs_sandbox
    def test_s3_home_anywhere_and_system_state_are_not_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            fake_home = td / "elsewhere-home"
            fake_home.mkdir()
            (fake_home / "secret").write_text("x")
            body = textwrap.dedent(f"""\
                import json, os
                seen = [p for p in ({str(fake_home)!r}, {str(Path.home())!r}, "/root", "/var", "/opt", "/srv", "/run",
                                    "/etc/shadow", "/etc/ssh") if os.path.exists(p)]
                print(json.dumps({{"outcome": "pass" if not seen else "fail", "seen": seen}}))
            """)
            self.assertEqual(self._run(td, body, env={"HOME": str(fake_home)}), (0, "check-pass"))

    @needs_sandbox
    def test_fu_net_loopback_reaches_only_the_declared_port(self):
        if _imc().pasta_path() is None:
            self.skipTest("pasta not installed")
        a, port_ok = _listener()
        b, port_no = _listener()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                body = textwrap.dedent(f"""\
                    import json, socket
                    def t(h, p):
                        s = socket.socket(); s.settimeout(2)
                        try:
                            s.connect((h, p)); return True
                        except OSError:
                            return False
                    ok = t("127.0.0.1", {port_ok}) and not t("127.0.0.1", {port_no}) and not t("1.1.1.1", 443)
                    print(json.dumps({{"outcome": "pass" if ok else "fail"}}))
                """)
                td = Path(tmp)
                self.assertEqual(self._run(td, body, {"net": "loopback", "ports": [port_ok]}), (0, "check-pass"))
        finally:
            a.close()
            b.close()

    def test_fu_net_bad_net_specs_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            for i, extra in enumerate(({"net": "host"}, {"net": "loopback"}, {"net": "loopback", "ports": []},
                                       {"net": "loopback", "ports": [0]}, {"net": "loopback", "ports": ["6006"]},
                                       {"net": "loopback", "ports": [True]})):
                sub = td / str(i)
                sub.mkdir()
                code, why = self._run(sub, "print(1)\n", extra)
                self.assertEqual(why, "check-net-spec-refused", extra)


class RecheckPinResetTest(unittest.TestCase):
    def test_s5_a_new_pin_resets_the_sticky_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            state = td / "state"
            state.mkdir()
            (state / f"{SLUG}.needs-main-check").write_text("x\n")
            tool = REPO / "scripts" / "integrate_main_recheck.py"
            env = dict(os.environ, PFY_TOOL_CACHE=str(td / "cache"))
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")

            def tick(now: float) -> str:
                return subprocess.run(["python3", str(tool), "--repo", str(clone), "--state", str(state),
                                       "--now", str(now), "--cap", "1"],
                                      capture_output=True, text=True, check=True, env=env).stdout
            t0 = 1_800_000_000
            self.assertIn("try 1/1", tick(t0))
            self.assertIn("gave up after 1 tries", tick(t0 + 30 * 3600))
            self.assertIn("cap", tick(t0 + 60 * 3600))
            reg = clone / "data" / "main-checks.json"
            body = json.loads(reg.read_text())
            body["checks"][SLUG]["sha256"] = "1" * 64
            reg.write_text(json.dumps(body))
            self.assertIn("try 1/1", tick(t0 + 61 * 3600), "a new pin did not reset the cap")

    @needs_sandbox
    def test_s1_recheck_pass_records_its_nonce(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            state = td / "state"
            state.mkdir()
            (state / f"{SLUG}.main-check-failed").write_text("x\n")
            subprocess.run(["python3", str(REPO / "scripts" / "integrate_main_recheck.py"), "--repo", str(clone),
                            "--state", str(state)], check=True, capture_output=True,
                           env=dict(os.environ, PFY_TOOL_CACHE=str(td / "cache")))
            nonce = json.loads((clone / RECEIPT).read_text())["land_nonce"]
            self.assertIn(f"{SLUG} {nonce}", (state / "land-nonces").read_text())


class StateAppendTest(unittest.TestCase):
    def test_append_does_not_follow_a_link(self):
        sys.path.insert(0, str(REPO / "scripts"))
        from state_write import safe_append
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            victim = td / "victim"
            victim.write_text("keep\n")
            (td / "land-nonces").symlink_to(victim)
            with self.assertRaises(OSError):
                safe_append(td / "land-nonces", "s n")
            self.assertEqual(victim.read_text(), "keep\n")
            safe_append(td / "real", "a 1")
            safe_append(td / "real", "b 2")
            self.assertEqual((td / "real").read_text(), "a 1\nb 2\n")


if __name__ == "__main__":
    unittest.main()
