"""Difficulty-aware frontier/local routing and single-turn local review guards (themark-net/dolios#2).

Fail on the old code: there is no routing policy, so build-lane routes every
difficulty to the same local model and no review-call guard exists.
Recover: easy is local-first and escalates to frontier after 2 failed local
tries (or an uncleared local review reject) only when the operator enabled
cloud; medium and hard go straight to frontier only when cloud is enabled;
without cloud every difficulty stays local; hybrid arm B is never the default;
the guarded review command runs with a throwaway GROK_HOME that has no MCP
servers and caps the local review model's output at 1500 tokens.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import _model_choice_isolation as iso  # noqa: E402

SOURCE_CONFIG = """# operator config (fixture)
[mcp_servers.codebase-memory]
command = "codebase-memory-mcp"

[mcp_servers.write-guard]
command = "write-guard"

[model.qwen36]
model = "qwen3.6:35b-32k"
base_url = "http://127.0.0.1:11434/v1"
context_window = 32768

[model.qwen3coder]
model = "qwen3-coder:30b-32k"
base_url = "http://127.0.0.1:11434/v1"
max_completion_tokens = 8192

[privacy]
privacy_banner_acked = "x"
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._iso = iso.begin()
        self.tmp = Path(tempfile.mkdtemp(prefix="split-route-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ.pop("DEPLOY_PROFILE", None)

    def tearDown(self) -> None:
        iso.end(*self._iso)

    def cloud_on(self) -> None:
        os.environ["DOLIOS_MODEL_BUILD_LANE"] = "cloud:grok-4.7"

    def cli(self, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
        env = iso.subprocess_env() if hasattr(iso, "subprocess_env") else dict(os.environ)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, "-m", "dolioslib.split_route", *args],
            cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
        )


class RoutingTests(Base):
    def test_easy_local_first_then_escalate_after_two_failures(self) -> None:
        from dolioslib import split_route as sr

        self.cloud_on()
        self.assertEqual(sr.route("easy", local_failures=0)["backend"], "local")
        self.assertEqual(sr.route("easy", local_failures=1)["backend"], "local")
        d = sr.route("easy", local_failures=2)
        self.assertEqual((d["backend"], d["arm"], d["model"]), ("frontier", "A", "grok-4.7"))
        self.assertEqual(sr.route("easy", local_failures=3)["backend"], "frontier")

    def test_easy_escalates_on_uncleared_review_reject(self) -> None:
        from dolioslib import split_route as sr

        self.cloud_on()
        self.assertEqual(sr.route("easy", local_failures=0, review_uncleared=True)["backend"], "frontier")

    def test_medium_and_hard_go_straight_to_frontier_with_cloud(self) -> None:
        from dolioslib import split_route as sr

        self.cloud_on()
        for level in ("medium", "hard"):
            d = sr.route(level)
            self.assertEqual((d["backend"], d["arm"]), ("frontier", "A"), level)

    def test_no_cloud_keeps_local_for_every_difficulty(self) -> None:
        from dolioslib import split_route as sr

        os.environ.pop("DOLIOS_MODEL_BUILD_LANE", None)
        for level in ("easy", "medium", "hard"):
            for fails in (0, 1, 2, 5):
                d = sr.route(level, local_failures=fails, review_uncleared=True)
                self.assertEqual(d["backend"], "local", (level, fails))
                self.assertFalse(d["cloud_enabled"])

    def test_local_only_profile_keeps_local(self) -> None:
        from dolioslib import split_route as sr

        self.cloud_on()
        os.environ["DEPLOY_PROFILE"] = "local-only"
        self.assertEqual(sr.route("hard")["backend"], "local")

    def test_hybrid_arm_b_never_default(self) -> None:
        from dolioslib import split_route as sr

        cfg = json.loads((REPO / "config" / "model-choice.json").read_text(encoding="utf-8"))
        routing = cfg["build_routing"]
        self.assertIs(routing["default_arm_hybrid_b"], False)
        self.assertEqual(routing["local_tries_before_escalate"], 2)
        self.assertEqual(routing["easy"], "local-first")
        self.assertEqual((routing["medium"], routing["hard"]), ("frontier", "frontier"))
        for cloud in (False, True):
            if cloud:
                self.cloud_on()
            for level in ("easy", "medium", "hard"):
                for fails in (0, 1, 2):
                    self.assertNotEqual(sr.route(level, local_failures=fails)["arm"], "B")
        # committed task defaults stay local
        for task in cfg["tasks"].values():
            self.assertEqual(task["backend"], "local")

    def test_committed_cloud_default_is_not_cloud_enabled(self) -> None:
        from dolioslib import split_route as sr

        root = self.tmp / "root"
        (root / "config").mkdir(parents=True)
        (root / "config" / "model-choice.json").write_text(json.dumps({
            "schema": "model-choice.v1",
            "tasks": {"build-lane": {"backend": "cloud", "model": "grok-4.7"}},
        }), encoding="utf-8")
        os.environ.pop("DOLIOS_MODEL_BUILD_LANE", None)
        self.assertEqual(sr.route("hard", root=root)["backend"], "local")

    def test_hybrid_in_config_falls_back_to_default(self) -> None:
        from dolioslib import split_route as sr

        root = self.tmp / "root2"
        (root / "config").mkdir(parents=True)
        (root / "config" / "model-choice.json").write_text(json.dumps({
            "build_routing": {"medium": "hybrid", "hard": "B"},
        }), encoding="utf-8")
        self.assertEqual(sr.policy(root)["medium"], "frontier")
        self.assertEqual(sr.policy(root)["hard"], "frontier")

    def test_cli_route(self) -> None:
        p = self.cli("route", "--difficulty", "easy", "--local-failures", "2", "--json",
                     env_extra={"DOLIOS_MODEL_BUILD_LANE": "cloud:grok-4.7"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["backend"], "frontier")
        p = self.cli("route", "--difficulty", "hard", "--json", env_extra={"DOLIOS_MODEL_BUILD_LANE": ""})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["backend"], "local")
        p = self.cli("route", "--difficulty", "weird")
        self.assertEqual(p.returncode, 2)


class ReviewGuardTests(Base):
    def test_throwaway_home_has_no_mcp_and_caps_output(self) -> None:
        from dolioslib import split_route as sr

        src = self.tmp / "src-home"
        src.mkdir()
        (src / "config.toml").write_text(SOURCE_CONFIG, encoding="utf-8")
        before = (src / "config.toml").read_bytes()
        home = sr.prepare_review_home(self.tmp / "review-home", source=src)
        text = (home / "config.toml").read_text(encoding="utf-8")
        data = tomllib.loads(text)
        self.assertNotIn("mcp_servers", data)
        self.assertNotIn("privacy", data)
        self.assertEqual(data["model"]["qwen36"]["model"], "qwen3.6:35b-32k")
        self.assertEqual(data["model"]["qwen36"]["max_completion_tokens"], 1500)
        self.assertEqual(data["model"]["qwen36"]["context_window"], 32768)
        self.assertEqual(data["model"]["qwen3coder"]["max_completion_tokens"], 8192)
        self.assertEqual((src / "config.toml").read_bytes(), before)

    def test_missing_source_still_caps_review_model(self) -> None:
        from dolioslib import split_route as sr

        home = sr.prepare_review_home(self.tmp / "rh2", source=self.tmp / "nope")
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["model"]["qwen36"]["max_completion_tokens"], 1500)

    def test_review_env_and_argv(self) -> None:
        from dolioslib import split_route as sr

        env = sr.review_env(self.tmp / "h", base={"GROK_CONFIG": "{}", "GROK_CONFIG_PATH": "x", "PATH": "/bin"})
        self.assertEqual(env["GROK_HOME"], str(self.tmp / "h"))
        self.assertNotIn("GROK_CONFIG", env)
        self.assertNotIn("GROK_CONFIG_PATH", env)
        for key in sr.MCP_OFF_ENV:
            self.assertEqual(env[key], "0")
        argv = sr.review_argv("p.txt")
        self.assertEqual(argv[argv.index("-m") + 1], "qwen36")
        self.assertIn("--prompt-file", argv)
        self.assertEqual(argv[argv.index("--disallowed-tools") + 1], "search_tool,use_tool")

    def test_cli_review_cmd(self) -> None:
        src = self.tmp / "src-home"
        src.mkdir()
        (src / "config.toml").write_text(SOURCE_CONFIG, encoding="utf-8")
        home = self.tmp / "cli-home"
        p = self.cli("review-cmd", "--prompt-file", "review.txt", "--home", str(home),
                     env_extra={"GROK_HOME": str(src)})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["env"]["GROK_HOME"], str(home))
        self.assertEqual(out["max_output_tokens"], 1500)
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        self.assertNotIn("mcp_servers", data)
        self.assertEqual(data["model"]["qwen36"]["max_completion_tokens"], 1500)

    def test_committed_guard_config(self) -> None:
        cfg = json.loads((REPO / "config" / "model-choice.json").read_text(encoding="utf-8"))
        guard = cfg["local_review_guard"]
        self.assertIs(guard["disable_mcp"], True)
        self.assertEqual(guard["max_output_tokens"], 1500)


@unittest.skipUnless(shutil.which("grok"), "grok CLI not installed")
class LiveGrokInspectTests(Base):
    def test_grok_sees_no_mcp_servers_in_review_home(self) -> None:
        from dolioslib import split_route as sr

        src = self.tmp / "src-home"
        src.mkdir()
        (src / "config.toml").write_text(SOURCE_CONFIG, encoding="utf-8")
        base = dict(os.environ)
        base["GROK_HOME"] = str(src)
        seen = subprocess.run(["grok", "inspect", "--json"], env=base, cwd=self.tmp,
                              capture_output=True, text=True, timeout=60)
        names = [s.get("name") for s in json.loads(seen.stdout).get("mcpServers", [])]
        if "codebase-memory" not in names:
            self.skipTest("grok does not load the fixture MCP server")
        home = sr.prepare_review_home(self.tmp / "rh", source=src)
        got = subprocess.run(["grok", "inspect", "--json"], env=sr.review_env(home), cwd=self.tmp,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(got.stdout).get("mcpServers", []), [])


class BuildLaneTests(Base):
    def lane(self, *args: str, cloud: bool = False) -> subprocess.CompletedProcess:
        env = iso.subprocess_env()
        env.pop("DOLIOS_MODEL_BUILD_LANE", None)
        if cloud:
            env["DOLIOS_MODEL_BUILD_LANE"] = "cloud:grok-4.7"
        prompt = self.tmp / "prompt.txt"
        prompt.write_text("noop\n", encoding="utf-8")
        return subprocess.run(
            ["bash", str(REPO / "scripts" / "build_lane.sh"), "--wt", str(REPO), "--prompt", str(prompt), *args],
            cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
        )

    def test_route_only_reports_decision(self) -> None:
        p = self.lane("--route-only", "--difficulty", "hard", cloud=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["backend"], "frontier")
        p = self.lane("--route-only", "--difficulty", "hard")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["backend"], "local")

    def test_local_route_does_not_start_frontier_cage(self) -> None:
        for args, cloud in ((("--difficulty", "easy"), True), (("--difficulty", "hard"), False),
                            (("--difficulty", "easy", "--local-failures", "1"), True)):
            p = self.lane(*args, cloud=cloud)
            self.assertEqual(p.returncode, 7, (args, p.stderr))
            self.assertIn("route local", p.stderr)

    def test_bad_difficulty_refused(self) -> None:
        p = self.lane("--route-only", "--difficulty", "bogus")
        self.assertEqual(p.returncode, 2)
        p = self.lane("--route-only")
        self.assertEqual(p.returncode, 2)


# --- themark-net/dolios#3 follow-ups ------------------------------------------

HARD_TOML = """# operator config
[mcp_servers.codebase-memory]
command = "codebase-memory-mcp"

[model]
inline1 = { model = "inline-model", context_window = 4096 }

[model.qwen36]
model = "qwen3.6:35b-32k"
max_completion_tokens = 8192
system = \"\"\"
You are a reviewer.
[mcp_servers.injected]
command = "evil"
\"\"\"
lit = '''
[mcp_servers.literal]
'''

[privacy]
privacy_banner_acked = "x"
"""


def _repo_copy_with_guard(tmp: Path, name: str, **guard) -> Path:
    root = tmp / name
    (root / "config").mkdir(parents=True)
    cfg = json.loads((REPO / "config" / "model-choice.json").read_text(encoding="utf-8"))
    cfg["local_review_guard"].update(guard)
    (root / "config" / "model-choice.json").write_text(json.dumps(cfg), encoding="utf-8")
    return root


class Issue3GuardTests(Base):
    def source(self, text: str = SOURCE_CONFIG) -> Path:
        src = self.tmp / "src-home"
        src.mkdir(exist_ok=True)
        (src / "config.toml").write_text(text, encoding="utf-8")
        return src

    def test_review_cmd_home_refuses_source_grok_home_without_write(self) -> None:
        src = self.source()
        before = (src / "config.toml").read_bytes()
        mtime = (src / "config.toml").stat().st_mtime_ns
        link = self.tmp / "link-to-src"
        link.symlink_to(src)
        for home in (str(src), str(link), str(src) + "/"):
            p = self.cli("review-cmd", "--prompt-file", "review.txt", "--home", home,
                         env_extra={"GROK_HOME": str(src)})
            self.assertEqual(p.returncode, 2, (home, p.stdout, p.stderr))
            self.assertIn("nothing written", p.stderr)
        self.assertEqual((src / "config.toml").read_bytes(), before)
        self.assertEqual((src / "config.toml").stat().st_mtime_ns, mtime)

    def test_review_cmd_home_refuses_operator_default_grok_home(self) -> None:
        fake_user_home = self.tmp / "user"
        grok_home = fake_user_home / ".grok"
        grok_home.mkdir(parents=True)
        (grok_home / "config.toml").write_text(SOURCE_CONFIG, encoding="utf-8")
        before = (grok_home / "config.toml").read_bytes()
        other = self.source()
        p = self.cli("review-cmd", "--prompt-file", "review.txt", "--home", str(grok_home),
                     env_extra={"HOME": str(fake_user_home), "GROK_HOME": str(other)})
        self.assertEqual(p.returncode, 2, (p.stdout, p.stderr))
        self.assertEqual((grok_home / "config.toml").read_bytes(), before)

    def test_multiline_strings_and_inline_model_table_preserved(self) -> None:
        from dolioslib import split_route as sr

        src = self.source(HARD_TOML)
        home = sr.prepare_review_home(self.tmp / "rh-hard", source=src)
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        self.assertNotIn("mcp_servers", data)
        self.assertNotIn("privacy", data)
        self.assertEqual(data["model"]["inline1"]["model"], "inline-model")
        self.assertEqual(data["model"]["inline1"]["context_window"], 4096)
        q = data["model"]["qwen36"]
        self.assertIn("[mcp_servers.injected]", q["system"])
        self.assertIn("[mcp_servers.literal]", q["lit"])
        self.assertEqual(q["max_completion_tokens"], 1500)

    def test_disable_mcp_config_true_and_false(self) -> None:
        from dolioslib import split_route as sr

        self.assertIs(sr.review_guard()["disable_mcp"], True)
        src = self.source()
        off = _repo_copy_with_guard(self.tmp, "guard-off", disable_mcp=False)
        self.assertIs(sr.review_guard(off)["disable_mcp"], False)
        home = sr.prepare_review_home(self.tmp / "rh-mcp", source=src, root=off)
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        self.assertIn("mcp_servers", data)
        env = sr.review_env(home, base={"PATH": "/bin"}, disable_mcp=False)
        for key in sr.MCP_OFF_ENV:
            self.assertNotIn(key, env)
        self.assertNotIn("--disallowed-tools", sr.review_argv("p.txt", root=off))
        on = _repo_copy_with_guard(self.tmp, "guard-on", disable_mcp=True)
        home2 = sr.prepare_review_home(self.tmp / "rh-nomcp", source=src, root=on)
        self.assertNotIn("mcp_servers", tomllib.loads((home2 / "config.toml").read_text(encoding="utf-8")))
        self.assertIn("--disallowed-tools", sr.review_argv("p.txt", root=on))

    def test_max_turns_one_and_cap_clamp(self) -> None:
        from dolioslib import split_route as sr

        argv = sr.review_argv("p.txt")
        self.assertEqual(argv[argv.index("--max-turns") + 1], "1")
        src = self.source()
        home = sr.prepare_review_home(self.tmp / "rh-cap", source=src)
        data = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["model"]["qwen36"]["max_completion_tokens"], 1500)  # replaced 8192
        big = _repo_copy_with_guard(self.tmp, "guard-big", max_output_tokens=9000)
        self.assertEqual(sr.review_guard(big)["max_output_tokens"], 1500)
        home2 = sr.prepare_review_home(self.tmp / "rh-cap2", source=src, root=big)
        data2 = tomllib.loads((home2 / "config.toml").read_text(encoding="utf-8"))
        self.assertLessEqual(data2["model"]["qwen36"]["max_completion_tokens"], 1500)

    def test_default_temp_home_lifecycle(self) -> None:
        p = self.cli("review-cmd", "--prompt-file", "review.txt", env_extra={"GROK_HOME": str(self.source())})
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        home = Path(out["env"]["GROK_HOME"])
        self.addCleanup(shutil.rmtree, home, True)
        self.assertTrue((home / "config.toml").is_file())
        self.assertEqual(out["cleanup"][-1], str(home))
        c = self.cli("review-cleanup", str(home))
        self.assertEqual(c.returncode, 0, c.stderr)
        self.assertFalse(home.exists())
        other = self.source()
        c = self.cli("review-cleanup", str(other))
        self.assertEqual(c.returncode, 2)
        self.assertTrue((other / "config.toml").is_file())

    def test_review_exec_cleans_temp_home_and_local_review_script(self) -> None:
        fake_tmp = self.tmp / "tmpdir"
        fake_tmp.mkdir()
        bindir = self.tmp / "bin"
        bindir.mkdir()
        fake = bindir / "grok"
        fake.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$GROK_HOME" > "$FAKE_GROK_HOME_SEEN"\n'
            'printf "%s\\n" "$@" > "$FAKE_GROK_ARGV_SEEN"\n'
            'test -f "$GROK_HOME/config.toml" || exit 9\n'
            "echo '{\"text\": \"ok\"}'\n",
            encoding="utf-8",
        )
        fake.chmod(0o755)
        prompt = self.tmp / "review.txt"
        prompt.write_text("review this\n", encoding="utf-8")
        env_extra = {
            "TMPDIR": str(fake_tmp),
            "GROK_HOME": str(self.source()),
            "FAKE_GROK_HOME_SEEN": str(self.tmp / "home-seen"),
            "FAKE_GROK_ARGV_SEEN": str(self.tmp / "argv-seen"),
        }
        for cmd in (
            [sys.executable, "-m", "dolioslib.split_route", "review-cmd", "--exec",
             "--prompt-file", str(prompt), "--grok", str(fake)],
            ["bash", str(REPO / "scripts" / "local_review.sh"), "--prompt-file", str(prompt), "--grok", str(fake)],
        ):
            env = iso.subprocess_env()
            env.update(env_extra)
            p = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, (cmd, p.stdout, p.stderr))
            self.assertIn("ok", p.stdout)
            seen = Path((self.tmp / "home-seen").read_text(encoding="utf-8").strip())
            self.assertFalse(seen.exists(), "temp home leaked: %s" % seen)
            argv = (self.tmp / "argv-seen").read_text(encoding="utf-8").split()
            self.assertEqual(argv[argv.index("--max-turns") + 1], "1")
        self.assertEqual(list(fake_tmp.glob("dolios-review-home-*")), [])

    def test_stale_default_homes_swept(self) -> None:
        from dolioslib import split_route as sr

        fake_tmp = self.tmp / "tmpdir2"
        fake_tmp.mkdir()
        old = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = str(fake_tmp)
        tempfile.tempdir = None
        try:
            stale = sr.new_review_home()
            fresh = sr.new_review_home()
            past = stale.stat().st_mtime - sr.STALE_REVIEW_HOME_S - 60
            os.utime(stale, (past, past))
            sr.sweep_stale_review_homes()
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())
        finally:
            if old is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old
            tempfile.tempdir = None


class Issue3LaneTests(Base):
    def test_value_flags_missing_argument_exit_2(self) -> None:
        for flag in ("--difficulty", "--wt", "--prompt", "--log", "--max-turns", "--timeout", "--local-failures"):
            p = subprocess.run(["bash", str(REPO / "scripts" / "build_lane.sh"), flag],
                               cwd=REPO, env=iso.subprocess_env(), capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 2, (flag, p.stderr))
            self.assertIn("needs a value", p.stderr)
            self.assertNotIn("unbound variable", p.stderr)

    def split(self, *args: str, cloud: bool = False):
        stub = self.tmp / "local-build-stub"
        record = self.tmp / "local-build-args"
        stub.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$@\" > " + json.dumps(str(record)) + "\necho local-build-stub-ran\nexit 0\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        env = iso.subprocess_env()
        env.pop("DOLIOS_MODEL_BUILD_LANE", None)
        if cloud:
            env["DOLIOS_MODEL_BUILD_LANE"] = "cloud:grok-4.7"
        env["DOLIOS_SPLIT_LOCAL_BUILD"] = str(stub)
        prompt = self.tmp / "prompt.txt"
        prompt.write_text("do a small thing\n", encoding="utf-8")
        p = subprocess.run(
            ["bash", str(REPO / "scripts" / "build_split.sh"), "--wt", str(REPO), "--prompt", str(prompt), *args],
            cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
        )
        return p, record

    def test_exit_7_runs_local_build_arm_end_to_end(self) -> None:
        for args, cloud in ((("--difficulty", "easy"), True), (("--difficulty", "hard"), False)):
            p, record = self.split(*args, cloud=cloud)
            self.assertEqual(p.returncode, 0, (args, p.stdout, p.stderr))
            self.assertIn("local-build-stub-ran", p.stdout)
            got = record.read_text(encoding="utf-8").splitlines()
            self.assertEqual(got[0], "--repo")
            self.assertEqual(got[2], "--prompt-file")

    def test_split_route_only_does_not_run_local_arm(self) -> None:
        p, record = self.split("--route-only", "--difficulty", "easy")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(record.exists())
        p = subprocess.run(["bash", str(REPO / "scripts" / "build_split.sh"), "--wt"],
                           cwd=REPO, env=iso.subprocess_env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2)


class OpencodeFlagDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="oc-flags-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def fake(self, name: str, body: str) -> str:
        path = self.tmp / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def test_binary_listing_pure_gets_pure(self) -> None:
        from dolioslib import opencode_flags as of

        b = self.fake("oc-new", 'if [ "$1" = "--help" ]; then echo "SUBCOMMANDS"; echo "  run"; exit 0; fi\n'
                      'echo "  --pure   pure mode"\necho "  --model, -m"\necho "  --variant"\n')
        argv = of.opencode_run_argv(b, "m", "none", "p")
        self.assertEqual(argv, [b, "run", "--pure", "--model", "ollama/m", "--variant", "none", "p"])

    def test_binary_without_pure_drops_pure_and_variant(self) -> None:
        from dolioslib import opencode_flags as of

        b = self.fake("oc-old", 'if [ "$1" = "--help" ]; then echo "SUBCOMMANDS"; echo "  run"; exit 0; fi\n'
                      'echo "  --model, -m string   Model to use in the format provider/model#variant"\n')
        argv = of.opencode_run_argv(b, "m", "none", "p")
        self.assertNotIn("--pure", argv)
        self.assertNotIn("--variant", argv)
        self.assertEqual(argv, [b, "run", "--model", "ollama/m", "p"])
        self.assertIn("ollama/m#high", of.opencode_run_argv(b, "m", "high", "p"))

    def test_stub_that_answers_top_level_help_keeps_flags_without_running(self) -> None:
        from dolioslib import opencode_flags as of

        marker = self.tmp / "ran"
        b = self.fake("oc-stub", 'if [ "$1" = "--help" ]; then echo "usage: opencode run --pure --model --variant"; exit 0; fi\n'
                      'touch "MARKER"\n')
        Path(b).write_text(Path(b).read_text().replace("MARKER", str(marker)))
        argv = of.opencode_run_argv(b, "m", "none", "p")
        self.assertIn("--pure", argv)
        self.assertIn("--variant", argv)
        self.assertFalse(marker.exists())

    def test_commands_header_cli_reads_variant_from_run_help(self) -> None:
        """B1: opencode 1.18.x top-level --help says "Commands:" and lists --pure,
        while --variant appears only under run --help."""
        from dolioslib import opencode_flags as of

        b = self.fake("oc-118",
                      'if [ "$1" = "--help" ]; then\n'
                      '  echo "Commands:"\n'
                      '  echo "  opencode run [message..]     run opencode with a message"\n'
                      '  echo "      --pure          run without external plugins"\n'
                      "  exit 0\nfi\n"
                      'if [ "$1" = "run" ] && [ "$2" = "--help" ]; then\n'
                      '  echo "opencode run [message..]"\n'
                      '  echo "Options:"\n'
                      '  echo "      --pure          run without external plugins"\n'
                      '  echo "      --variant       model variant"\n'
                      "  exit 0\nfi\n"
                      "exit 3\n")
        argv = of.opencode_run_argv(b, "m", "none", "p")
        self.assertIn("--pure", argv)
        self.assertIn("--variant", argv)
        self.assertEqual(argv[argv.index("--variant") + 1], "none")
        self.assertIn("--variant", of.opencode_run_argv(b, "m", "high", "p"))

    @unittest.skipUnless(shutil.which("opencode"), "opencode not installed")
    def test_installed_opencode_argv_matches_its_help(self) -> None:
        from dolioslib import opencode_flags as of

        b = shutil.which("opencode")
        text = of.run_help_text(b)
        argv = of.opencode_run_argv(b, "m", "none", "p")
        self.assertEqual("--pure" in argv, "--pure" in text)


if __name__ == "__main__":
    unittest.main()
