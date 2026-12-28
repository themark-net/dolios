"""Intake dedupe: same source, same line. A duplicate does not write a second card.

--write-card records evidence the source actually has. That list is what
catalog_apply_verdict.py needs to allow I1. A source with no facts stays
I0, and an I1 proposal is refused. Apply is not changed here.
"""
from __future__ import annotations

import json
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from tests._ledger import assert_only_ledger

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "catalog_intake_dedupe.py"
APPLY = ROOT / "scripts" / "catalog_apply_verdict.py"


def run(root, source, write=False):
    cmd = ["python3", str(SCRIPT), source, "--root", str(root)]
    if write:
        cmd.append("--write-card")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def catalog_root(tmp):
    root = Path(tmp) / "catalog"
    (root / "data" / "stages").mkdir(parents=True)
    return root


def card_path(root, slug):
    return root / "data" / "stages" / f"{slug}.json"


def load_card(root, slug):
    return json.loads(card_path(root, slug).read_text(encoding="utf-8"))


def write_verdict(path, stage):
    path.write_text(
        json.dumps(
            {
                "metric": "intake_evidence",
                "threshold": 1,
                "value_gate": "pass",
                "modularity_gate": "pass",
                "proposed_stage": stage,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def apply(card, verdict):
    return subprocess.run(
        ["python3", str(APPLY), "--card", str(card), "--verdict", str(verdict)],
        capture_output=True,
        text=True,
        timeout=30,
    )


def git(path, *args, hooks):
    return subprocess.run(
        ["git", "-c", f"core.hooksPath={hooks}", "-C", str(path), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


class IntakeDedupeTest(unittest.TestCase):
    def test_same_source_is_new_once_then_a_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data" / "stages").mkdir(parents=True)
            first = run(root, "https://github.com/Example/Widget.git", write=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout.strip(), "new widget")
            card = load_card(root, "widget")
            self.assertEqual(card["integration_stage"], "I0")
            self.assertEqual(card["tier_ceiling"], "I1")
            self.assertEqual(card["github"], "https://github.com/example/widget")
            self.assertIn("https://github.com/example/widget", card["evidence"])
            self.assertNotIn("license", card)
            self.assertNotIn("pin", card)
            written = card_path(root, "widget").read_bytes()
            again = run(root, "Example/Widget", write=True)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(again.stdout.strip(), "duplicate widget data/stages/widget.json")
            self.assertEqual(card_path(root, "widget").read_bytes(), written)
            entries = root / "sources" / "entries"
            entries.mkdir(parents=True)
            (entries / "090-other-tool.md").write_text(
                "see https://github.com/acme/other-tool\n", encoding="utf-8"
            )
            posted = run(root, "https://github.com/acme/other-tool")
            self.assertEqual(posted.returncode, 0, posted.stderr)
            self.assertTrue(posted.stdout.startswith("duplicate other-tool "), posted.stdout)
            self.assertFalse((root / "data" / "stages" / "other-tool.json").exists())
            fresh = run(root, "Brand New Tool", write=True)
            self.assertEqual(fresh.stdout.strip(), "new brand-new-tool")
            bare = load_card(root, "brand-new-tool")
            self.assertEqual(bare["evidence"], [])
            self.assertEqual(bare["tier_ceiling"], "I0")
            self.assertEqual(bare["integration_stage"], "I0")
            repeat = run(root, "Brand New Tool")
            self.assertEqual(repeat.stdout.strip(), "duplicate brand-new-tool data/stages/brand-new-tool.json")
            self.assertEqual(run(root, "Brand New Tool").stdout, repeat.stdout)

    def test_empty_source_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = catalog_root(tmp)
            proc = run(root, "   ", write=True)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "empty slug\n")
            self.assertEqual(list((root / "data" / "stages").glob("*.json")), [])

    def test_repo_url_evidence_clamps_an_i2_proposal_to_i1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = catalog_root(tmp)
            source = "https://github.com/example/widget/commit/0123456789abcdef"
            proc = run(root, source, write=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "new widget")
            path = card_path(root, "widget")
            card = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(card["integration_stage"], "I0")
            self.assertEqual(card["tier_ceiling"], "I1")
            self.assertEqual(card["github"], "https://github.com/example/widget")
            self.assertEqual(card["pin"], "0123456789abcdef")
            self.assertIn("https://github.com/example/widget", card["evidence"])
            self.assertIn("pin:0123456789abcdef", card["evidence"])
            verdict = Path(tmp) / "VERDICT.json"
            write_verdict(verdict, "I2")
            clamped = apply(path, verdict)
            self.assertEqual(clamped.returncode, 0, clamped.stderr)
            self.assertIn("clamped I2 -> I1", clamped.stdout)
            self.assertIn("PROMOTE I1", clamped.stdout)
            promoted = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(promoted["integration_stage"], "I1")
            self.assertEqual(promoted["evidence"], card["evidence"])
            write_verdict(verdict, "I1")
            stayed = apply(path, verdict)
            self.assertEqual(stayed.returncode, 0, stayed.stderr)
            self.assertIn("STAY I1", stayed.stdout)
            stayed_card = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stayed_card["integration_stage"], "I1")
            self.assertEqual(stayed_card["tier_ceiling"], "I1")
            self.assertEqual(stayed_card["evidence"], card["evidence"])

    def test_name_without_facts_cannot_reach_i1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = catalog_root(tmp)
            proc = run(root, "Brand New Tool", write=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            path = card_path(root, "brand-new-tool")
            before = path.read_bytes()
            verdict = Path(tmp) / "VERDICT.json"
            write_verdict(verdict, "I1")
            refused = apply(path, verdict)
            self.assertEqual(refused.returncode, 1, refused.stdout)
            self.assertIn("above-ceiling", refused.stderr)
            self.assertIn("no evidence listed", refused.stderr)
            assert_only_ledger(self, path, before)

    def test_local_fixture_records_license_pin_and_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = catalog_root(tmp)
            hooks = tmp_path / "hooks"
            hooks.mkdir()
            fixture = tmp_path / "widget"
            fixture.mkdir()
            (fixture / "README.md").write_text(
                "[![badge](https://example.invalid/b.svg)](https://example.invalid)\n"
                "\n"
                "# Widget sorts files\n"
                "\n"
                "More text that must not be copied.\n",
                encoding="utf-8",
            )
            (fixture / "LICENSE").write_text(
                "MIT License\n\nCopyright (c) 2026 Example\n\n"
                "Permission is hereby granted, free of charge, to any person.\n",
                encoding="utf-8",
            )
            self.assertEqual(git(fixture, "init", hooks=hooks).returncode, 0)
            self.assertEqual(git(fixture, "add", "README.md", "LICENSE", hooks=hooks).returncode, 0)
            committed = git(
                fixture,
                "-c",
                "user.email=intake@example.com",
                "-c",
                "user.name=intake",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-m",
                "init",
                hooks=hooks,
            )
            self.assertEqual(committed.returncode, 0, committed.stderr)
            remote = git(fixture, "remote", "add", "origin", "https://github.com/Example/Widget.git", hooks=hooks)
            self.assertEqual(remote.returncode, 0, remote.stderr)
            sha = git(fixture, "rev-parse", "HEAD", hooks=hooks).stdout.strip()
            self.assertEqual(len(sha), 40)
            proc = run(root, str(fixture), write=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "new widget")
            card = load_card(root, "widget")
            self.assertEqual(card["integration_stage"], "I0")
            self.assertEqual(card["tier_ceiling"], "I1")
            self.assertEqual(card["uses"], "")
            self.assertEqual(card["github"], "https://github.com/example/widget")
            self.assertEqual(card["license"], "MIT")
            self.assertEqual(card["pin"], sha)
            self.assertEqual(
                card["evidence"],
                [
                    "https://github.com/example/widget",
                    "license:MIT",
                    f"pin:{sha}",
                    "readme: Widget sorts files",
                ],
            )
            self.assertNotIn("More text", json.dumps(card))
            verdict = Path(tmp) / "VERDICT.json"
            write_verdict(verdict, "I1")
            allowed = apply(card_path(root, "widget"), verdict)
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertEqual(load_card(root, "widget")["integration_stage"], "I1")

    def test_local_checkout_with_same_github_is_a_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = catalog_root(tmp)
            first = run(root, "https://github.com/example/widget", write=True)
            self.assertEqual(first.stdout.strip(), "new widget")
            written = card_path(root, "widget").read_bytes()
            hooks = tmp_path / "hooks"
            hooks.mkdir()
            fixture = tmp_path / "othername"
            fixture.mkdir()
            (fixture / "README.md").write_text("# Other checkout\n", encoding="utf-8")
            self.assertEqual(git(fixture, "init", hooks=hooks).returncode, 0)
            self.assertEqual(git(fixture, "add", "README.md", hooks=hooks).returncode, 0)
            committed = git(
                fixture,
                "-c",
                "user.email=intake@example.com",
                "-c",
                "user.name=intake",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-m",
                "init",
                hooks=hooks,
            )
            self.assertEqual(committed.returncode, 0, committed.stderr)
            remote = git(fixture, "remote", "add", "origin", "git@github.com:Example/Widget.git", hooks=hooks)
            self.assertEqual(remote.returncode, 0, remote.stderr)
            proc = run(root, str(fixture), write=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "duplicate widget data/stages/widget.json")
            self.assertFalse(card_path(root, "othername").exists())
            self.assertEqual(card_path(root, "widget").read_bytes(), written)

    def test_parent_git_and_unknown_license_do_not_invent_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = catalog_root(tmp)
            hooks = tmp_path / "hooks"
            hooks.mkdir()
            parent = tmp_path / "parent"
            parent.mkdir()
            (parent / "README.md").write_text("# Parent only\n", encoding="utf-8")
            self.assertEqual(git(parent, "init", hooks=hooks).returncode, 0)
            self.assertEqual(git(parent, "add", "README.md", hooks=hooks).returncode, 0)
            committed = git(
                parent,
                "-c",
                "user.email=intake@example.com",
                "-c",
                "user.name=intake",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-m",
                "parent",
                hooks=hooks,
            )
            self.assertEqual(committed.returncode, 0, committed.stderr)
            parent_sha = git(parent, "rev-parse", "HEAD", hooks=hooks).stdout.strip()
            child = parent / "childtool"
            child.mkdir()
            (child / "README.md").write_text("# Child claim\n", encoding="utf-8")
            (child / "LICENSE").write_text("All rights reserved by Example Corp.\n", encoding="utf-8")
            proc = run(root, str(child), write=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "new childtool")
            card = load_card(root, "childtool")
            self.assertEqual(card["evidence"], ["readme: Child claim"])
            self.assertNotIn("license", card)
            self.assertNotIn("pin", card)
            self.assertNotIn(parent_sha, json.dumps(card))
            self.assertEqual(card["tier_ceiling"], "I1")
            self.assertEqual(card["integration_stage"], "I0")
            verdict = Path(tmp) / "VERDICT.json"
            write_verdict(verdict, "I1")
            allowed = apply(card_path(root, "childtool"), verdict)
            self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_broken_git_and_unreadable_license_still_keep_the_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = catalog_root(tmp)
            fixture = tmp_path / "brokentool"
            fixture.mkdir()
            (fixture / ".git").write_text("not a git dir\n", encoding="utf-8")
            (fixture / "README.md").write_text("# Broken tree still claims\n", encoding="utf-8")
            license_path = fixture / "LICENSE"
            license_path.write_text("MIT\n", encoding="utf-8")
            license_path.chmod(0)
            try:
                proc = run(root, str(fixture), write=True)
            finally:
                license_path.chmod(0o644)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "new brokentool")
            card = load_card(root, "brokentool")
            self.assertEqual(card["evidence"], ["readme: Broken tree still claims"])
            self.assertNotIn("license", card)
            self.assertNotIn("pin", card)
            self.assertEqual(card["tier_ceiling"], "I1")
            verdict = Path(tmp) / "VERDICT.json"
            write_verdict(verdict, "I1")
            allowed = apply(card_path(root, "brokentool"), verdict)
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertEqual(load_card(root, "brokentool")["integration_stage"], "I1")

    def test_empty_directory_stays_i0(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = catalog_root(tmp)
            fixture = tmp_path / "emptytool"
            fixture.mkdir()
            proc = run(root, str(fixture), write=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "new emptytool")
            path = card_path(root, "emptytool")
            before = path.read_bytes()
            card = json.loads(before.decode("utf-8"))
            self.assertEqual(card["evidence"], [])
            self.assertEqual(card["tier_ceiling"], "I0")
            verdict = Path(tmp) / "VERDICT.json"
            write_verdict(verdict, "I1")
            refused = apply(path, verdict)
            self.assertEqual(refused.returncode, 1, refused.stdout)
            self.assertIn("no evidence listed", refused.stderr)
            assert_only_ledger(self, path, before)

    def test_entry_without_a_card_gets_its_card_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = catalog_root(tmp)
            entries = root / "sources" / "entries"
            entries.mkdir(parents=True)
            sha = "a" * 40
            (entries / "201-widget.md").write_text(
                "### Entry 201: Widget Kit: does widgets\n\n"
                f"- **URL**: https://github.com/acme/widget-kit (MIT). Checked at commit `{sha}` (2026-11-09).\n",
                encoding="utf-8",
            )
            plain = run(root, "acme/widget-kit")
            self.assertEqual(plain.stdout.strip(), "duplicate widget-kit sources/entries/201-widget.md")
            self.assertFalse(card_path(root, "widget-kit").exists())
            first = run(root, "acme/widget-kit", write=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout.strip(), "card widget-kit sources/entries/201-widget.md")
            card = load_card(root, "widget-kit")
            self.assertEqual(card["name"], "Widget Kit")
            self.assertEqual(card["integration_stage"], "I0")
            self.assertEqual(card["tier_ceiling"], "I1")
            self.assertEqual(card["license"], "MIT")
            self.assertEqual(card["pin"], sha)
            self.assertIn("entry:sources/entries/201-widget.md", card["evidence"])
            before = card_path(root, "widget-kit").read_bytes()
            second = run(root, "acme/widget-kit", write=True)
            self.assertEqual(second.stdout.strip(), "duplicate widget-kit data/stages/widget-kit.json")
            assert_only_ledger(self, card_path(root, "widget-kit"), before)

    def test_entry_without_a_title_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = catalog_root(tmp)
            entries = root / "sources" / "entries"
            entries.mkdir(parents=True)
            (entries / "202-odd.md").write_text("see https://github.com/acme/odd\n", encoding="utf-8")
            out = run(root, "acme/odd", write=True)
            self.assertEqual(out.stdout.strip(), "duplicate odd sources/entries/202-odd.md")
            self.assertEqual(list((root / "data" / "stages").glob("*.json")), [])


class HostedUrlDedupeTest(unittest.TestCase):
    """Hosted-site URLs recorded in a card's source must be found as duplicates."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="dolios-intake-url-")
        self.addCleanup(self._tmp.cleanup)
        self.root = catalog_root(self._tmp.name)
        card_path(self.root, "conifer").write_text(json.dumps({
            "name": "Conifer", "integration_stage": "I0",
            "source": "https://www.conifer.build",
            "evidence": ["site:https://www.conifer.build"],
        }), encoding="utf-8")
        card_path(self.root, "docs-tool").write_text(json.dumps({
            "name": "Docs Tool", "integration_stage": "I0",
            "source": "https://example.org/docs/tool/",
        }), encoding="utf-8")

    def line(self, source):
        out = run(self.root, source)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_exact_hosted_url_is_a_duplicate(self):
        self.assertEqual(self.line("https://www.conifer.build"), "duplicate conifer data/stages/conifer.json")

    def test_www_scheme_slash_port_and_fragment_are_normalized(self):
        for source in (
            "https://conifer.build",
            "https://conifer.build/",
            "http://conifer.build",
            "http://www.conifer.build/",
            "HTTPS://WWW.CONIFER.BUILD",
            "https://www.conifer.build:443/#pricing",
            "  https://conifer.build  ",
        ):
            with self.subTest(source=source):
                self.assertEqual(self.line(source), "duplicate conifer data/stages/conifer.json")

    def test_trailing_slash_on_a_stored_path_matches(self):
        self.assertEqual(self.line("http://www.example.org/docs/tool"),
                         "duplicate docs-tool data/stages/docs-tool.json")

    def test_different_paths_and_domains_are_not_duplicates(self):
        for source in (
            "https://conifer.build/pricing",
            "https://docs.conifer.build",
            "https://notconifer.build",
            "https://conifer.build.example.com",
            "https://example.org/docs/other",
            "https://example.org/docs",
            "https://example.org/Docs/tool",
        ):
            with self.subTest(source=source):
                self.assertTrue(self.line(source).startswith("new "), source)

    def test_url_duplicate_does_not_write_a_card(self):
        before = sorted(p.name for p in (self.root / "data" / "stages").glob("*.json"))
        out = run(self.root, "http://conifer.build/", write=True)
        self.assertEqual(out.stdout.strip(), "duplicate conifer data/stages/conifer.json")
        after = sorted(p.name for p in (self.root / "data" / "stages").glob("*.json"))
        self.assertEqual(before, after)


class UrlFieldDedupeTest(unittest.TestCase):
    """Query strings and non-source URL fields take part in hosted URL dedupe."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="dolios-intake-fields-")
        self.addCleanup(self._tmp.cleanup)
        self.root = catalog_root(self._tmp.name)
        cards = {
            "home-tool": {"homepage": "https://www.home-tool.example/"},
            "url-tool": {"url": "http://url-tool.example"},
            "evidence-tool": {"evidence": ["site:https://evidence-tool.example/docs"]},
            "query-tool": {"source": "https://query-tool.example/view?id=1"},
        }
        for slug, card in cards.items():
            card_path(self.root, slug).write_text(
                json.dumps({"name": slug, "integration_stage": "I0", **card}), encoding="utf-8")

    def line(self, source):
        out = run(self.root, source)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_non_source_url_fields_match(self):
        self.assertEqual(self.line("http://home-tool.example"), "duplicate home-tool data/stages/home-tool.json")
        self.assertEqual(self.line("https://www.url-tool.example/"), "duplicate url-tool data/stages/url-tool.json")
        self.assertEqual(self.line("https://evidence-tool.example/docs/"),
                         "duplicate evidence-tool data/stages/evidence-tool.json")

    def test_query_strings_must_match(self):
        self.assertEqual(self.line("http://www.query-tool.example/view?id=1"),
                         "duplicate query-tool data/stages/query-tool.json")
        self.assertTrue(self.line("https://query-tool.example/view?id=2").startswith("new "))
        self.assertTrue(self.line("https://query-tool.example/view").startswith("new "))


class WriteCardHostedSourceTest(unittest.TestCase):
    """--write-card records the sanitized incoming hosted URL as the card source.

    Fail: a new card from a hosted URL has no source, so the same URL a second
    time is reported new and a second card is written; or URL credentials are
    saved on the card.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="dolios-intake-source-")
        self.addCleanup(self._tmp.cleanup)
        self.root = catalog_root(self._tmp.name)
        self.stages = self.root / "data" / "stages"

    def cards(self):
        return sorted(p.name for p in self.stages.glob("*.json"))

    def test_write_card_persists_hosted_url_and_second_call_is_duplicate(self):
        first = run(self.root, "https://www.example.com/tool", write=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout.strip(), "new https-www-example-com-tool")
        self.assertEqual(self.cards(), ["https-www-example-com-tool.json"])
        card = load_card(self.root, "https-www-example-com-tool")
        self.assertEqual(card["source"], "https://www.example.com/tool")

        second = run(self.root, "https://example.com/tool/", write=True)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(
            second.stdout.strip(),
            "duplicate https-www-example-com-tool data/stages/https-www-example-com-tool.json",
        )
        self.assertEqual(self.cards(), ["https-www-example-com-tool.json"])

    def test_write_card_strips_url_credentials_before_saving_source(self):
        for source in (
            "https://user:secretpw@example.org/tool",
            "https://user:secretpw@www.example.net/tool",
            "Toolhttps://user:secretpw@example.com/tool",
        ):
            with self.subTest(source=source):
                out = run(self.root, source, write=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertNotIn("secretpw", out.stdout + out.stderr)
        written = list(self.stages.glob("*.json"))
        self.assertTrue(written)
        for path in written:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("secretpw", text, path.name)
            self.assertNotIn("user:", text, path.name)
            self.assertNotIn("user@", text, path.name)
        card = load_card(self.root, "https-example-org-tool")
        self.assertEqual(card["source"], "https://example.org/tool")
        again = run(self.root, "https://example.org/tool/")
        self.assertEqual(
            again.stdout.strip(),
            "duplicate https-example-org-tool data/stages/https-example-org-tool.json",
        )

    def test_write_card_from_a_name_records_no_source(self):
        out = run(self.root, "plain-name-tool", write=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("source", load_card(self.root, "plain-name-tool"))


    def assert_no_leak(self, proc, *secrets):
        # Case-insensitive: slugs and card filenames are lowercased, so a
        # leaked "LEAKBS" would show up as "leakbs".
        streams = (proc.stdout + proc.stderr).lower()
        for secret in secrets:
            self.assertNotIn(secret.lower(), streams)
        for path in self.stages.glob("*.json"):
            text = path.read_text(encoding="utf-8").lower()
            for secret in secrets:
                self.assertNotIn(secret.lower(), path.name.lower())
                self.assertNotIn(secret.lower(), text, path.name)

    def test_write_card_strips_query_string_secrets_before_saving_source(self):
        cases = (
            ("https://query-secret.example/tool?api_key=sk-test", "https://query-secret.example/tool", ("sk-test", "api_key", "api-key")),
            ("https://query-mixed.example/tool?token=abc&tab=docs", "https://query-mixed.example/tool?tab=docs", ("token", "abc")),
            ("https://query-upper.example/tool?API-KEY=sk-upper&v=1", "https://query-upper.example/tool?v=1", ("sk-upper",)),
        )
        for source, expected, secrets in cases:
            with self.subTest(source=source):
                out = run(self.root, source, write=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertTrue(out.stdout.startswith("new "), out.stdout)
                self.assert_no_leak(out, *secrets)
                slug = out.stdout.split()[1]
                self.assertEqual(load_card(self.root, slug)["source"], expected)
                again = run(self.root, source, write=True)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertTrue(again.stdout.startswith("duplicate " + slug + " "), again.stdout)
                self.assert_no_leak(again, *secrets)

    def test_write_card_keeps_benign_query_parameters(self):
        for source in (
            "https://benign.example/tool?v=1",
            "https://benign.example/docs?tab=docs",
        ):
            with self.subTest(source=source):
                out = run(self.root, source, write=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                slug = out.stdout.split()[1]
                self.assertEqual(load_card(self.root, slug)["source"], source)

    def test_malformed_credentialed_urls_do_not_leak_into_slug_or_output(self):
        for source in (
            "https:///user:pw@malformed-a.example/tool",
            "https:/user:pw@malformed-b.example/tool",
            "HTTPS:" + chr(92) + "/" + chr(92) + "/user:pw@malformed-c.example/tool",
        ):
            with self.subTest(source=source):
                out = run(self.root, source, write=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assert_no_leak(out, "user:pw", "user-pw", "pw@")
                again = run(self.root, source, write=True)
                self.assert_no_leak(again, "user:pw", "user-pw", "pw@")

    def test_reviewer_secret_vectors_do_not_leak_anywhere(self):
        bs = chr(92)
        # (source, secret fragments that must not appear in stdout, stderr,
        #  card filenames, or card contents, compared case-insensitively)
        cases = (
            # B1: secret parameter names missed by an exact-match list
            ("https://vec-a.example/tool?x-api-key=LEAKa", ("LEAKa",)),
            ("https://vec-b.example/tool?jwt=LEAKb", ("LEAKb",)),
            ("https://vec-c.example/tool?auth_token=LEAKc", ("LEAKc",)),
            ("https://vec-d.example/tool?subscription-key=LEAKd", ("LEAKd",)),
            ("https://vec-e.example/tool?X-Amz-Signature=LEAKe&X-Amz-Credential=LEAKf", ("LEAKe", "LEAKf")),
            # B1: semicolon-separated parameters
            ("https://vec-g.example/tool?v=1;api_key=LEAKg", ("LEAKg",)),
            # B1: hash-route query fragment and bare fragment parameters
            ("https://vec-h.example/tool#/route?access_token=LEAKh&tab=1", ("LEAKh",)),
            ("https://vec-n.example/tool#access_token=LEAKn", ("LEAKn",)),
            # B1: double-encoded parameter name
            ("https://vec-i.example/tool?%2561pi_key=LEAKi", ("LEAKi",)),
            # B1: secret query parameters on non-canonical URLs
            ("https:/user:pw@vec-j.example/tool?api_key=LEAKj", ("LEAKj", "user:pw")),
            ("HTTPS:" + bs + "/" + bs + "/user:pw@vec-k.example/tool?token=LEAKk", ("LEAKk", "user:pw")),
            ("Toolhttps://user:pw@vec-l.example/tool?api_key=LEAKl", ("LEAKl", "user:pw")),
            ("//user:pw@vec-m.example/tool?api_key=LEAKm", ("LEAKm", "user:pw")),
            # B2: backslash before ":" or "/" in the scheme separator
            ("https" + bs + "://user:LEAKBS@vec-o.example/tool", ("LEAKBS",)),
            ("https" + bs + ":/user:LEAKBS2@vec-p.example/tool", ("LEAKBS2",)),
            ("HTTPS" + bs + ":/user:LEAKBS3@vec-q.example/tool", ("LEAKBS3",)),
            # B2: percent-encoded scheme separator, single and double encoded
            ("https%3A%2F%2Fuser:LEAKPCT@vec-r.example/tool", ("LEAKPCT",)),
            ("https%253A%252F%252Fuser:LEAKPCT2@vec-s.example/tool", ("LEAKPCT2",)),
        )
        for source, secrets in cases:
            with self.subTest(source=source):
                out = run(self.root, source, write=True)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assert_no_leak(out, *secrets)
                again = run(self.root, source, write=True)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assert_no_leak(again, *secrets)
                dry = run(self.root, source)
                self.assert_no_leak(dry, *secrets)

    def test_sanitize_source_url_reviewer_vectors(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from catalog_intake_dedupe import sanitize_source_url

        bs = chr(92)
        for source, expected in (
            ("https://h.example/tool?x-api-key=LEAKa", "https://h.example/tool"),
            ("https://h.example/tool?v=1;api_key=LEAKg", "https://h.example/tool?v=1"),
            ("https://h.example/tool#/route?access_token=LEAKh&tab=1", "https://h.example/tool#/route?tab=1"),
            ("https://h.example/tool#/route?access_token=LEAKh", "https://h.example/tool#/route"),
            ("https://h.example/tool?%2561pi_key=LEAKi", "https://h.example/tool"),
            ("https:/user:pw@h.example/tool?api_key=LEAKj", "https:/h.example/tool"),
            ("https" + bs + "://user:LEAKBS@h.example/tool", "https" + bs + "://h.example/tool"),
            ("https%3A%2F%2Fuser:LEAKPCT@h.example/tool", "https%3A%2F%2Fh.example/tool"),
            ("https://h.example/tool?v=1", "https://h.example/tool?v=1"),
            ("https://h.example/tool?page=2", "https://h.example/tool?page=2"),
            ("https://h.example/tool?id=42", "https://h.example/tool?id=42"),
            ("https://h.example/docs?tab=docs", "https://h.example/docs?tab=docs"),
            ("https://h.example/tool?monkey=1&keyboard=2", "https://h.example/tool?monkey=1&keyboard=2"),
            ("alice@example.com", "alice@example.com"),
            ("plain-name", "plain-name"),
        ):
            with self.subTest(source=source):
                self.assertEqual(sanitize_source_url(source), expected)

    def test_sanitize_source_url_is_linear_on_adversarial_input(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import time
        from catalog_intake_dedupe import sanitize_source_url

        bs = chr(92)
        inputs = (
            "https" + bs * 100000 + "@",
            "https" + "%25" * 50000 + "3A" + "a" * 1000 + "@",
            "https://" + "a" * 100000 + "?" + "api_key=x&" * 10000,
            "https" + bs + "://" + "u:" * 50000 + "@h/tool?token=x",
            "//" + "a@" * 50000 + "?jwt=x#/r?" + ";" * 50000,
        )
        for text in inputs:
            start = time.perf_counter()
            sanitize_source_url(text)
            elapsed_ms = (time.perf_counter() - start) * 1000
            self.assertLess(elapsed_ms, 500, (text[:20], elapsed_ms))

    def test_write_card_conifer_persists_source_and_dedupes_on_repeat(self):
        first = run(self.root, "https://conifer.build/", write=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout.strip(), "new https-conifer-build")
        self.assertEqual(load_card(self.root, "https-conifer-build")["source"], "https://conifer.build/")
        second = run(self.root, "https://conifer.build/", write=True)
        self.assertEqual(
            second.stdout.strip(),
            "duplicate https-conifer-build data/stages/https-conifer-build.json",
        )
        self.assertEqual(self.cards(), ["https-conifer-build.json"])
