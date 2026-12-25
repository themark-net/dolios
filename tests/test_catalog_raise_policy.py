"""Auto-raise and needs-mark against temp cards. No git, no model."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAISE = ROOT / "scripts" / "catalog_auto_raise.py"
NEEDS = ROOT / "scripts" / "catalog_needs_mark.py"


def card(slug, **extra):
    body = {
        "name": slug,
        "integration_stage": "I1",
        "intent": "staged_evaluation",
        "next_gate": "eval",
        "entry": "",
        "uses": "format logs",
        "features": [],
        "tags": [],
        "potential": "ambiguous",
        "non_goals": ["no install"],
        "evidence": [],
        "tier_ceiling": "I1",
        "risk_class": "none",
    }
    body.update(extra)
    return body


def write_card(stages, slug, body):
    path = stages / f"{slug}.json"
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    return path


def verdict(root, slug, value="pass", modularity="pass"):
    path = root / "eval" / "evals" / slug / "VERDICT.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "metric": "probe_score",
        "threshold": 1,
        "value_gate": value,
        "modularity_gate": modularity,
        "proposed_stage": "I2",
    }, indent=2) + "\n", encoding="utf-8")


class RaisePolicyTest(unittest.TestCase):
    def test_clean_tool_is_raised_and_risky_classes_are_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stages = root / "data" / "stages"
            stages.mkdir(parents=True)
            (stages / "_registry.json").write_text("{}\n", encoding="utf-8")
            write_card(stages, "aa-raise", card("aa-raise"))
            verdict(root, "aa-raise")
            for slug, risk in (
                ("aa-sec", "security"),
                ("aa-money", "live-money"),
                ("aa-take", "runtime-takeover"),
            ):
                write_card(stages, slug, card(slug, risk_class=risk))
                verdict(root, slug)
            write_card(stages, "aa-unknown", card("aa-unknown", risk_class="mystery", uses=""))
            verdict(root, "aa-unknown")
            write_card(stages, "aa-i3", card("aa-i3", integration_stage="I3", tier_ceiling="I3", evidence=["probe:local"]))
            write_card(stages, "aa-stay", card("aa-stay", integration_stage="I4", tier_ceiling="I4"))
            before_i3 = (stages / "aa-i3.json").read_bytes()
            before_stay = (stages / "aa-stay.json").read_bytes()

            dry = subprocess.run(
                ["python3", str(RAISE), "--root", str(root), "--date", "2026-11-08", "--dry-run"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("raise\taa-raise\t", dry.stdout)
            self.assertEqual((stages / "aa-raise.json").read_text(encoding="utf-8").count('"tier_ceiling": "I1"'), 1)

            real = subprocess.run(
                ["python3", str(RAISE), "--root", str(root), "--date", "2026-11-08"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(real.returncode, 0, real.stderr)
            raised = json.loads((stages / "aa-raise.json").read_text(encoding="utf-8"))
            self.assertEqual(raised["tier_ceiling"], "I3")
            last = raised["ceiling_history"][-1]
            self.assertEqual(last["from"], "I1")
            self.assertEqual(last["to"], "I3")
            self.assertEqual(last["by"], "catalog_loop")
            self.assertEqual(last["date"], "2026-11-08")
            self.assertTrue(last["evidence"])
            sec = json.loads((stages / "aa-sec.json").read_text(encoding="utf-8"))
            # Security scanner or guard: the rules give I2 for the sandlock trial; I3 needs a clean trial, a read-only profile, and wiring.
            self.assertEqual(sec["tier_ceiling"], "I2")
            self.assertEqual(sec["ceiling_history"][-1]["to"], "I2")
            self.assertEqual(sec["ceiling_history"][-1]["evidence"], [])
            for slug in ("aa-money", "aa-take", "aa-unknown"):
                body = json.loads((stages / f"{slug}.json").read_text(encoding="utf-8"))
                self.assertEqual(body["tier_ceiling"], "I1", slug)
                self.assertNotIn("ceiling_history", body)
            self.assertEqual((stages / "aa-i3.json").read_bytes(), before_i3)
            self.assertEqual((stages / "aa-stay.json").read_bytes(), before_stay)
            self.assertIn("raise\taa-sec\trules passed for I2:", real.stdout)
            self.assertIn("refuse\taa-money\tHS-live-money:", real.stdout)
            self.assertIn("refuse\taa-take\tHS-runtime-takeover:", real.stdout)
            self.assertIn("skip\taa-unknown\tR-classifiable:", real.stdout)
            self.assertIn("skip\taa-i3\t", real.stdout)
            self.assertIn("skip\taa-stay\t", real.stdout)

            again = subprocess.run(
                ["python3", str(RAISE), "--root", str(root), "--date", "2026-11-08"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(again.returncode, 0, again.stderr)
            twice = json.loads((stages / "aa-raise.json").read_text(encoding="utf-8"))
            self.assertEqual(len(twice["ceiling_history"]), 1)

            exclusions = root / "eval" / "catalog-queue" / "exclusions.tsv"
            exclusions.parent.mkdir(parents=True, exist_ok=True)
            exclusions.write_text("slug\treason\nzz-mark\tneeds the operator\n", encoding="utf-8")
            unset = {k: v for k, v in os.environ.items() if k != "DOLIOS_OPS_ROOT"}
            needs = subprocess.run(
                ["python3", str(NEEDS), "--root", str(root)],
                capture_output=True, text=True, timeout=30, env=unset,
            )
            self.assertEqual(needs.returncode, 0, needs.stderr)
            # Operator queue: never under the public eval/ tree.
            self.assertFalse((root / "eval" / "catalog-queue" / "needs-mark.tsv").exists())
            out = root / "tmp" / "ops" / "eval" / "catalog-queue" / "needs-mark.tsv"
            text = out.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("slug\tkind\treason\tevidence\tsince\n"))
            self.assertNotIn("/home/", text)
            self.assertNotIn("aa-sec\t", text)
            self.assertIn("aa-money\thard-stop\tHS-live-money: ", text)
            self.assertIn("aa-take\thard-stop\tHS-runtime-takeover: ", text)
            self.assertNotIn("aa-unknown\t", text)  # a failed rule, not a hard stop
            self.assertNotIn("zz-mark\t", text)  # an exclusion is rule R-not-excluded
            first = text
            second = subprocess.run(
                ["python3", str(NEEDS), "--root", str(root)],
                capture_output=True, text=True, timeout=30, env=unset,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("unchanged", second.stdout)
            self.assertEqual(out.read_text(encoding="utf-8"), first)

    def test_gpu_and_over_25gb_do_not_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stages = root / "data" / "stages"
            stages.mkdir(parents=True)
            # Structured requests block the ceiling raise to I3 (host promotion).
            write_card(stages, "aa-gpu", card("aa-gpu", requires_gpu=True))
            write_card(stages, "aa-huge", card("aa-huge", download_gb=37.6))
            write_card(stages, "aa-open", card("aa-open", uses="open-weights format"))
            # Prose never blocks a sandboxed I1 launch, but a ceiling raise to I3
            # is host promotion and falls back to prose with no structured field.
            write_card(stages, "aa-prose", card("aa-prose", uses="needs a gpu to pull a 37.6 GB pack"))
            verdict(root, "aa-prose")
            verdict(root, "aa-gpu")
            verdict(root, "aa-huge")
            verdict(root, "aa-open")
            proc = subprocess.run(
                ["python3", str(RAISE), "--root", str(root), "--date", "2026-11-08"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("refuse\taa-gpu\tHS-gpu-unapproved:", proc.stdout)
            self.assertIn("refuse\taa-huge\tHS-pull-over-25gb-unapproved:", proc.stdout)
            self.assertIn("raise\taa-open\t", proc.stdout)
            self.assertIn("refuse\taa-prose\tHS-gpu-unapproved:", proc.stdout)
            for slug in ("aa-gpu", "aa-huge", "aa-prose"):
                check = subprocess.run(
                    ["python3", str(RAISE), "--root", str(root), "--launch-check", slug],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(check.returncode, 0, check.stderr)
                # I1 cards: the launch is a sandboxed eval and is not blocked.
                self.assertTrue(check.stdout.startswith("launch\t"), check.stdout)
            open_check = subprocess.run(
                ["python3", str(RAISE), "--root", str(root), "--launch-check", "aa-open"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertTrue(open_check.stdout.startswith("launch\t"), open_check.stdout)
            ops = root / "ops-checkout"
            needs = subprocess.run(
                ["python3", str(NEEDS), "--root", str(root)],
                capture_output=True, text=True, timeout=30,
                env={**os.environ, "DOLIOS_OPS_ROOT": str(ops)},
            )
            self.assertEqual(needs.returncode, 0, needs.stderr)
            self.assertFalse((root / "eval" / "catalog-queue" / "needs-mark.tsv").exists())
            text = (ops / "eval" / "catalog-queue" / "needs-mark.tsv").read_text(encoding="utf-8")
            self.assertIn("aa-gpu\thard-stop\tHS-gpu-unapproved: ", text)
            self.assertIn("aa-huge\thard-stop\tHS-pull-over-25gb-unapproved: ", text)
            self.assertNotIn("aa-open\t", text)
            self.assertNotIn("aa-open\trisky-class\t", text)
            self.assertIn("aa-prose\thard-stop\tHS-gpu-unapproved: ", text)

    def test_word_lists_in_the_skill_match_the_checker(self):
        source = RAISE.read_text(encoding="utf-8")
        blocks = re.findall(r"^([A-Z_]+) = frozenset\(\{([^}]*)\}\)", source, re.M)
        self.assertGreaterEqual(len(blocks), 5)
        skill = (ROOT / "bootstrap/grok-cli/skills/catalog-apply-and-ceiling/SKILL.md").read_text(encoding="utf-8")
        mirror = (ROOT / ".grok/skills/catalog-apply-and-ceiling/SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(skill, mirror)
        for _name, body in blocks:
            tokens = re.findall(r'"([^"]+)"', body)
            self.assertTrue(tokens)
            for token in tokens:
                self.assertIn(token, skill)
        for phrase in ("open-weights", "cpu-gpu", "25 gb", "25gb"):
            self.assertIn(phrase, skill)
