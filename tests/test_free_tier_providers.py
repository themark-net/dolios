"""Offline behavior tests for optional free-tier providers.

Failures covered: missing or exposed credentials, paid model selection,
credential echoes, quota exhaustion, and unintended hosted calls.
Recovery: local inference remains primary and hosted calls fail closed.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import traceback
import unittest
import urllib.error
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from dolioslib import free_tier_providers as free
from scripts import catalog_eval_queue as queue
from scripts import catalog_fit_triage as fit
from scripts import catalog_intake_dedupe as intake
from scripts import free_tier as cli
from tests._outside_repo_tmp import _make_outside_repo_tempdir

ROOT = Path(__file__).resolve().parents[1]
KEYS = {
    "openrouter": "test-openrouter-credential-111",
    "cohere": "test-cohere-credential-222",
    "tavily": "test-tavily-credential-333",
}


class Response(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status


def answer(slug="widget"):
    return json.dumps({
        "slug": slug, "fit": True, "overlap_with": None, "verdict": "fit",
        "reason": "local formatting tool", "confidence": 1.0,
    })


class FreeTierTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _make_outside_repo_tempdir(self, prefix="dolios-free-tier-")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.stack.enter_context(mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "PATH": os.environ.get("PATH", ""),
            "DOLIOS_OTEL": "0",
        }, clear=True))
        self.stack.enter_context(mock.patch.object(
            socket.socket, "connect", side_effect=AssertionError("network forbidden in unit tests")))
        self.calls = []
        self.overrides = {}
        self.local_down = False
        self.strata_down = False
        self.stack.enter_context(mock.patch("urllib.request.build_opener", return_value=self))
        self.root = self.tmp / "repo"
        (self.root / "data" / "stages").mkdir(parents=True)
        (self.root / "data" / "decision-gates").mkdir(parents=True)
        shutil.copy(ROOT / "data/decision-gates/catalog-fit.v0.json",
                    self.root / "data/decision-gates/catalog-fit.v0.json")
        self.card = {
            "name": "widget", "integration_stage": "I0", "uses": "format logs locally",
            "github": "https://github.com/example/widget",
        }
        (self.root / "data/stages/widget.json").write_text(json.dumps(self.card))
        self.keys_dir = self.home / ".config" / "free-tier-keys"
        self.keys_dir.mkdir(parents=True)
        self.keys_dir.chmod(0o700)
        for provider, key in KEYS.items():
            self.write_key(self.keys_dir / f"{provider}.key", key)

    def write_key(self, path, value, mode=0o600):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        path.write_text(value + "\n")
        path.chmod(mode)

    def open(self, req, timeout=None):
        url = req.full_url
        body = json.loads(req.data.decode())
        self.calls.append((url, body, dict(req.header_items()), timeout))
        if url in self.overrides:
            value = self.overrides[url]
            if isinstance(value, Exception):
                raise value
            return Response(value)
        if url == free.ENDPOINTS["openrouter"]:
            return Response({"model": "example/routed:free",
                             "choices": [{"message": {"content": answer()}}]})
        if url == free.ENDPOINTS["cohere-chat"]:
            return Response({"message": {"content": [{"type": "text", "text": answer()}]}})
        if url == free.ENDPOINTS["cohere-rerank"]:
            return Response({"results": [
                {"index": i, "relevance_score": (i + 1) / 100}
                for i in range(len(body["documents"]))
            ]})
        if url == free.ENDPOINTS["tavily"]:
            return Response({"results": [
                {"title": "First", "url": "https://example.org/one", "content": "First document"},
                {"title": "Second", "url": "https://example.org/two", "content": "Second document"},
            ], "usage": {"credits": 1}})
        if url.endswith("/api/generate"):
            if self.local_down:
                raise urllib.error.URLError("connection refused")
            return Response({"response": answer()})
        if url.endswith("/v1/chat/completions"):
            if self.strata_down:
                raise urllib.error.URLError("connection refused")
            return Response({"choices": [{"message": {"content": answer()}}]})
        raise AssertionError("unexpected URL " + url)

    def urls(self):
        return [c[0] for c in self.calls]

    def run_cli(self, fn, args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = fn(args)
        return code, out.getvalue(), err.getvalue()

    def test_credential_precedence_and_fail_closed_sources(self):
        self.assertEqual(free.load_key("cohere"), KEYS["cohere"])
        xdg = self.tmp / "xdg"
        self.write_key(xdg / "free-tier-keys/cohere.key", "xdg-key")
        os.environ["XDG_CONFIG_HOME"] = str(xdg)
        self.assertEqual(free.load_key("cohere"), "xdg-key")
        custom = self.tmp / "custom"
        self.write_key(custom / "cohere.key", "custom-key")
        os.environ["DOLIOS_FREE_TIER_KEYS_DIR"] = str(custom)
        self.assertEqual(free.load_key("cohere"), "custom-key")
        explicit = self.tmp / "explicit.key"
        self.write_key(explicit, "explicit-key")
        os.environ["COHERE_API_KEY_FILE"] = str(explicit)
        self.assertEqual(free.load_key("cohere"), "explicit-key")
        os.environ["COHERE_API_KEY"] = "env-key"
        self.assertEqual(free.load_key("cohere"), "env-key")
        del os.environ["COHERE_API_KEY"]
        explicit.unlink()
        with self.assertRaises(free.ProviderError):
            free.cohere_chat("hello")
        self.assertEqual(self.calls, [])

    def test_missing_insecure_and_invalid_keys_make_no_request(self):
        path = self.keys_dir / "tavily.key"
        path.chmod(0o644)
        with self.assertRaisesRegex(free.ProviderError, "chmod 600"):
            free.tavily_search("widget")
        path.unlink()
        with self.assertRaisesRegex(free.ProviderError, "missing"):
            free.tavily_search("widget")
        os.environ["TAVILY_API_KEY"] = "bad\r\nheader"
        with self.assertRaisesRegex(free.ProviderError, "invalid format"):
            free.tavily_search("widget")
        self.assertEqual(self.calls, [])

    def test_openrouter_rejects_paid_models_before_network(self):
        for model in ("openai/gpt-paid", "openrouter/auto", ":free", "a/b:free:online", ""):
            with self.subTest(model=model), self.assertRaises(free.ProviderError):
                free.openrouter_chat("hello", model=model)
        os.environ["DOLIOS_OPENROUTER_MODEL"] = "vendor/paid"
        with self.assertRaises(free.ProviderError):
            free.openrouter_chat("hello")
        self.assertEqual(self.calls, [])
        del os.environ["DOLIOS_OPENROUTER_MODEL"]
        result = free.openrouter_chat("hello")
        self.assertEqual(self.calls[-1][1]["model"], "openrouter/free")
        self.assertEqual(result["model"], "example/routed:free")
        free.openrouter_chat("hello", model="vendor/model:free")
        self.assertEqual(self.calls[-1][1]["model"], "vendor/model:free")
        self.assertGreater(self.calls[-1][3], 0)

    def test_credentials_are_redacted_from_requests_results_and_errors(self):
        url = free.ENDPOINTS["openrouter"]
        self.overrides[url] = {
            "model": "example/routed:free",
            "choices": [{"message": {"content": "echo " + " ".join(KEYS.values())}}],
        }
        result = free.openrouter_chat("public " + " ".join(KEYS.values()))
        sent = json.dumps(self.calls[-1][1])
        for key in KEYS.values():
            self.assertNotIn(key, sent)
            self.assertNotIn(key, json.dumps(result))
        self.assertEqual(self.calls[-1][2]["Authorization"], "Bearer " + KEYS["openrouter"])

        secret = KEYS["openrouter"]
        failures = [
            urllib.error.HTTPError(url, 401, secret, {}, io.BytesIO(secret.encode())),
            urllib.error.HTTPError(url, 429, secret, {}, io.BytesIO(secret.encode())),
            urllib.error.URLError(secret),
            TimeoutError(secret),
            ValueError(secret),
            secret.encode(),
            {"error": {"message": secret}},
        ]
        for failure in failures:
            with self.subTest(kind=type(failure).__name__):
                self.overrides[url] = failure
                try:
                    free.openrouter_chat("hello")
                except free.ProviderError as exc:
                    rendered = "".join(traceback.format_exception(exc))
                    self.assertNotIn(secret, rendered)
                    self.assertIsNone(exc.__context__)
                else:
                    self.fail("expected provider failure")

    def test_redirects_are_refused(self):
        handler = free._NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://example.org"))

    def test_quota_rate_limit_and_corrupt_ledger_fail_closed(self):
        with mock.patch.dict(free.LIMITS, {"tavily": ("month", 2, 100)}):
            free.tavily_search("one")
            free.tavily_search("two")
            with self.assertRaisesRegex(free.ProviderError, "quota exhausted"):
                free.tavily_search("three")
        self.assertEqual(len(self.calls), 2)
        with mock.patch.dict(free.LIMITS, {"cohere": ("month", 1000, 1)}):
            free.cohere_chat("one")
            with self.assertRaisesRegex(free.ProviderError, "rate limit"):
                free.cohere_chat("two")
        free.usage_path().write_text("broken")
        with self.assertRaisesRegex(free.ProviderError, "usage ledger"):
            free.openrouter_chat("hello")
        self.assertEqual(len(self.calls), 3)

    def test_local_only_profile_blocks_all_hosted_calls(self):
        os.environ["DEPLOY_PROFILE"] = "local-only"
        for call in (
            lambda: free.openrouter_chat("hello"),
            lambda: free.cohere_chat("hello"),
            lambda: free.cohere_rerank("q", ["doc"]),
            lambda: free.tavily_search("q"),
        ):
            with self.assertRaisesRegex(free.ProviderError, "local-only"):
                call()
        self.assertEqual(self.calls, [])

    def test_local_first_chain(self):
        self.assertEqual(free.local_first("hello", allow_free_fallback=True)["provider"], "ollama")
        self.assertEqual(len(self.calls), 1)
        self.local_down = True
        with self.assertRaisesRegex(free.ProviderError, "not enabled"):
            free.local_first("hello")
        os.environ["DOLIOS_STRATA_URL"] = "http://127.0.0.1:8080"
        os.environ["DOLIOS_STRATA_MODEL"] = "local-strata"
        self.assertEqual(free.local_first("hello", allow_free_fallback=True)["provider"], "strata")
        self.strata_down = True
        result = free.local_first("hello", allow_free_fallback=True)
        self.assertEqual(result["provider"], "openrouter")
        self.assertEqual(len(result["fallback_from"]), 2)

    def triage_patches(self):
        stack = ExitStack()
        stack.enter_context(mock.patch.object(fit, "cloud_selected", return_value=False))
        stack.enter_context(mock.patch.object(fit, "default_model", return_value="local-model"))
        stack.enter_context(mock.patch.object(fit, "operator_set_model", return_value=False))
        stack.enter_context(mock.patch.object(fit, "model_installed", return_value=True))
        return stack

    def test_triage_uses_local_then_opt_in_fallback(self):
        with self.triage_patches():
            local = mock.Mock(return_value=answer())
            with mock.patch.object(fit, "call_model", local):
                _, rec = fit.triage("widget", root=self.root, free_tier_fallback=True)
                self.assertEqual(rec["model"], "local-model")
                self.assertEqual(self.calls, [])
            with mock.patch.object(fit, "call_model", side_effect=fit.FitBroken("ollama unreachable")):
                with self.assertRaises(fit.FitBroken):
                    fit.triage("widget", root=self.root)
                self.assertEqual(self.calls, [])
                code, out, err = self.run_cli(fit.main, [
                    "--root", str(self.root), "triage", "widget", "--free-tier-fallback",
                ])
                self.assertIn(code, (0, 3), err)
                rec = json.loads(out)
                self.assertEqual(rec["model"], "openrouter:example/routed:free")
                self.assertEqual(rec["fallback_from"], "local-model")
                self.assertEqual(rec["verdict"], "fit")

    def test_triage_does_not_fallback_on_invalid_local_answer_or_cloud_choice(self):
        with self.triage_patches():
            with mock.patch.object(fit, "call_model", return_value="not json"):
                _, rec = fit.triage("widget", root=self.root, free_tier_fallback=True)
                self.assertFalse(rec["fit"])
            with mock.patch.object(fit, "cloud_selected", return_value=True), \
                 mock.patch.object(fit, "call_model", side_effect=fit.FitBroken("cost gate")):
                with self.assertRaises(fit.FitBroken):
                    fit.triage("widget", root=self.root, free_tier_fallback=True)
        self.assertEqual(self.calls, [])

    def test_triage_second_opinion_and_web_context_are_advisory(self):
        with self.triage_patches():
            code, out, err = self.run_cli(fit.main, [
                "--root", str(self.root), "triage", "widget",
                "--second-opinion", "cohere", "--web-context",
            ])
            self.assertIn(code, (0, 3), err)
            self.assertTrue(json.loads(out)["advisory"])
            self.assertEqual(self.urls(), [
                free.ENDPOINTS["tavily"], free.ENDPOINTS["cohere-chat"],
            ])
            prompt = self.calls[-1][1]["messages"][0]["content"]
            self.assertIn("First document", prompt)
            self.assertIn("upstream-untrusted", prompt)
            self.assertFalse((self.root / "eval/catalog-fit/widget.json").exists())
            with self.assertRaises(fit.FitBroken):
                fit.triage("widget", root=self.root, second_opinion="openrouter", write=True)
            with self.assertRaises(fit.FitBroken):
                fit.triage("widget", root=self.root, mock={"widget": answer()},
                           free_tier_fallback=True)

    def test_intake_search_preserves_offline_default_and_evidence(self):
        local = self.tmp / "private-parent" / "localwidget"
        local.mkdir(parents=True)
        code, out, _ = self.run_cli(intake.main, [str(local), "--root", str(self.root)])
        self.assertEqual((code, out.strip()), (0, "new localwidget"))
        self.assertEqual(self.calls, [])
        code, out, err = self.run_cli(intake.main, [
            str(local), "--root", str(self.root), "--web-search", "--rerank", "--write-card",
        ])
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "new localwidget")
        research = json.loads(err)["research"]
        self.assertEqual(research["results"][0]["title"], "Second")
        self.assertNotIn(str(self.tmp), json.dumps([c[1] for c in self.calls]))
        search = self.calls[0][1]
        self.assertEqual(search["search_depth"], "basic")
        self.assertFalse(search["auto_parameters"])
        card = json.loads((self.root / "data/stages/localwidget.json").read_text())
        self.assertEqual(card["evidence"], [])
        self.assertEqual(card["tier_ceiling"], "I0")

    def test_intake_search_failure_does_not_write_card(self):
        (self.keys_dir / "tavily.key").unlink()
        code, _, err = self.run_cli(intake.main, [
            "newtool", "--root", str(self.root), "--web-search", "--write-card",
        ])
        self.assertEqual(code, 1)
        self.assertIn("missing", err)
        self.assertFalse((self.root / "data/stages/newtool.json").exists())

    def test_eval_queue_advisory_modes_do_not_rewrite_queue(self):
        second = dict(self.card, name="ztool", uses="search documentation")
        (self.root / "data/stages/ztool.json").write_text(json.dumps(second))
        exclusions = self.tmp / "exclusions.tsv"
        exclusions.write_text("slug\treason\n")
        outpath = self.tmp / "queue.tsv"
        outpath.write_text("keep\n")
        base = [
            "--stages", str(self.root / "data/stages"),
            "--exclusions", str(exclusions),
            "--catalog-fit", str(self.root / "eval/catalog-fit"),
            "--out", str(outpath),
        ]
        code, out, err = self.run_cli(queue.main, base + ["--rerank", "documentation"])
        self.assertEqual(code, 0, err)
        self.assertEqual([r["slug"] for r in json.loads(out)["results"]], ["ztool", "widget"])
        code, out, err = self.run_cli(queue.main, base + ["--web-search", "widget"])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)["results"]), 2)
        self.assertEqual(outpath.read_text(), "keep\n")
        code, _, _ = self.run_cli(queue.main, base)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.calls), 2)

    def test_malformed_provider_results_fail_closed(self):
        self.overrides[free.ENDPOINTS["cohere-rerank"]] = {
            "results": [{"index": 9, "relevance_score": 0.5}],
        }
        with self.assertRaises(free.ProviderError):
            free.cohere_rerank("q", ["doc"])
        self.overrides[free.ENDPOINTS["tavily"]] = {"unexpected": []}
        with self.assertRaises(free.ProviderError):
            free.tavily_search("q")
        self.overrides[free.ENDPOINTS["openrouter"]] = {"choices": []}
        with self.assertRaises(free.ProviderError):
            free.openrouter_chat("hello")

    def test_status_is_offline_and_health_reports_partial_failure(self):
        code, out, err = self.run_cli(cli.main, ["status"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls, [])
        (self.keys_dir / "cohere.key").unlink()
        code, out, err = self.run_cli(cli.main, ["health"])
        self.assertEqual(code, 1)
        result = json.loads(out)
        self.assertTrue(result["openrouter"]["ok"])
        self.assertFalse(result["cohere"]["ok"])
        self.assertTrue(result["tavily"]["ok"])
        for key in KEYS.values():
            self.assertNotIn(key, out + err)


if __name__ == "__main__":
    unittest.main()


class _SeqResponse(Response):
    pass


class DogfoodFixTest(FreeTierTest):
    """Dogfood fixes: OpenRouter empty answers, Cohere fallback, anchored search."""

    EMPTY = {"model": "reasoning/model:free",
             "choices": [{"finish_reason": "length", "message": {"content": None, "reasoning": "thinking"}}]}

    def sequence(self, url, responses):
        queue_ = list(responses)
        original = self.open

        def fake(req, timeout=None):
            if req.full_url == url and queue_:
                body = json.loads(req.data.decode())
                self.calls.append((url, body, dict(req.header_items()), timeout))
                value = queue_.pop(0)
                if isinstance(value, Exception):
                    raise value
                return Response(value)
            return original(req, timeout)

        self.stack.enter_context(mock.patch.object(self, "open", side_effect=fake))

    def count(self, endpoint):
        return self.urls().count(free.ENDPOINTS[endpoint])

    def test_openrouter_sends_reasoning_controls_and_floor_tokens(self):
        free.openrouter_chat("hello", max_tokens=100)
        body = self.calls[-1][1]
        self.assertEqual(body["reasoning"], {"effort": "none", "exclude": True})
        self.assertGreaterEqual(body["max_tokens"], 512)
        self.assertEqual(body["model"], "openrouter/free")

    def test_openrouter_empty_content_retries_once_and_counts_quota(self):
        self.sequence(free.ENDPOINTS["openrouter"], [self.EMPTY])
        result = free.openrouter_chat("hello")
        self.assertEqual(result["text"], answer())
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(self.count("openrouter"), 2)
        ledger = json.loads(free.usage_path().read_text())
        self.assertEqual(ledger["openrouter"]["count"], 2)

    def test_openrouter_content_parts_are_joined(self):
        self.overrides[free.ENDPOINTS["openrouter"]] = {
            "choices": [{"message": {"content": [{"type": "text", "text": "par"}, {"type": "text", "text": "ts"}]}}]}
        self.assertEqual(free.openrouter_chat("hello")["text"], "parts")
        self.assertEqual(self.count("openrouter"), 1)

    def test_openrouter_retry_is_bounded(self):
        self.overrides[free.ENDPOINTS["openrouter"]] = self.EMPTY
        with self.assertRaisesRegex(free.ProviderError, "no text"):
            free.openrouter_chat("hello")
        self.assertEqual(self.count("openrouter"), 2)

    def test_openrouter_never_retries_auth_or_rate_errors(self):
        for code in (401, 402, 403, 429):
            with self.subTest(code=code):
                self.calls.clear()
                self.overrides[free.ENDPOINTS["openrouter"]] = urllib.error.HTTPError(
                    free.ENDPOINTS["openrouter"], code, "no", {}, None)
                with self.assertRaisesRegex(free.ProviderError, f"HTTP {code}"):
                    free.openrouter_chat("hello")
                self.assertEqual(self.count("openrouter"), 1)

    def test_openrouter_paid_model_is_rejected_without_retry(self):
        with self.assertRaises(free.ProviderError):
            free.openrouter_chat("hello", model="vendor/paid")
        self.assertEqual(self.calls, [])

    def test_local_first_falls_back_to_cohere_after_bounded_openrouter_retry(self):
        self.local_down = True
        self.overrides[free.ENDPOINTS["openrouter"]] = self.EMPTY
        result = free.local_first("hello", allow_free_fallback=True)
        self.assertEqual(result["provider"], "cohere")
        self.assertEqual(result["model"], free.COHERE_CHAT_MODEL)
        self.assertEqual(self.count("openrouter"), 2)
        self.assertEqual(self.count("cohere-chat"), 1)
        self.assertIn("openrouter: response has no text", result["fallback_from"])

    def test_local_first_fails_closed_when_cohere_unconfigured(self):
        self.local_down = True
        (self.keys_dir / "cohere.key").unlink()
        self.overrides[free.ENDPOINTS["openrouter"]] = self.EMPTY
        with self.assertRaisesRegex(free.ProviderError, "openrouter: response has no text"):
            free.local_first("hello", allow_free_fallback=True)
        self.assertEqual(self.count("openrouter"), 2)
        self.assertEqual(self.count("cohere-chat"), 0)

    def test_local_first_fails_closed_when_cohere_also_fails(self):
        self.local_down = True
        self.overrides[free.ENDPOINTS["openrouter"]] = self.EMPTY
        self.overrides[free.ENDPOINTS["cohere-chat"]] = {"message": {"content": []}}
        with self.assertRaisesRegex(free.ProviderError, "openrouter: response has no text; cohere"):
            free.local_first("hello", allow_free_fallback=True)

    def test_no_hosted_call_without_opt_in_even_when_cohere_configured(self):
        self.local_down = True
        with self.assertRaisesRegex(free.ProviderError, "not enabled"):
            free.local_first("hello")
        self.assertEqual(self.count("openrouter"), 0)
        self.assertEqual(self.count("cohere-chat"), 0)

    def test_local_only_profile_does_not_reach_cohere_fallback(self):
        self.local_down = True
        os.environ["DEPLOY_PROFILE"] = "local-only"
        with self.assertRaisesRegex(free.ProviderError, "local-only"):
            free.local_first("hello", allow_free_fallback=True)
        self.assertEqual(self.count("cohere-chat"), 0)

    def test_triage_fallback_records_cohere_answer(self):
        self.overrides[free.ENDPOINTS["openrouter"]] = self.EMPTY
        with self.triage_patches(), \
             mock.patch.object(fit, "call_model", side_effect=fit.FitBroken("ollama unreachable")):
            code, rec = fit.triage("widget", root=self.root, free_tier_fallback=True)
        self.assertIn(code, (0, 3))
        self.assertEqual(rec["model"], "cohere:" + free.COHERE_CHAT_MODEL)
        self.assertEqual(rec["fallback_from"], "local-model; openrouter failed")

    def test_triage_fallback_fails_closed_without_cohere(self):
        (self.keys_dir / "cohere.key").unlink()
        self.overrides[free.ENDPOINTS["openrouter"]] = self.EMPTY
        with self.triage_patches(), \
             mock.patch.object(fit, "call_model", side_effect=fit.FitBroken("ollama unreachable")):
            with self.assertRaisesRegex(fit.FitBroken, "no text"):
                fit.triage("widget", root=self.root, free_tier_fallback=True)

    def test_anchored_search_queries(self):
        self.assertEqual(free.anchored_search_query("Conifer", "https://www.conifer.build"),
                         "Conifer conifer.build documentation")
        self.assertEqual(free.anchored_search_query("", "https://www.conifer.build"),
                         "conifer.build documentation")
        self.assertEqual(free.anchored_search_query("Widget", "https://github.com/Example/Widget.git"),
                         "Widget github.com/Example/Widget documentation")
        self.assertEqual(free.anchored_search_query("https://github.com/example/widget"),
                         "github.com/example/widget documentation")
        self.assertEqual(free.anchored_search_query("conifer"), "conifer documentation")
        self.assertEqual(free.anchored_search_query("conifer", "not a url"), "conifer documentation")

    def test_intake_url_search_uses_host_not_slug(self):
        code, _, err = self.run_cli(intake.main, [
            "https://www.conifer.build", "--root", str(self.root), "--web-search", "--rerank",
        ])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls[0][1]["query"], "conifer.build documentation")
        research = json.loads(err)["research"]
        self.assertEqual(research["provider"], "tavily")
        self.assertEqual(research["reranked_by"], "cohere")
        self.assertEqual(research["query"], "conifer.build documentation")

    def test_intake_without_rerank_has_no_rerank_marker(self):
        code, _, err = self.run_cli(intake.main, ["widget", "--root", str(self.root), "--web-search"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("reranked_by", json.loads(err)["research"])

    def test_triage_and_eval_queue_anchor_on_card_source(self):
        card = {"name": "Conifer", "integration_stage": "I0", "uses": "hosted gateway",
                "source": "https://www.conifer.build"}
        (self.root / "data/stages/conifer.json").write_text(json.dumps(card))
        with self.triage_patches():
            code, out, err = self.run_cli(fit.main, [
                "--root", str(self.root), "triage", "conifer", "--web-context", "--second-opinion", "cohere",
            ])
        self.assertIn(code, (0, 3), err)
        tavily = [c for c in self.calls if c[0] == free.ENDPOINTS["tavily"]]
        self.assertEqual(tavily[0][1]["query"], "Conifer conifer.build documentation")
        self.calls.clear()
        code, out, err = self.run_cli(queue.main, [
            "--stages", str(self.root / "data/stages"), "--web-search", "conifer"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls[0][1]["query"], "Conifer conifer.build documentation")
        self.assertEqual(json.loads(out)["query"], "Conifer conifer.build documentation")
        self.calls.clear()
        code, out, err = self.run_cli(queue.main, [
            "--stages", str(self.root / "data/stages"), "--web-search", "widget"])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls[0][1]["query"], "widget github.com/example/widget documentation")


class ReviewFollowupTest(FreeTierTest):
    """Review follow-up: URL credentials never reach hosted search; retry polish."""

    CRED = "https://user:secretpw@example.com/tool"
    GH_CRED = "https://user:secretpw@github.com/org/repo"

    def assert_clean(self, text):
        self.assertNotIn("secretpw", text)
        self.assertNotIn("user:", text)
        self.assertNotIn("user%3A", text)

    def tavily_queries(self):
        return [c[1]["query"] for c in self.calls if c[0] == free.ENDPOINTS["tavily"]]

    def test_strip_url_userinfo(self):
        self.assertEqual(free.strip_url_userinfo(self.CRED), "https://example.com/tool")
        self.assertEqual(free.strip_url_userinfo("http://token@github.com/org/repo"),
                         "http://github.com/org/repo")
        self.assertEqual(free.strip_url_userinfo("see " + self.CRED + " and https://ok.example/x"),
                         "see https://example.com/tool and https://ok.example/x")
        self.assertEqual(free.strip_url_userinfo("plain name"), "plain name")
        self.assertEqual(free.strip_url_userinfo(None), "")

    def test_intake_credentialed_url_search_never_leaks(self):
        for source in ("https://user:secretpw@example.com/some/path", self.GH_CRED,
                       "http://token-secretpw@github.com/org/repo"):
            with self.subTest(source=source):
                self.calls.clear()
                code, out, err = self.run_cli(intake.main, [
                    source, "--root", str(self.root), "--web-search", "--rerank"])
                self.assertEqual(code, 0, err)
                queries = self.tavily_queries()
                self.assertEqual(len(queries), 1)
                self.assertNotIn("secretpw", queries[0])
                self.assertNotIn("token", queries[0])
                # stderr carries the search JSON; stdout is the local dedupe line.
                self.assert_clean(err)
                self.assert_clean(json.dumps([c[1] for c in self.calls]))
        self.assertIn("example.com", free.anchored_search_query(
            "", "https://user:secretpw@example.com/some/path"))

    def test_triage_and_eval_queue_credentialed_cards_never_leak(self):
        cards = {
            "credtool": {"name": self.CRED, "source": self.CRED},
            "credname": {"name": self.GH_CRED, "uses": "x"},
            "credsource": {"name": "Cred Source", "source": self.GH_CRED},
        }
        for slug, extra in cards.items():
            (self.root / "data/stages" / (slug + ".json")).write_text(
                json.dumps({"integration_stage": "I0", **extra}))
            with self.subTest(slug=slug, cmd="triage"), self.triage_patches():
                self.calls.clear()
                code, out, err = self.run_cli(fit.main, [
                    "--root", str(self.root), "triage", slug, "--web-context",
                    "--second-opinion", "cohere"])
                self.assertIn(code, (0, 3), err)
                queries = self.tavily_queries()
                self.assertEqual(len(queries), 1)
                self.assert_clean(queries[0])
                self.assert_clean(out + err)
                tavily_bodies = [c[1] for c in self.calls if c[0] == free.ENDPOINTS["tavily"]]
                self.assert_clean(json.dumps(tavily_bodies))
            with self.subTest(slug=slug, cmd="queue"):
                self.calls.clear()
                code, out, err = self.run_cli(queue.main, [
                    "--stages", str(self.root / "data/stages"), "--web-search", slug])
                self.assertEqual(code, 0, err)
                queries = self.tavily_queries()
                self.assertEqual(len(queries), 1)
                self.assert_clean(queries[0])
                self.assert_clean(out + err)
                self.assert_clean(json.dumps([c[1] for c in self.calls]))

    def test_long_name_keeps_anchor(self):
        query = free.anchored_search_query("n" * 600, "https://www.conifer.build")
        self.assertLessEqual(len(query), 400)
        self.assertTrue(query.endswith("conifer.build documentation"), query)

    def test_provider_error_with_status_is_retried_once(self):
        self.assertTrue(free._openrouter_retryable("openrouter: provider returned an error (HTTP 200)"))

    def test_choice_level_auth_errors_are_not_retried(self):
        for code in (401, 402, 403, 429):
            with self.subTest(code=code):
                self.calls.clear()
                self.overrides[free.ENDPOINTS["openrouter"]] = {
                    "choices": [{"error": {"code": code, "message": "no"}}]}
                with self.assertRaisesRegex(free.ProviderError, f"HTTP {code}"):
                    free.openrouter_chat("hello")
                self.assertEqual(self.urls().count(free.ENDPOINTS["openrouter"]), 1)
        self.calls.clear()
        self.overrides[free.ENDPOINTS["openrouter"]] = {
            "choices": [{"error": {"code": 502, "message": "upstream"}}]}
        with self.assertRaises(free.ProviderError):
            free.openrouter_chat("hello")
        self.assertEqual(self.urls().count(free.ENDPOINTS["openrouter"]), 2)

    def test_rerank_model_is_recorded(self):
        code, _, err = self.run_cli(intake.main, [
            "https://www.conifer.build", "--root", str(self.root), "--web-search", "--rerank"])
        self.assertEqual(code, 0, err)
        research = json.loads(err)["research"]
        self.assertEqual(research["reranked_by"], "cohere")
        self.assertEqual(research["rerank_model"], free.COHERE_RERANK_MODEL)

    def loop_log(self, **env):
        text = (ROOT / "scripts" / "catalog_loop.sh").read_text()
        start = text.index("catalog_fit_pending() {")
        end = text.index("\n}\n", start) + 3
        fn = text[start:end]
        stub = self.tmp / "stub-bin"
        stub.mkdir(exist_ok=True)
        base = {"PATH": str(stub) + ":" + os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(self.home)}
        proc = __import__("subprocess").run(
            ["bash", "-c", fn + "\ncatalog_fit_pending"],
            env={**base, **env}, capture_output=True, text=True, timeout=30, cwd=self.tmp)
        lines = [l for l in proc.stderr.splitlines() if "free_tier_fallback=" in l]
        return lines

    def test_loop_logs_free_tier_fallback_state(self):
        self.assertEqual(self.loop_log(), ["catalog-fit: free_tier_fallback=off"])
        self.assertEqual(self.loop_log(DOLIOS_FREE_TIER_FALLBACK="1"),
                         ["catalog-fit: free_tier_fallback=on"])
        self.assertEqual(self.loop_log(DOLIOS_FREE_TIER_FALLBACK=" 1 "),
                         ["catalog-fit: free_tier_fallback=on"])
        self.assertEqual(self.loop_log(DOLIOS_FREE_TIER_FALLBACK="1 0"),
                         ["catalog-fit: free_tier_fallback=off"])
        self.assertEqual(self.loop_log(DOLIOS_FREE_TIER_FALLBACK="1", DEPLOY_PROFILE="local-only"),
                         ["catalog-fit: free_tier_fallback=off (local-only)"])


class EmbeddedErrorRetryTest(DogfoodFixTest):
    """Top-level OpenRouter errors inside HTTP 200 keep their code for retry decisions."""

    def openrouter_calls(self):
        return self.urls().count(free.ENDPOINTS["openrouter"])

    def test_embedded_auth_payment_and_rate_codes_are_not_retried(self):
        cases = [{"code": c, "message": "secret-echo"} for c in (400, 401, 402, 403, 404, 429)]
        cases += [{"code": str(c), "message": "secret-echo"} for c in (400, 401, 402, 403, 404, 429)]
        cases += ["429"]
        for error in cases:
            with self.subTest(error=error):
                self.calls.clear()
                self.overrides[free.ENDPOINTS["openrouter"]] = {"error": error}
                with self.assertRaises(free.ProviderError) as caught:
                    free.openrouter_chat("hello")
                self.assertNotIn("secret-echo", str(caught.exception))
                self.assertEqual(self.openrouter_calls(), 1)

    def test_embedded_transient_errors_retry_once_then_succeed(self):
        for error in ({"code": 502, "message": "upstream"}, {"code": "503"},
                      {"message": "temporary upstream failure"}, "temporary upstream failure"):
            with self.subTest(error=error):
                self.calls.clear()
                self.sequence(free.ENDPOINTS["openrouter"], [{"error": error}])
                result = free.openrouter_chat("hello")
                self.assertEqual(result["text"], answer())
                self.assertEqual(self.openrouter_calls(), 2)

    def test_embedded_transient_error_retry_is_bounded(self):
        self.overrides[free.ENDPOINTS["openrouter"]] = {"error": {"code": 502}}
        with self.assertRaisesRegex(free.ProviderError, "code 502"):
            free.openrouter_chat("hello")
        self.assertEqual(self.openrouter_calls(), 2)


class GateHardeningTest(unittest.TestCase):
    """Embedded error codes and URL credential stripping edge cases.

    Fail: a Unicode digit or a very long digit string in an embedded error code
    raises ValueError, or credentials in a word-glued or scheme-relative URL
    survive strip_url_userinfo.
    """

    def test_embedded_error_code_unicode_and_huge_digit_strings_return_none(self):
        for code in ("\u00b2", "\u2460", "\u0664\u0662\u0669", "4\u00b29", "9" * 5000, "1" * 7):
            with self.subTest(code=code[:12]):
                self.assertIsNone(free._embedded_error_code({"code": code}))
                self.assertIsNone(free._embedded_error_code(code))

    def test_embedded_error_code_keeps_ascii_codes(self):
        self.assertEqual(free._embedded_error_code({"code": "429"}), 429)
        self.assertEqual(free._embedded_error_code({"code": " 502 "}), 502)
        self.assertEqual(free._embedded_error_code(429), 429)
        self.assertIsNone(free._embedded_error_code({"code": True}))

    def test_strip_url_userinfo_word_glued_and_scheme_relative(self):
        cases = {
            "Toolhttps://user:pw@example.com/x": "Toolhttps://example.com/x",
            "see ToolHTTP://user:pw@example.com/x": "see ToolHTTP://example.com/x",
            "//user:pw@example.com/x": "//example.com/x",
            "see //user:pw@example.com/x now": "see //example.com/x now",
            "(//token@example.com/x)": "(//example.com/x)",
            "https://user:pw@example.com/x": "https://example.com/x",
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                got = free.strip_url_userinfo(text)
                self.assertEqual(got, want)
                self.assertNotIn("pw@", got)

    def test_strip_url_userinfo_leaves_plain_emails_and_prose(self):
        for text in (
            "alice@example.com",
            "mail alice@example.com or bob@example.org",
            "https://example.com/path@not-userinfo",
            "a//b@example.com",
        ):
            with self.subTest(text=text):
                self.assertEqual(free.strip_url_userinfo(text), text)
