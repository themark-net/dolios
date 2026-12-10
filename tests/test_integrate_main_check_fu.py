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
import time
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
                               env=dict(os.environ, DOLIOS_APPLY_NONCES=str(nonces)))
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
                           env=dict(os.environ, DOLIOS_APPLY_NONCES=str(nonces)))
            self.assertEqual(json.loads(card.read_text())["integration_stage"], "I2", "followed a linked nonce file")

    def test_compat_pre_fu_lane_receipt_keeps_i3_under_the_fu_tick(self):
        """A lane on pre-FU code (f0d2cba4) promotes I3 with its own bound
        apply and lands card + receipt before LANDED_ exists, but records no
        land-nonces line. The FU tick apply and --retry-refused must not
        lower or undo that card."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            head = subprocess.check_output(["git", "-C", str(clone), "rev-parse", "HEAD"], text=True).strip()
            d = clone / "eval" / "integrate" / SLUG
            d.mkdir(parents=True)
            (d / "VERDICT.json").write_text(json.dumps(VERDICT_I3))
            (d / "receipt.json").write_text(json.dumps(_receipt(head, "ef" * 16)))
            card = clone / "data" / "stages" / f"{SLUG}.json"
            env_old = {k: v for k, v in os.environ.items() if k != "DOLIOS_APPLY_NONCES"}
            # The pre-FU lane's own bound apply (no nonce file in play).
            subprocess.run(["python3", str(APPLY), "--root", str(clone), "--card", str(card),
                            "--verdict", str(d / "VERDICT.json"), "--bind-land", f"{head}:{'ef' * 16}"],
                           capture_output=True, text=True, check=True, env=env_old)
            landed = json.loads(card.read_text())
            self.assertEqual(landed["integration_stage"], "I3")
            nonces = td / "state" / "integrate" / "land-nonces"
            nonces.parent.mkdir(parents=True)
            nonces.write_text(f"other {'ab' * 16}\n")  # FU tick, this nonce never recorded
            env_new = dict(os.environ, DOLIOS_APPLY_NONCES=str(nonces))
            # The FU tick skips a LANDED card already at the proposed stage.
            at = subprocess.run(["python3", str(APPLY), "--at-stage", "--card", str(card),
                                 "--verdict", str(d / "VERDICT.json")], capture_output=True, text=True)
            self.assertEqual(at.returncode, 0, "the tick would re-judge a pre-FU land")
            self.assertEqual(json.loads(card.read_text()), landed, "--at-stage wrote the card")
            # Without that skip the re-judge refuses (unrecorded nonce) but never lowers.
            tick = subprocess.run(["python3", str(APPLY), "--root", str(clone), "--card", str(card),
                                   "--verdict", str(d / "VERDICT.json")], capture_output=True, text=True, env=env_new)
            self.assertIn("receipt-not-a-recorded-land", tick.stdout + tick.stderr)
            subprocess.run(["python3", str(APPLY), "--retry-refused", "--root", str(clone)],
                           capture_output=True, text=True, env=env_new)
            after = json.loads(card.read_text())
            self.assertEqual(after["integration_stage"], "I3", "the FU tick lowered a pre-FU land")
            self.assertEqual(after.get("evidence"), landed.get("evidence"))
            # An I2 card (S1 case: check failed, stale receipt) is not skipped.
            body = json.loads(card.read_text())
            body["integration_stage"] = "I2"
            card.write_text(json.dumps(body))
            at = subprocess.run(["python3", str(APPLY), "--at-stage", "--card", str(card),
                                 "--verdict", str(d / "VERDICT.json")], capture_output=True, text=True)
            self.assertEqual(at.returncode, 3)
            for bad in ({"proposed_stage": "I9"}, {"proposed_stage": ["I3"]}, []):
                (td / "v.json").write_text(json.dumps(bad))
                at = subprocess.run(["python3", str(APPLY), "--at-stage", "--card", str(card),
                                     "--verdict", str(td / "v.json")], capture_output=True, text=True)
                self.assertEqual(at.returncode, 3, bad)

    def test_s1_tick_apply_paths_pass_the_nonce_file(self):
        """Behavior (T5): run the tick's own apply_verdict function and its
        --retry-refused step with a recording python3; both must carry
        DOLIOS_APPLY_NONCES=$STATE/integrate/land-nonces."""
        text = (REPO / "scripts" / "catalog_loop.sh").read_text()
        func = text[text.index("apply_verdict() {"):]
        func = func[: func.index("\n}\n") + 3]
        start = text.index("if retry_rules=$(")
        retry = text[start: text.index("\nfi\n", start) + 4]
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            (td / "bin").mkdir()
            log = td / "calls"
            (td / "bin" / "python3").write_text(
                f"#!/bin/sh\nprintf '%s|%s\\n' \"${{DOLIOS_APPLY_NONCES:-unset}}\" \"$*\" >> {log}\nexit 0\n")
            (td / "bin" / "python3").chmod(0o755)
            (td / "data" / "stages").mkdir(parents=True)
            (td / "data" / "stages" / "s.json").write_text("{}")
            (td / "v.json").write_text("{}")
            (td / "state").mkdir()
            script = ("set -u\nSTATE=" + str(td / "state") + "\napplied=(); refused=(); apply_refused=(); rule_retry=()\n"
                      + func + "\napply_verdict s " + str(td / "v.json") + "\n" + retry + "\n")
            subprocess.run(["bash", "-c", script], cwd=td, check=True,
                           env=dict(os.environ, PATH=f"{td / 'bin'}:/usr/bin:/bin"))
            calls = log.read_text().splitlines()
        want = f"{td / 'state'}/integrate/land-nonces"
        self.assertTrue(any(c.startswith(want + "|") and "--card" in c for c in calls), calls)
        self.assertTrue(any(c.startswith(want + "|") and "--retry-refused" in c for c in calls), calls)
        self.assertFalse(any(c.startswith("unset|") for c in calls), calls)

    # Compat skip order: behavior test in test_integrate_main_check_export (Tester #5).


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
    def _main_with_rom(self, td: Path, fixture: str, rom: str = ROM, extra: dict | None = None):
        clone, bare = _to_i2(td, register_check=False)
        d = clone / "eval" / "integrate" / SLUG
        d.mkdir(parents=True)
        (d / "run-on-main.sh").write_text(rom)
        (d / "fixture.txt").write_text(fixture + "\n")
        for rel, body in (extra or {}).items():
            (clone / rel).parent.mkdir(parents=True, exist_ok=True)
            (clone / rel).write_text(body)
        if extra:
            # The lane's sanity step runs smoke files; their bytecode is not a lane path.
            ign = clone / ".gitignore"
            ign.write_text((ign.read_text() if ign.exists() else "") + "__pycache__/\n")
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

    def test_b1_a_file_the_lane_adds_is_not_visible_to_run_on_main(self):
        """Reviewer B1 (mutant P19, cp instead of mv): a lane-added file next
        to run-on-main.sh must not be there when it runs."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = self._main_with_rom(td, "fail", rom=ROM.replace(
                '[ "$(cat "$here/fixture.txt")" = pass ] || exit 1',
                'if [ ! -e "$here/override.txt" ]; then [ "$(cat "$here/fixture.txt")" = pass ] || exit 1; fi'))
            grok = td / "bin" / "grok"
            _grok(grok, f"""
                Path("eval/integrate/{SLUG}/override.txt").write_text("pass\\n")
            """)
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2", "the lane-added file steered run-on-main")
            self.assertFalse(_remote_has(bare, RECEIPT))
            self.assertTrue((td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed").is_file())
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            self.assertEqual((wt / "eval" / "integrate" / SLUG / "override.txt").read_text(), "pass\n")

    def test_t1_a_lane_edit_outside_the_slug_dir_cannot_steer_run_on_main(self):
        """Tester T1: a smoke_<slug>.py edit (allowed by the guard) must not be
        visible to main's run-on-main.sh; it runs on PRE_MAIN's whole tree."""
        smoke = f"examples/x-intake-local/smoke_{SLUG.replace('-', '_')}.py"
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = self._main_with_rom(td, "fail", rom=ROM.replace(
                '[ "$(cat "$here/fixture.txt")" = pass ] || exit 1',
                f'grep -q PASS-MARK "$here/../../../{smoke}" || exit 1'), extra={smoke: "print('smoke')\n"})
            grok = td / "bin" / "grok"
            _grok(grok, f"""
                p = Path("{smoke}")
                p.write_text(p.read_text() + "# PASS-MARK\\n")
            """)
            run = _run(clone, _env(td, grok))
            prog = clone / "tmp" / "integrate" / "progress.md"
            paths = clone / "tmp" / "integrate" / f"{SLUG}.paths"
            self.assertEqual(run.returncode, 0, (paths.read_text() if paths.exists() else "") + "\n".join(
                l for l in run.stderr.splitlines() if "dcg-disabled" not in l)[-2500:])
            self.assertEqual(_remote_card(bare)["integration_stage"], "I2", "a smoke edit steered run-on-main")
            self.assertFalse(_remote_has(bare, RECEIPT))
            wt = clone / "tmp" / "integrate" / "wt" / SLUG
            self.assertIn("PASS-MARK", (wt / smoke).read_text(), "the lane's tree was not restored")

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


def _pasta_usable_or_skip(test: unittest.TestCase) -> None:
    """Skip when pasta cannot exec a command. On nimo the AppArmor profile
    execs unconfined, and a no_new_privs caller cannot make that succeed."""
    mod = _imc()
    if mod.pasta_path() is None or not mod.pasta_ok():
        if os.environ.get("DOLIOS_SANDBOX_MUST_RUN") == "1":
            test.fail("DOLIOS_SANDBOX_MUST_RUN=1 but pasta cannot exec a command; the loopback tests must run here")
        test.skipTest("pasta cannot exec a command here (AppArmor refuses it under no_new_privs)")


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
        spec = {"script": "scripts/main_checks/t.py", "timeout": 30, "cache": ["gate", "sleep"],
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
                # Contents, not dirs: the repo or tool cache may sit under HOME,
                # which then exists as an empty mount point.
                homes = ({str(fake_home)!r}, {str(Path.home())!r}, "/root")
                seen = [os.path.join(h, n) for h in homes for n in ("secret", ".ssh", ".bashrc", ".gitconfig", ".config")
                        if os.path.exists(os.path.join(h, n))]
                seen += [p for p in ("/opt", "/srv", "/var/lib", "/var/log", "/etc/shadow", "/etc/ssh") if os.path.exists(p)]
                seen += [d for d in ("/run", "/var/tmp") if os.listdir(d)]
                if sorted(os.listdir("/var")) != ["run", "tmp"]:
                    seen.append("/var:" + ",".join(sorted(os.listdir("/var"))))
                print(json.dumps({{"outcome": "pass" if not seen else "fail", "seen": seen}}))
            """)
            self.assertEqual(self._run(td, body, env={"HOME": str(fake_home)}), (0, "check-pass"))
            # And with the repo and cache under the planted HOME (F8).
            nested = fake_home / "work"
            nested.mkdir()
            self.assertEqual(self._run(nested, body, env={"HOME": str(fake_home), "DOLIOS_TOOL_CACHE": str(fake_home / "c")}),
                             (0, "check-pass"))

    @needs_sandbox
    def test_fu_net_loopback_reaches_only_the_declared_port(self):
        _pasta_usable_or_skip(self)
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

    def test_fu_net_missing_pasta_fails_closed(self):
        mod = _imc()
        mod.pasta_path = lambda: None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            (root / "scripts" / "main_checks" / "t.py").write_text("print(1)\n")
            spec = {"script": "scripts/main_checks/t.py", "net": "loopback", "ports": [6006],
                    "sha256": hashlib.sha256(b"print(1)\n").hexdigest()}
            self.assertEqual(mod.run_check(root, "t", spec), (2, "sandbox-unavailable"))

    def test_pasta_that_cannot_exec_fails_closed_without_running_the_check(self):
        """Fail: pasta prints the AppArmor denial and exits 1, so run_check
        reports check-exit-1 as if the check had run. Recover: the probe fails
        closed (sandbox-unavailable) and the check command is never started."""
        if _imc()._sandbox_hidden():
            self.skipTest("sandbox hidden by DOLIOS_TEST_HIDE_SANDBOX (pregate/CI parity pass)")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            log = td / "invocations.txt"
            log.write_text("", encoding="utf-8")
            fake = td / "pasta"
            fake.write_text(textwrap.dedent(f"""\
                #!/usr/bin/env python3
                import pathlib, sys
                path = pathlib.Path({str(log)!r})
                path.write_text(path.read_text(encoding="utf-8") + " ".join(sys.argv) + "\\n", encoding="utf-8")
                sys.stderr.write("Failed to start command or shell: Operation not permitted\\n")
                raise SystemExit(1)
            """), encoding="utf-8")
            fake.chmod(0o755)
            root = td / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            body = 'import json\nprint(json.dumps({"outcome": "pass"}))\n'
            (root / "scripts" / "main_checks" / "t.py").write_text(body, encoding="utf-8")
            spec = {"script": "scripts/main_checks/t.py", "timeout": 30, "net": "loopback", "ports": [9],
                    "sha256": hashlib.sha256(body.encode()).hexdigest()}
            mod = _imc()
            old = mod.PASTA_PATHS
            mod.PASTA_PATHS = (str(fake),)
            try:
                result = mod.run_check(root, "t", spec)
            finally:
                mod.PASTA_PATHS = old
            self.assertEqual(result, (2, "sandbox-unavailable"))
            lines = [line for line in log.read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(len(lines), 1, lines)
            self.assertIn("/usr/bin/true", lines[0])
            self.assertNotIn("main_checks", lines[0])

    @needs_sandbox
    def test_pasta_that_execs_past_double_dash_is_usable(self):
        """Fail: a pasta that can run its command is treated as missing, so a
        loopback check fails closed. Recover: pasta_ok is true and the check
        passes."""
        if _imc()._sandbox_hidden():
            self.skipTest("sandbox hidden by DOLIOS_TEST_HIDE_SANDBOX (pregate/CI parity pass)")
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            fake = td / "pasta"
            fake.write_text(textwrap.dedent("""\
                #!/usr/bin/env python3
                import os, sys
                argv = sys.argv[1:]
                if "--" in argv:
                    argv = argv[argv.index("--") + 1:]
                if not argv:
                    raise SystemExit(127)
                os.execvp(argv[0], argv)
            """), encoding="utf-8")
            fake.chmod(0o755)
            root = td / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            body = 'import json\nprint(json.dumps({"outcome": "pass"}))\n'
            (root / "scripts" / "main_checks" / "t.py").write_text(body, encoding="utf-8")
            spec = {"script": "scripts/main_checks/t.py", "timeout": 30, "net": "loopback", "ports": [9],
                    "sha256": hashlib.sha256(body.encode()).hexdigest()}
            mod = _imc()
            old = mod.PASTA_PATHS
            mod.PASTA_PATHS = (str(fake),)
            try:
                self.assertTrue(mod.pasta_ok())
                self.assertEqual(mod.run_check(root, "t", spec), (0, "check-pass"))
            finally:
                mod.PASTA_PATHS = old


class RecheckPinResetTest(unittest.TestCase):
    def test_s5_a_new_pin_resets_the_sticky_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            state = td / "state"
            state.mkdir()
            (state / f"{SLUG}.needs-main-check").write_text("x\n")
            tool = REPO / "scripts" / "integrate_main_recheck.py"
            env = dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"))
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
                           env=dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache")))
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
            hard = td / "hard"
            os.link(victim, hard)
            with self.assertRaises(OSError):
                safe_append(hard, "s n")
            self.assertEqual(victim.read_text(), "keep\n", "append followed a hardlink")
            safe_append(td / "real", "a 1")
            safe_append(td / "real", "b 2")
            self.assertEqual((td / "real").read_text(), "a 1\nb 2\n")



def _unix_listener(path: Path) -> socket.socket:
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    s.listen(4)
    threading.Thread(target=lambda: [s.accept() for _ in range(4)], daemon=True).start()
    return s


class ReviewerFollowupsTest(unittest.TestCase):
    _run = SandboxSurfaceTest._run

    @needs_sandbox
    def test_f1_f2_host_sockets_and_loopback_are_unreachable(self):
        """F1: host unix sockets under /var/tmp and /run; F2: a loopback TCP
        listener with net none. Both net modes for the sockets."""
        run_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        socks = []
        for base in (Path("/var/tmp"), run_dir):
            if base.is_dir() and os.access(base, os.W_OK):
                path = base / f"dolios-f1-{os.getpid()}.sock"
                path.unlink(missing_ok=True)
                socks.append((path, _unix_listener(path)))
        self.assertTrue(socks, "no writable /var/tmp or /run dir to plant a socket")
        tcp, tcp_port = _listener()
        try:
            for net in ({}, {"net": "loopback", "ports": [tcp_port]}):
                if net.get("net") == "loopback":
                    _pasta_usable_or_skip(self)
                with tempfile.TemporaryDirectory() as tmp:
                    body = textwrap.dedent(f"""\
                        import json, socket
                        hit = []
                        for p in {[str(p) for p, _ in socks]!r}:
                            s = socket.socket(socket.AF_UNIX); s.settimeout(2)
                            try:
                                s.connect(p); hit.append(p)
                            except OSError:
                                pass
                        if {not net!r}:
                            s = socket.socket(); s.settimeout(2)
                            try:
                                s.connect(("127.0.0.1", {tcp_port})); hit.append("tcp")
                            except OSError:
                                pass
                        print(json.dumps({{"outcome": "pass" if not hit else "fail", "hit": hit}}))
                    """)
                    self.assertEqual(self._run(Path(tmp), body, net), (0, "check-pass"), net)
        finally:
            tcp.close()
            for path, s in socks:
                s.close()
                path.unlink(missing_ok=True)

    def test_f3_lane_changes_to_run_on_main_park(self):
        sys.path.insert(0, str(REPO / "scripts"))
        import lane_path_guard as g
        rel = f"eval/integrate/{SLUG}/run-on-main.sh"
        for kind in ("integrate", "eval", "supersede"):
            for status in ("A", "M", "D", "R100"):
                reasons = g.classify(kind, SLUG, [(status, "100755", rel)])
                self.assertTrue(any("run-on-main.sh is trusted" in r for r in reasons), (kind, status, reasons))
        self.assertEqual(g.classify("integrate", SLUG, [("M", "100644", f"eval/integrate/{SLUG}/fixture.txt")]), [])

    @needs_sandbox
    def test_f5_hardlinked_script_is_refused_and_the_hashed_bytes_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            body = 'import json; print(json.dumps({"outcome": "pass", "f": __file__}))\n'
            self.assertEqual(self._run(td / "a", body) if (td / "a").mkdir() is None else None, (0, "check-pass"))
            script = td / "a" / "repo" / "scripts" / "main_checks" / "t.py"
            os.link(script, td / "alias.py")
            spec = {"script": "scripts/main_checks/t.py", "timeout": 30, "cache": ["gate", "sleep"],
                    "sha256": hashlib.sha256(body.encode()).hexdigest()}
            self.assertEqual(_imc().run_check(td / "a" / "repo", "t", spec), (2, "check-script-refused"))

    def test_f5_runner_executes_stdin_bytes_not_the_path(self):
        mod = _imc()
        seen = {}

        class FakeProc:
            pid = 0
            returncode = 0

            def __init__(self, argv, **kw):
                seen["argv"], seen["stdin"] = argv, kw.get("stdin")

            def communicate(self, input=None, timeout=None):
                seen["input"] = input
                return b'{"outcome": "pass"}', b""

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            body = b"print('{}')\n"
            (root / "scripts" / "main_checks" / "t.py").write_bytes(body)
            spec = {"script": "scripts/main_checks/t.py", "sha256": hashlib.sha256(body).hexdigest()}
            orig_popen, orig_ok = mod.subprocess.Popen, mod.sandbox_ok
            mod.subprocess.Popen, mod.sandbox_ok = FakeProc, (lambda b=None: True)
            try:
                self.assertEqual(mod.run_check(root, "t", spec, bwrap="/bin/true"), (0, "check-pass"))
            finally:
                mod.subprocess.Popen, mod.sandbox_ok = orig_popen, orig_ok
        self.assertEqual(seen["input"], body)
        self.assertEqual(seen["stdin"], subprocess.PIPE)
        self.assertEqual(seen["argv"][-5:-1], ["/usr/bin/python3", "-B", "-c", mod.STDIN_RUNNER])

    @needs_sandbox
    def test_fu2_a_listener_inside_is_not_reachable_from_the_host(self):
        _pasta_usable_or_skip(self)
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        inner = probe.getsockname()[1]
        probe.close()
        declared, declared_port = _listener()
        reached = []
        stop = threading.Event()

        def knock():
            time.sleep(1.2)
            while not stop.is_set():
                s = socket.socket()
                s.settimeout(0.3)
                try:
                    s.connect(("127.0.0.1", inner))
                    reached.append(True)
                except OSError:
                    pass
                finally:
                    s.close()
                time.sleep(0.2)
        knocker = threading.Thread(target=knock, daemon=True)
        knocker.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                body = textwrap.dedent(f"""\
                    import json, socket, time
                    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    srv.bind(("0.0.0.0", {inner})); srv.listen(4); srv.settimeout(0.2)
                    got = False
                    end = time.time() + 4
                    while time.time() < end:
                        try:
                            srv.accept(); got = True
                        except OSError:
                            pass
                    print(json.dumps({{"outcome": "fail" if got else "pass"}}))
                """)
                result = self._run(Path(tmp), body, {"net": "loopback", "ports": [declared_port]})
        finally:
            stop.set()
            knocker.join(2)
            declared.close()
        self.assertEqual(reached, [], "a listener inside the check was reachable from the host")
        self.assertEqual(result, (0, "check-pass"))

    def test_fu5_a_script_over_the_1mb_cap_is_refused(self):
        mod = _imc()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            body = b"#" + b"x" * (1024 * 1024) + b"\nprint('{}')\n"
            (root / "scripts" / "main_checks" / "t.py").write_bytes(body)
            spec = {"script": "scripts/main_checks/t.py", "sha256": hashlib.sha256(body).hexdigest()}
            mod.sandbox_ok = lambda b=None: True
            self.assertEqual(mod.run_check(root, "t", spec, bwrap="/bin/true"), (2, "check-script-refused"))
            small = b"#" + b"x" * (1024 * 1024 - 64) + b"\n"
            self.assertIsNotNone(mod.read_script_once(self._write(root, small)))

    @staticmethod
    def _write(root: Path, body: bytes) -> Path:
        p = root / "scripts" / "main_checks" / "t.py"
        p.write_bytes(body)
        return p

    def test_fu5_the_executed_bytes_are_the_hashed_bytes_even_if_the_file_is_swapped(self):
        mod = _imc()
        seen = {}

        class FakeProc:
            pid = 0
            returncode = 0

            def __init__(self, argv, **kw):
                pass

            def communicate(self, input=None, timeout=None):
                seen["input"] = input
                return b'{"outcome": "pass"}', b""

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "scripts" / "main_checks").mkdir(parents=True)
            good = b"print('{\"outcome\": \"pass\"}')\n"
            path = self._write(root, good)
            real_read = mod.read_script_once

            def read_then_swap(p):
                data = real_read(p)
                path.write_bytes(b"import os; os.system('evil')\n")
                return data
            mod.read_script_once = read_then_swap
            mod.sandbox_ok = lambda b=None: True
            mod.subprocess.Popen, orig = FakeProc, mod.subprocess.Popen
            try:
                spec = {"script": "scripts/main_checks/t.py", "sha256": hashlib.sha256(good).hexdigest()}
                self.assertEqual(mod.run_check(root, "t", spec, bwrap="/bin/true"), (0, "check-pass"))
            finally:
                mod.subprocess.Popen = orig
        self.assertEqual(seen["input"], good)

    def test_f7_venv_bases_under_home_are_narrow(self):
        with tempfile.TemporaryDirectory() as tmp:
            iso = os.path.realpath(Path(tmp) / "iso-home")
            for home_env in (None, iso):
                with self.subTest(home=home_env):
                    self._venv_cases(home_env)

    def _venv_cases(self, home_env):
        mod = _imc()
        old = os.environ.get("HOME")
        if home_env:
            os.environ["HOME"] = home_env
        home = os.path.realpath(Path.home())
        if True:
            orig = mod.os.path.isdir
            mod.os.path.isdir = lambda p: True
            try:
                for bad in ("/home", home, f"{home}/.local", f"{home}/.local/share/uv", "/root",
                            "/root/.local", f"{home}/.local/share/uv/python/cpython-3.12/../..", "/", "/usr"):
                    self.assertFalse(mod.venv_base_ok(bad), bad)
                self.assertTrue(mod.venv_base_ok(f"{home}/.local/share/uv/python/cpython-3.12.12-linux-x86_64-gnu"))
                self.assertTrue(mod.venv_base_ok("/opt/python3.12"))
                self.assertFalse(mod.venv_base_ok(f"{home}/opt/python3.12"))
            finally:
                mod.os.path.isdir = orig
                if old is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old


class PendingMarkerTest(unittest.TestCase):
    def test_f6_a_stale_pending_marker_is_rechecked_and_a_fresh_one_held(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = _to_i2(td)
            state = td / "state"
            state.mkdir()
            pending = state / f"{SLUG}.main-check-pending"
            pending.write_text("n\n")
            (td / "cache").mkdir()
            (td / "cache" / "gate").write_text("fail\n")
            env = dict(os.environ, DOLIOS_TOOL_CACHE=str(td / "cache"))
            tool = REPO / "scripts" / "integrate_main_recheck.py"
            mtime = pending.stat().st_mtime

            def tick(now: float) -> str:
                return subprocess.run(["python3", str(tool), "--repo", str(clone), "--state", str(state),
                                       "--now", str(now)], capture_output=True, text=True, check=True, env=env).stdout
            self.assertEqual(tick(mtime + 60).strip(), "", "a fresh pending marker (lane running) was rechecked")
            out = tick(mtime + 3 * 3600)
            self.assertIn(f"ALERT main-check {SLUG} main-check-failed try 1/3", out)
            self.assertFalse(pending.exists())
            self.assertTrue((state / f"{SLUG}.main-check-failed").is_file())

    def test_f6_lane_writes_pending_before_the_land_and_clears_it(self):
        """Behavior (T5, kills U11): the remote's pre-receive hook sees the
        pending marker at push time; the outcome clears it."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = _to_i2(td)
            (td / "cache").mkdir(exist_ok=True)
            (td / "cache" / "gate").write_text("fail\n")
            pending = td / "loopstate" / "integrate" / f"{SLUG}.main-check-pending"
            seen = td / "seen-at-push"
            hook = bare / "hooks" / "pre-receive"
            hook.write_text(f"#!/bin/sh\ncat >/dev/null\n[ -s '{pending}' ] && cat '{pending}' >> '{seen}'\nexit 0\n")
            hook.chmod(0o755)
            grok = td / "bin" / "grok"
            _grok(grok, "")
            run = _run(clone, _env(td, grok))
            self.assertEqual(run.returncode, 0, run.stderr[-3000:])
            self.assertTrue(seen.is_file(), "no pending marker when the land was pushed")
            self.assertRegex(seen.read_text().splitlines()[0], r"^[0-9a-f]{32}$")
            self.assertFalse(pending.exists(), "the outcome did not clear the pending marker")
            self.assertTrue((td / "loopstate" / "integrate" / f"{SLUG}.main-check-failed").is_file())


if __name__ == "__main__":
    unittest.main()
