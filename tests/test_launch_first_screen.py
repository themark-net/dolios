"""Model-first `dolios launch` screen.

A loopback Ollama stand-in and a temp home. No model download, no server start,
no write under the real config directory.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOLIOS = ROOT / "dolios"

QWEN = "qwen3.6:35b"
CODER = "qwen3-coder:30b"
NEXT = "qwen3-coder-next"
TINY = "tiny:7b"


def _write_exe(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tags_handler(payload: bytes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] in ("/api/tags", "/v1/models", "/models", "/health"):
                body = payload
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A003
            return

    return Handler


def _receipt(*rows: tuple[str, float]) -> dict:
    return {
        "models": [
            {"name": name, "decision": {"accuracy": accuracy}}
            for name, accuracy in rows
        ]
    }


class LaunchFirstScreen(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self.home = Path(tempfile.mkdtemp(prefix="dolios-launch-screen-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.bindir = self.home / "bin"
        self.records = self.home / "records"
        self.servers: list[HTTPServer] = []
        self.install("opencode")

    def tearDown(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self.servers = []

    def install(self, name: str, body: str | None = None) -> None:
        text = body or ("#!/bin/sh\necho 'unexpected %s exec' >&2\nexit 99\n" % name)
        _write_exe(self.bindir / name, text)

    def serve(self, models: list[dict] | None) -> str:
        if models is None:
            return "127.0.0.1:1"
        payload = json.dumps({"models": models}).encode()
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _tags_handler(payload))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.servers.append(server)
        return "127.0.0.1:%d" % port

    def plant(self, receipt: dict | None = None, cards: dict[str, dict] | None = None) -> None:
        if receipt is not None:
            self.plant_at("pipelines/dogfood/local-bench-test/receipt.json", receipt)
        self.plant_cards(cards)

    def plant_at(self, rel: str, payload: dict) -> None:
        path = self.records / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    def plant_cards(self, cards: dict[str, dict] | None) -> None:
        for filename, card in (cards or {}).items():
            stage = self.records / "data" / "stages"
            stage.mkdir(parents=True, exist_ok=True)
            (stage / filename).write_text(json.dumps(card), encoding="utf-8")

    def env(self, **extra: str) -> dict[str, str]:
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["PATH"] = str(self.bindir) + os.pathsep + "/usr/bin:/bin"
        env["XDG_CONFIG_HOME"] = str(self.home / ".config")
        env["XDG_STATE_HOME"] = str(self.home / ".local" / "state")
        env["DOLIOS_ROOT"] = str(ROOT)
        env["DOLIOS_DETECT_SKIP_HOST"] = "1"
        env["DOLIOS_LAUNCH_RECORDS"] = str(self.records)
        for key in (
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "OPENAI_API_KEY",
            "XAI_API_KEY",
            "CURSOR_API_KEY",
            "XDG_CACHE_HOME",
            "DOLIOS_LAUNCH_CACHE",
            "DOLIOS_TEST_OPENAI_BASE",
            "DOLIOS_LOCAL_RUNTIME",
            "LITELLM_BASE_URL",
            "OPENCODE_CONFIG",
            "OPENCODE_CONFIG_DIR",
            "OPENCODE_CONFIG_CONTENT",
            "OLLAMA_HOST",
            "DOLIOS_LAUNCH_ISTTY",
        ):
            env.pop(key, None)
        env.update(extra)
        return env

    def launch(self, *args: str, stdin: str | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(DOLIOS), "launch", *args],
            cwd=str(ROOT),
            env=self.env(**extra),
            input=stdin,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_best_score_wins_and_a_tie_keeps_the_usual_model(self) -> None:
        self.plant(_receipt((QWEN, 0.7917), (CODER, 0.7917), (NEXT, 0.8333), (TINY, 0.50)))
        host = self.serve([
            {"name": QWEN, "size": 23_000_000_000},
            {"name": CODER},
            {"name": NEXT, "size": 51_000_000_000},
            {"name": TINY},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], QWEN)
        self.assertEqual(rec["default_tool"], "opencode")
        by_name = {row["name"]: row for row in rec["models"]}
        self.assertEqual(by_name[NEXT]["score"], 83)
        self.assertEqual(by_name[QWEN]["score"], 79)
        self.assertTrue(by_name[QWEN]["selected"])
        self.assertFalse(by_name[NEXT]["selected"])
        self.assertIn("fast, reliable", rec["why"])

        tied = self.serve([{"name": QWEN}, {"name": CODER}, {"name": TINY}])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=tied)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], QWEN)
        self.assertIn("fast, reliable", rec["why"])

    def test_variant_tag_uses_the_base_score(self) -> None:
        self.plant(_receipt((QWEN, 0.7917), (TINY, 0.40)))
        host = self.serve([{"name": "qwen3.6:35b-32k"}, {"name": TINY}])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], "qwen3.6:35b-32k")
        scored = {row["name"]: row["score"] for row in rec["models"]}
        self.assertEqual(scored["qwen3.6:35b-32k"], 79)

    def test_no_models_says_what_to_do_next(self) -> None:
        host = self.serve([])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        text = proc.stdout
        self.assertIn("no local model is installed", text)
        self.assertIn("Dolios will not download one", text)
        self.assertNotIn("Traceback", proc.stderr)

    def test_ollama_down_does_not_crash(self) -> None:
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST="127.0.0.1:1")
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        text = proc.stdout
        self.assertIn("Ollama is not running", text)
        self.assertIn("ollama serve", text)
        self.assertNotIn("Traceback", proc.stderr)

    def test_clean_screen_names_dolios_score_and_opencode(self) -> None:
        self.plant(_receipt((QWEN, 0.7917)))
        host = self.serve([{"name": QWEN}])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        text = proc.stdout
        self.assertIn("Dolios", text)
        self.assertIn(QWEN, text)
        self.assertIn("score 79", text)
        self.assertIn("OpenCode", text)
        self.assertIn("recommended", text)
        self.assertIn("dolios launch opencode --model %s" % QWEN, text)
        lowered = text.lower()
        self.assertNotIn("claude", lowered)
        self.assertNotIn("harness:", text)
        self.assertNotIn("not selectable", lowered)
        self.assertNotRegex(text, r"\$0\.0000")
        for banned in ("I0", "I1", "I2", "I3", "I4"):
            self.assertNotIn(banned, text)
        self.assertNotRegex(lowered, r"\b(lane|harness|source)\b")

    def test_non_tty_json_lists_models_and_tools(self) -> None:
        self.plant(_receipt((QWEN, 0.7917)))
        host = self.serve([{"name": QWEN}])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], QWEN)
        self.assertEqual(rec["default_tool"], "opencode")
        self.assertEqual(rec["models"][0]["score"], 79)
        self.assertIn("opencode", [row["id"] for row in rec["tools"]])
        self.assertTrue(rec["command"].startswith("dolios launch opencode --model "))

    def test_opencode_dry_run_passes_process_env_and_writes_no_config(self) -> None:
        host = self.serve([{"name": QWEN}])
        proc = self.launch(
            "opencode",
            "--model",
            QWEN,
            "--yes",
            "--dry-run",
            "--json",
            OLLAMA_HOST=host,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["harness"], "opencode")
        self.assertEqual(rec["model"], "ollama:%s" % QWEN)
        self.assertEqual(rec["argv"], ["opencode"])
        body = json.loads(rec["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(body["model"], "ollama/%s" % QWEN)
        provider = body["provider"]["ollama"]
        self.assertEqual(provider["npm"], "@ai-sdk/openai-compatible")
        self.assertTrue(provider["options"]["baseURL"].endswith("/v1"))
        self.assertEqual(provider["models"][QWEN]["name"], QWEN)
        self.assertNotIn("OPENCODE_CONFIG", rec["env"])
        self.assertFalse((self.home / ".config" / "opencode").exists())

    def test_opencode_2_uses_a_private_server_for_the_chosen_model(self) -> None:
        self.install("opencode", "#!/bin/sh\necho '  --standalone   Run with a private server'\n")
        host = self.serve([{"name": QWEN, "size": 23_000_000_000}, {"name": TINY}])
        proc = self.launch("opencode", "--dry-run", "--json", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["argv"], ["opencode", "--standalone"])
        screen = self.launch("--model", TINY, OLLAMA_HOST=host, DOLIOS_LAUNCH_ISTTY="0")
        self.assertEqual(screen.returncode, 0, screen.stderr + screen.stdout)
        command = "dolios launch opencode --model %s --yes" % TINY
        self.assertEqual(screen.stdout.splitlines()[-1], command)
        missing = self.launch("--model", "absent:1b", OLLAMA_HOST=host, DOLIOS_LAUNCH_ISTTY="0")
        self.assertEqual(missing.returncode, 2, missing.stderr + missing.stdout)

    def test_explicit_model_overrides_the_automatic_default(self) -> None:
        self.plant(_receipt((QWEN, 0.90), (TINY, 0.10)))
        host = self.serve([{"name": QWEN}, {"name": TINY}])
        proc = self.launch(
            "opencode",
            "--model",
            TINY,
            "--dry-run",
            "--json",
            OLLAMA_HOST=host,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["model"], "ollama:%s" % TINY)
        body = json.loads(rec["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(body["model"], "ollama/%s" % TINY)
        self.assertFalse((self.home / ".config" / "opencode").exists())

    def test_named_tool_without_model_uses_the_practical_default(self) -> None:
        self.plant(_receipt((QWEN, 0.7917), (NEXT, 0.8333)))
        host = self.serve([
            {"name": QWEN, "size": 23_000_000_000},
            {"name": NEXT, "size": 51_000_000_000},
        ])
        proc = self.launch("opencode", "--dry-run", "--json", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["model"], "ollama:%s" % QWEN)

    def test_named_tool_with_no_models_falls_back_to_the_usual_default(self) -> None:
        host = self.serve([])
        proc = self.launch("opencode", "--dry-run", "--json", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["model"], "ollama:%s" % QWEN)

    def test_live_opencode_receives_the_env_and_writes_no_config(self) -> None:
        stamp = self.home / "stamp.txt"
        self.install(
            "opencode",
            "#!/usr/bin/env python3\n"
            "import os\n"
            "from pathlib import Path\n"
            "Path(os.environ['STAMP']).write_text(os.environ.get('OPENCODE_CONFIG_CONTENT', ''))\n"
            "raise SystemExit(0)\n",
        )
        host = self.serve([{"name": QWEN}])
        proc = self.launch(
            "opencode",
            "--model",
            QWEN,
            "--yes",
            OLLAMA_HOST=host,
            STAMP=str(stamp),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        body = json.loads(stamp.read_text(encoding="utf-8"))
        self.assertEqual(body["model"], "ollama/%s" % QWEN)
        self.assertFalse((self.home / ".config" / "opencode").exists())

    def test_downloaded_gguf_is_listed_and_not_started(self) -> None:
        cache = self.home / "weights"
        models = cache / "models"
        models.mkdir(parents=True)
        (models / "museglimmer1530b.gguf").write_bytes(b"not-a-weight")
        (models / "foo-draft.gguf").write_bytes(b"draft")
        (models / "flora.gguf").write_bytes(b"keep")
        self.plant(
            _receipt((QWEN, 0.7917)),
            {
                "muse-glimmer-1-5-30b.json": {
                    "name": "Muse Glimmer 1.5 30B",
                    "integration_stage": "I0",
                    "evidence": "harder set 24/24 vs qwen3.6:35b 19/24",
                }
            },
        )
        host = self.serve([{"name": QWEN}])
        proc = self.launch(
            "--json",
            DOLIOS_LAUNCH_ISTTY="0",
            OLLAMA_HOST=host,
            DOLIOS_LAUNCH_CACHE=str(cache),
            DOLIOS_TEST_OPENAI_BASE="127.0.0.1:1",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], QWEN)
        by_name = {row["name"]: row for row in rec["models"]}
        gguf = by_name["museglimmer1530b"]
        self.assertFalse(gguf["can_run"])
        self.assertEqual(gguf["note"], "downloaded, not running")
        self.assertGreater(gguf["score"], by_name[QWEN]["score"])
        self.assertNotIn("foo-draft", by_name)
        self.assertIn("flora", by_name)
        self.assertIn("dolios launch opencode --model %s" % QWEN, rec["command"])

    def test_home_cache_gguf_is_listed_when_no_cache_override_is_set(self) -> None:
        slot = self.home / ".cache" / "dolios" / "llama" / "models"
        slot.mkdir(parents=True)
        (slot / "keptmodel.gguf").write_bytes(b"weight")
        host = self.serve([])
        proc = self.launch(
            DOLIOS_LAUNCH_ISTTY="0",
            OLLAMA_HOST=host,
            DOLIOS_TEST_OPENAI_BASE="127.0.0.1:1",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("keptmodel", proc.stdout)
        self.assertIn("downloaded, not running", proc.stdout)
        self.assertIn("Dolios will not start it", proc.stdout)

    def test_number_changes_model_and_letter_changes_tool(self) -> None:
        self.plant(_receipt((QWEN, 0.7917), (NEXT, 0.8333)))
        self.install("hermes")
        self.install(
            "ollama",
            "#!/usr/bin/env python3\nimport sys\nraise SystemExit(2 if sys.argv[1:2] == ['launch'] else 0)\n",
        )
        host = self.serve([{"name": NEXT}, {"name": QWEN}])
        proc = self.launch(
            "--yes",
            "--dry-run",
            "--json",
            stdin="2\nh\n\n",
            DOLIOS_LAUNCH_ISTTY="1",
            OLLAMA_HOST=host,
            DOLIOS_TEST_OPENAI_BASE="127.0.0.1:1",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout.splitlines()[-1])
        self.assertEqual(rec["harness"], "hermes")
        self.assertEqual(rec["model"], "ollama:%s" % QWEN)
        self.assertEqual(rec["argv"][0], "hermes")

    def test_selecting_a_stopped_gguf_does_not_launch(self) -> None:
        cache = self.home / "weights"
        (cache).mkdir()
        (cache / "stoppedmodel.gguf").write_bytes(b"weight")
        self.plant(_receipt((QWEN, 0.7917)))
        host = self.serve([{"name": QWEN}])
        proc = self.launch(
            "--dry-run",
            "--json",
            stdin="2\n\n",
            DOLIOS_LAUNCH_ISTTY="1",
            OLLAMA_HOST=host,
            DOLIOS_LAUNCH_CACHE=str(cache),
            DOLIOS_TEST_OPENAI_BASE="127.0.0.1:1",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        text = proc.stdout + proc.stderr
        self.assertIn("Dolios will not start it", text)
        self.assertNotIn("unexpected", proc.stderr)
        self.assertFalse(proc.stdout.strip().startswith("{"))

    def test_catalog_i3_tool_is_listed_and_claude_is_not(self) -> None:
        self.plant(
            cards={
                "gemini.json": {"name": "Gemini", "integration_stage": "I3", "uses": "local model"},
                "claude-code.json": {"name": "Claude Code", "integration_stage": "I3", "uses": "local model"},
            }
        )
        self.install("gemini")
        self.install("claude")
        host = self.serve([{"name": QWEN}])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        text = proc.stdout
        self.assertIn("Gemini", text)
        self.assertNotIn("I3", text)
        self.assertNotIn("claude", text.lower())

    def test_catalog_i0_tool_is_not_listed(self) -> None:
        self.plant(cards={"gemini.json": {"name": "Gemini", "integration_stage": "I0", "uses": "local model"}})
        self.install("gemini")
        host = self.serve([{"name": QWEN}])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertNotIn("Gemini", proc.stdout)

    def _bench(self, number: int, row: dict) -> None:
        folder = "local-bench" if number == 0 else "local-bench-%d" % number
        self.plant_at("pipelines/dogfood/%s/receipt.json" % folder, {"models": [row]})

    def test_recent_cold_load_failure_is_not_the_default(self) -> None:
        """A later cold-load timeout loses the default. A still later success can take it back.
        A success on another runtime does not clear the failure.
        """
        self._bench(0, {
            "name": "flaky",
            "verdict": "RAN",
            "speed": {"eval_tok_s": 90},
            "decision": {"accuracy": 0.95},
        })
        self._bench(3, {
            "name": "flaky",
            "verdict": "DROP",
            "reason": "cold load failed: timed out waiting for llama-server to start",
            "decision": {"accuracy": 0.95},
        })
        self.plant_at("pipelines/dogfood/local-bench-test/receipt.json", _receipt(("steady", 0.70)))
        host = self.serve([
            {"name": "flaky", "size": 8_000_000_000},
            {"name": "steady", "size": 8_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], "steady")
        self.assertIn("flaky", [row["name"] for row in rec["models"]])

        self._bench(5, {
            "name": "flaky",
            "verdict": "RAN",
            "speed": {"eval_tok_s": 88},
            "decision": {"accuracy": 0.95},
        })
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["default_model"], "flaky")

        self.plant_at("pipelines/dogfood/local-bench-4/receipt.json", {
            "ollama_defaults_prior": [{
                "name": "split",
                "verdict": "DROP",
                "outcome": "timeout",
                "reason": "cold load failed: timed out",
            }],
            "nommap_results": [{
                "name": "split",
                "verdict": "RAN",
                "decode_p50": 80,
                "accuracy": 0.99,
            }],
        })
        other = self.serve([
            {"name": "split", "size": 8_000_000_000},
            {"name": "steady", "size": 8_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=other)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], "steady")
        self.assertIn("split", [row["name"] for row in rec["models"]])

    def test_model_larger_than_about_40gb_is_not_the_default(self) -> None:
        self.plant(_receipt(("whale", 0.99), ("fit", 0.60)))
        self._bench(0, {"name": "whale", "verdict": "RAN", "speed": {"eval_tok_s": 90}})
        self._bench(1, {"name": "fit", "verdict": "RAN", "speed": {"eval_tok_s": 70}})
        host = self.serve([
            {"name": "whale", "size": 51_000_000_000},
            {"name": "fit", "size": 20_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], "fit")
        names = [row["name"] for row in rec["models"]]
        self.assertIn("whale", names)

    def test_slow_decode_is_not_the_default(self) -> None:
        self.plant(_receipt(("slug", 0.99), ("quick", 0.55)))
        self._bench(0, {"name": "slug", "verdict": "RAN", "speed": {"eval_tok_s": 18}})
        self._bench(1, {"name": "quick", "verdict": "RAN", "speed": {"eval_tok_s": 70}})
        host = self.serve([
            {"name": "slug", "size": 10_000_000_000},
            {"name": "quick", "size": 10_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["default_model"], "quick")

    def test_one_slow_run_does_not_exclude_a_usually_fast_model(self) -> None:
        """Median of run-level decode speeds. 25.2 under load stays above the cutoff when the other runs are ~95."""
        self.plant(_receipt(("contended", 0.90), ("other", 0.50)))
        self._bench(0, {"name": "contended", "verdict": "RAN", "speed": {"eval_tok_s": 95}})
        self._bench(3, {"name": "contended", "verdict": "RAN", "speed": {"eval_tok_s": 25.2}})
        self._bench(5, {"name": "contended", "verdict": "RAN", "speed": {"eval_tok_s": 96}})
        self.plant_at("pipelines/dogfood/local-bench-1/receipt.json", {
            "models": [{"name": "other", "verdict": "RAN", "speed": {"eval_tok_s": 60}, "decision": {"accuracy": 0.50}}],
        })
        host = self.serve([
            {"name": "contended", "size": 23_000_000_000},
            {"name": "other", "size": 10_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["default_model"], "contended")

    def test_missing_speed_data_does_not_exclude_a_model(self) -> None:
        self.plant(_receipt(("unmeasured", 0.91), ("measured", 0.40)))
        self._bench(0, {"name": "measured", "verdict": "RAN", "speed": {"eval_tok_s": 80}})
        host = self.serve([
            {"name": "unmeasured", "size": 12_000_000_000},
            {"name": "measured", "size": 12_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["default_model"], "unmeasured")

    def test_context_variant_uses_the_base_models_practicality(self) -> None:
        self._bench(0, {
            "name": QWEN,
            "verdict": "RAN",
            "speed": {"eval_tok_s": 18},
            "decision": {"accuracy": 0.99},
        })
        self.plant(_receipt(("modest", 0.50)))
        self._bench(1, {"name": "modest", "verdict": "RAN", "speed": {"eval_tok_s": 80}})
        host = self.serve([
            {"name": "qwen3.6:35b-32k", "size": 23_000_000_000},
            {"name": "modest", "size": 5_000_000_000},
        ])
        proc = self.launch("--json", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], "modest")
        self.assertIn("qwen3.6:35b-32k", [row["name"] for row in rec["models"]])

    def test_stopped_server_is_never_the_default(self) -> None:
        cache = self.home / "weights"
        cache.mkdir()
        (cache / "stopped-best.gguf").write_bytes(b"weight")
        self.plant(
            _receipt((QWEN, 0.50)),
            {"stopped-best.json": {
                "name": "stopped-best",
                "integration_stage": "I0",
                "evidence": "harder set 24/24 vs qwen3.6:35b 19/24",
            }},
        )
        host = self.serve([{"name": QWEN, "size": 23_000_000_000}])
        proc = self.launch(
            "--json",
            DOLIOS_LAUNCH_ISTTY="0",
            OLLAMA_HOST=host,
            DOLIOS_LAUNCH_CACHE=str(cache),
            DOLIOS_TEST_OPENAI_BASE="127.0.0.1:1",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["default_model"], QWEN)
        stopped = next(row for row in rec["models"] if row["name"] == "stopped-best")
        self.assertFalse(stopped["can_run"])
        self.assertFalse(stopped["selected"])
        self.assertGreater(stopped["score"], 50)

    def test_only_impractical_models_still_launch(self) -> None:
        self.plant(_receipt(("big-a", 0.90), ("big-b", 0.40)))
        host = self.serve([
            {"name": "big-a", "size": 51_000_000_000},
            {"name": "big-b", "size": 65_000_000_000},
        ])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("no fast, reliable", proc.stdout)
        self.assertIn("big-a", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        named = self.launch("opencode", "--dry-run", "--json", OLLAMA_HOST=host)
        self.assertEqual(named.returncode, 0, named.stderr + named.stdout)
        self.assertEqual(json.loads(named.stdout)["model"], "ollama:big-a")

    def test_compact_list_expands_with_a_or_all_and_keeps_a_hidden_choice(self) -> None:
        rows = [("whale", 0.99)] + [("fast-%d" % i, 0.90 - i * 0.05) for i in range(6)]
        self.plant(_receipt(*rows))
        tags = [{"name": "whale", "size": 51_000_000_000}]
        tags.extend({"name": "fast-%d" % i, "size": 8_000_000_000} for i in range(6))
        host = self.serve(tags)
        self.install("hermes")
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("a = show all 7 models", proc.stdout)
        self.assertIn("fast-0", proc.stdout)
        self.assertIn("fast-4", proc.stdout)
        self.assertNotIn("whale", proc.stdout)
        self.assertNotIn("fast-5", proc.stdout)
        self.assertIn("<- selected", proc.stdout)

        expanded = self.launch(stdin="a\nq\n", DOLIOS_LAUNCH_ISTTY="1", OLLAMA_HOST=host)
        self.assertEqual(expanded.returncode, 0, expanded.stderr + expanded.stdout)
        parts = [part for part in expanded.stdout.split("Dolios\n") if part.strip()]
        self.assertGreaterEqual(len(parts), 2)
        self.assertNotIn("whale", parts[0])
        self.assertIn("whale", parts[1])
        self.assertIn("OpenCode", parts[1])
        self.assertIn("recommended", parts[1])
        self.assertNotIn("unexpected", expanded.stderr)

        typed = self.launch(stdin="all\n1\nq\n", DOLIOS_LAUNCH_ISTTY="1", OLLAMA_HOST=host)
        self.assertEqual(typed.returncode, 0, typed.stderr + typed.stdout)
        parts = [part for part in typed.stdout.split("Dolios\n") if part.strip()]
        self.assertGreaterEqual(len(parts), 3)
        self.assertIn("whale", parts[1])
        chosen = parts[2]
        self.assertIn("whale", chosen)
        self.assertIn("<- selected", chosen)
        self.assertNotIn("fast-5", chosen)
        self.assertIn("a = show all 7 models", chosen)

    def test_compact_list_collapses_context_variants_into_base_models(self) -> None:
        models = [QWEN, "qwen3.6:35b-32k", "qwen3-coder:30b", "qwen3-coder:30b-32k",
                  "third", "fourth", "fifth", "sixth"]
        self.plant(_receipt(*[(name, 0.90 - i * 0.05) for i, name in enumerate(
            [QWEN, "qwen3-coder:30b", "third", "fourth", "fifth", "sixth"])]))
        host = self.serve([{"name": name, "size": 8_000_000_000} for name in models])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        section = proc.stdout.split("Local models on this machine")[1].split("Open it with")[0]
        rows = [line for line in section.splitlines() if line.strip()]
        self.assertEqual(len(rows), 6, proc.stdout)
        self.assertEqual([line.split()[1] for line in rows[:5]],
                         [QWEN, "qwen3-coder:30b", "third", "fourth", "fifth"])
        self.assertIn("a = show all 8 models", rows[5])

        full = self.launch(stdin="a\nq\n", DOLIOS_LAUNCH_ISTTY="1", OLLAMA_HOST=host)
        expanded = [part for part in full.stdout.split("Dolios\n") if part.strip()][1]
        self.assertIn("qwen3.6:35b-32k", expanded)
        self.assertIn("qwen3-coder:30b-32k", expanded)

        selected = self.launch("--model", "qwen3.6:35b-32k", DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(selected.returncode, 0, selected.stderr + selected.stdout)
        marked = [line for line in selected.stdout.splitlines() if "<- selected" in line]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0].split()[1], "qwen3.6:35b-32k")

    def test_five_models_omit_the_show_all_line(self) -> None:
        rows = [("m%d" % i, 0.5 + i / 100) for i in range(5)]
        self.plant(_receipt(*rows))
        host = self.serve([{"name": "m%d" % i, "size": 4_000_000_000} for i in range(5)])
        proc = self.launch(DOLIOS_LAUNCH_ISTTY="0", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertNotIn("show all", proc.stdout)
        for i in range(5):
            self.assertIn("m%d" % i, proc.stdout)

    def test_subscription_tools_say_they_use_their_own_model(self) -> None:
        self.plant(_receipt((QWEN, 0.79)))
        self.install("grok")
        self.install("cursor-agent")
        host = self.serve([{"name": QWEN, "size": 23_000_000_000}])
        proc = self.launch(stdin="g\nq\n", DOLIOS_LAUNCH_ISTTY="1", OLLAMA_HOST=host)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        text = proc.stdout
        self.assertIn("Grok Build   uses its own subscription model", text)
        self.assertIn("Cursor   uses its own subscription model", text)
        self.assertIn("Enter = open Grok Build. It uses its own subscription model.", text)
        self.assertNotIn("open Grok Build with %s" % QWEN, text)


if __name__ == "__main__":
    unittest.main()
