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


if __name__ == "__main__":
    unittest.main()
