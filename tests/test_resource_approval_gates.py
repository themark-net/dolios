"""Resource-based, stage-scoped approval gates (2026-12-25).

How this fails: card prose (a negation such as "No sudo install", an artifact
name such as "release tarball", a paper citation, an unused variant size)
raises a hard stop or blocks an I0 to I1 launch; a structured resource or
action trigger is missed; a sandboxed eval is blocked by a stop scoped to a
real install; an approvals.tsv category or legacy row shape is rejected; a
capacity exclusion is filed as an approval ask; or a regenerated needs-mark
row loses its original since date.
How we recover: hard stops read structured fields only, apply to host
promotion (I3+), honor hard_stop_scope and stage-scoped approvals, and
needs-mark keeps capacity exclusions and closed hard stops apart.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import catalog_auto_raise as ar  # noqa: E402
from scripts import catalog_needs_mark as nm  # noqa: E402
from scripts import promotion_rules as pr  # noqa: E402

RAISE = ROOT / "scripts" / "catalog_auto_raise.py"
NEEDS = ROOT / "scripts" / "catalog_needs_mark.py"
DRIVER = ROOT / "scripts" / "gpu_lane_driver.sh"

PROSE_CASES = {
    "hal0-like": "No sudo install. Runs as the user.",
    "argus-like": "Paper trading only, no payment testbed.",
    "decision-cascade-like": "Runs on CPU, no GPU needed.",
    "qwed-like": "No server or Docker deploy.",
    "sysknife-like": "Build from source, no release download.",
    "goose-like": "Install the release tarball or release binary; vulkan listed.",
    "agentgg-like": "SAST scanner reads a deploy, release, or secrets diff.",
    "paper-like": "The paper reports 40 GB on one 24 GB GPU.",
    "variant-like": "Plan Q8_0 (~16 GB); BF16 ~30.0 GB is an unused variant.",
    "ternary-like": "Uses ternary weights.",
}


def card(slug: str, stage: str = "I0", **extra) -> dict:
    body = {
        "name": slug,
        "slug": slug,
        "integration_stage": stage,
        "tier_ceiling": "I3",
        "risk_class": "none",
        "uses": "format logs",
        "features": [],
        "tags": [],
        "evidence": ["probe:local"],
    }
    body.update(extra)
    return body


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.stages = self.root / "data" / "stages"
        self.stages.mkdir(parents=True)
        self.queue = self.root / "eval" / "catalog-queue"
        self.queue.mkdir(parents=True)
        (self.queue / "exclusions.tsv").write_text("slug\treason\n", encoding="utf-8")
        self.ops = self.root / "ops"
        self.approvals = self.ops / "eval" / "catalog-queue" / "approvals.tsv"
        self.approvals.parent.mkdir(parents=True)
        self._env = dict(os.environ)
        os.environ["DOLIOS_OPS_ROOT"] = str(self.ops)
        self.rules = pr.load_rules(ROOT)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env)
        self._td.cleanup()

    def write(self, body: dict) -> Path:
        path = self.stages / (body["slug"] + ".json")
        path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        return path

    def approve(self, text: str) -> None:
        self.approvals.write_text(text, encoding="utf-8")

    def launch(self, slug: str) -> str:
        out = subprocess.run(["python3", str(RAISE), "--root", str(self.root), "--launch-check", slug],
                             capture_output=True, text=True, timeout=60)
        return out.stdout.strip() or out.stderr.strip()

    def host_failures(self, body: dict, target: str = "I3", approved=frozenset()) -> list[str]:
        ctx = pr.Ctx(card=body, slug=body["slug"], root=self.root, name=body["slug"], approved=approved, mode="apply")
        ids = pr.rule_ids(self.rules, "stage", "default", target)
        return [rid for rid, ok, _d in pr.evaluate(self.rules, ctx, ids, target) if not ok and rid.startswith("HS-")]


class ProseNeverBlocksTest(Base):
    def test_prose_raises_no_hard_stop_and_does_not_block_launch(self) -> None:
        for slug, text in PROSE_CASES.items():
            with self.subTest(slug=slug):
                body = card(slug, "I0", uses=text, next_gate=text, tags=[text])
                self.write(body)
                self.assertEqual(ar.hard_stops(body, target="I3", mode="apply", root=self.root), [])
                self.assertEqual(self.host_failures(body), [])
                self.assertTrue(self.launch(slug).startswith("launch\t" + slug), self.launch(slug))
                self.assertTrue(ar.prose_hints(body) or "ternary" in text or "release" in text or "sudo" in text or "payment" in text)

    def test_prose_writes_no_needs_mark_row(self) -> None:
        for slug, text in PROSE_CASES.items():
            self.write(card(slug, "I1", uses=text))
        rows = nm.collect(self.stages, self.queue / "exclusions.tsv", self.root / "none.md", [], self.root)
        self.assertEqual(rows, [])


class StructuredTriggersTest(Base):
    CASES = {
        "HS-pull-over-25gb-unapproved": {"download_gb": 37.6},
        "HS-gpu-unapproved": {"requires_gpu": True},
        "HS-runtime-takeover": {"observed_effects": ["runtime-takeover"]},
        "HS-secrets": {"risk_class": "secrets"},
        "HS-live-money": {"planned_actions": ["live-money"]},
        "HS-release-deploy": {"host_actions": ["deploy"]},
    }

    def test_structured_triggers_fire_at_host_promotion(self) -> None:
        for rid, extra in self.CASES.items():
            with self.subTest(rid=rid):
                body = card("s", "I2", **extra)
                got = [r for r, _d in ar.hard_stops(body, target="I3", mode="apply", root=self.root)]
                self.assertEqual(got, [rid])
                self.assertIn(rid, self.host_failures(body))

    def test_measured_bytes_and_manifest_sizes(self) -> None:
        big = card("bytes", "I2", measured={"download_bytes": 30_000_000_000})
        self.assertEqual([r for r, _d in ar.hard_stops(big, target="I3", mode="apply")], ["HS-pull-over-25gb-unapproved"])
        small = card("small", "I2", download_bytes=20_000_000_000, uses="BF16 ~90 GB unused variant")
        self.assertEqual(ar.hard_stops(small, target="I3", mode="apply"), [])
        exact = card("exact", "I2", download_gb=25)
        self.assertEqual(ar.hard_stops(exact, target="I3", mode="apply"), [])
        artifact = self.root / "artifacts" / "model.bin"
        artifact.parent.mkdir()
        with artifact.open("wb") as handle:
            handle.truncate(26_000_000_000)
        local = card("local", "I2", artifact_path="artifacts/model.bin")
        self.assertEqual([r for r, _d in ar.hard_stops(local, target="I3", mode="apply", root=self.root)],
                         ["HS-pull-over-25gb-unapproved"])
        escape = card("escape", "I2", artifact_path="../outside.bin")
        self.assertEqual(ar.hard_stops(escape, target="I3", mode="apply", root=self.root), [])

    def test_gpu_manifest_and_planned_action(self) -> None:
        for extra in ({"resources": {"gpu_device": True}}, {"planned_actions": ["gpu"]}, {"host_model_lock": "yes"}):
            with self.subTest(extra=extra):
                body = card("g", "I2", **extra)
                self.assertEqual([r for r, _d in ar.hard_stops(body, target="I3", mode="apply")], ["HS-gpu-unapproved"])
        self.assertEqual(ar.hard_stops(card("g", "I2", requires_gpu=False), target="I3", mode="apply"), [])

    def test_structured_stop_blocks_integrate_launch_but_not_i0_launch(self) -> None:
        self.write(card("i0-money", "I0", risk_class="live-money"))
        self.assertTrue(self.launch("i0-money").startswith("launch\ti0-money"), self.launch("i0-money"))
        self.write(card("i2-money", "I2", risk_class="live-money"))
        self.assertEqual(self.launch("i2-money"), "skip\ti2-money\tHS-live-money")


class StageScopeTest(Base):
    def test_moves_to_i1_and_i2_are_not_blocked(self) -> None:
        body = card("m", "I1", risk_class="runtime-takeover", requires_gpu=True, download_gb=60)
        for target in ("I1", "I2"):
            self.assertEqual(ar.hard_stops(body, target=target, mode="apply"), [])
        self.assertEqual(len(ar.hard_stops(body, target="I3", mode="apply")), 3)

    def test_magpie_scope_allows_sandbox_eval_and_blocks_host_install(self) -> None:
        scope = "real install only; the sandbox eval is done"
        for stage in ("I0", "I1"):
            body = card("mp", stage, risk_class="runtime-takeover", hard_stop_scope=scope)
            self.write(body)
            self.assertTrue(self.launch("mp").startswith("launch\tmp"), self.launch("mp"))
        # I2 eval lane (ceiling below I3) with a host-only scope launches.
        body = card("mp", "I2", risk_class="runtime-takeover", hard_stop_scope=scope, tier_ceiling="I2")
        self.write(body)
        self.assertTrue(self.launch("mp").startswith("launch\tmp"), self.launch("mp"))
        # Same stage without the scope: an I2 launch is host promotion.
        self.write(card("mp", "I2", risk_class="runtime-takeover", tier_ceiling="I2"))
        self.assertEqual(self.launch("mp"), "skip\tmp\tHS-runtime-takeover")
        # Host-only scope does not clear an integrate launch (ceiling I3, no receipt).
        self.write(card("mp", "I2", risk_class="runtime-takeover", hard_stop_scope=scope, tier_ceiling="I3"))
        self.assertEqual(self.launch("mp"), "skip\tmp\tHS-runtime-takeover")
        # Host promotion to I3 stays blocked and keeps the needs-mark row with its scope.
        body = card("mp", "I2", risk_class="runtime-takeover", hard_stop_scope=scope)
        self.assertIn("HS-runtime-takeover", self.host_failures(body))
        self.write(body)
        rows = nm.collect(self.stages, self.queue / "exclusions.tsv", self.root / "none.md", [], self.root)
        self.assertEqual(rows[0][1], "hard-stop")
        self.assertTrue(rows[0][2].endswith("; " + scope), rows[0][2])


class ApprovalsTest(Base):
    def load(self, text: str):
        self.approve(text)
        return ar.load_approvals(self.root)

    def test_all_six_categories_clear_their_stop(self) -> None:
        triggers = {
            "gpu": {"requires_gpu": True},
            "pull-over-25gb": {"download_gb": 40},
            "live-money": {"risk_class": "live-money"},
            "release-deploy": {"planned_actions": ["release"]},
            "runtime-takeover": {"risk_class": "runtime-takeover"},
            "secrets": {"risk_class": "secrets"},
        }
        for cat, extra in triggers.items():
            with self.subTest(cat=cat):
                approvals = self.load("slug\tblock\tdecided\tnote\nx\t" + cat + "\t2026-12-25\tok\n")
                body = card("x", "I2", **extra)
                self.assertEqual(ar.hard_stops(body, approvals["x"], target="I3", mode="apply"), [])
                other = self.load("slug\tblock\tdecided\tnote\ny\t" + cat + "\t2026-12-25\tok\n")
                self.assertEqual(len(ar.hard_stops(body, other.get("x", frozenset()), target="I3", mode="apply")), 1)

    def test_legacy_two_and_four_column_rows(self) -> None:
        four = self.load("slug\tblock\tdecided\tnote\nx\tgpu\t2026-11-10\tok\n")["x"]
        two = self.load("slug\tblock\nx\tgpu\n")["x"]
        for approved in (four, two):
            self.assertIn("gpu", approved)
            for stage in ("I0", "I1", "I2", "I3", "I4"):
                self.assertTrue(approved.allows("gpu", stage))

    def test_stage_column_scopes_the_approval(self) -> None:
        five = self.load("slug\tblock\tdecided\tnote\tstage\nx\truntime-takeover\t2026-12-25\tok\tI3\n")["x"]
        self.assertTrue(five.allows("runtime-takeover", "I3"))
        self.assertTrue(five.allows("runtime-takeover", "I4"))
        three = self.load("slug\tblock\nx\tgpu\tI4\n")["x"]
        self.assertFalse(three.allows("gpu", "I3"))
        self.assertTrue(three.allows("gpu", "I4"))
        body = card("x", "I2", requires_gpu=True)
        self.assertEqual([r for r, _d in ar.hard_stops(body, three, target="I3", mode="apply")], ["HS-gpu-unapproved"])
        self.assertEqual(ar.hard_stops(body, three, target="I4", mode="apply"), [])

    def test_bad_rows_fail_closed(self) -> None:
        for bad in ("slug\tblock\tdecided\tnote\nx\tnope\t2026-12-25\tok\n",
                    "slug\tblock\tdecided\tnote\tstage\nx\tgpu\t2026-12-25\tok\tI9\n",
                    "slug\tblock\tdecided\tnote\nx\tgpu\tsoon\tok\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ar.RaiseError):
                    self.load(bad)


class NeedsMarkKindsTest(Base):
    def run_needs(self, out: Path, today: str) -> str:
        env = dict(os.environ, DOLIOS_NEEDS_TODAY=today)
        proc = subprocess.run(["python3", str(NEEDS), "--root", str(self.root), "--out", str(out)],
                              capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return out.read_text(encoding="utf-8")

    def test_capacity_exclusion_and_closed_hard_stop_are_separate(self) -> None:
        self.write(card("cap", "I1", download_gb=113.9))
        self.write(card("closed", "I1", risk_class="secrets"))
        self.write(card("skip", "I1", uses="release tarball"))
        (self.queue / "exclusions.tsv").write_text(
            "slug\treason\n"
            "cap\tBF16 files 113.9 GB > 64 GiB VRAM carve-out\n"
            "closed\tSkip-install: covered elsewhere\n"
            "skip\tSkip-install: redundant\n", encoding="utf-8")
        rows = nm.collect(self.stages, self.queue / "exclusions.tsv", self.root / "none.md", [], self.root)
        by = {(r[0], r[1]) for r in rows}
        self.assertIn(("cap", "capacity-exclusion"), by)
        self.assertIn(("closed", "closed-hard-stop"), by)
        self.assertFalse(any(r[0] == "cap" and r[1] == "hard-stop" for r in rows))
        self.assertFalse(any("pull-over-25gb" in r[2] for r in rows if r[0] == "cap"))
        self.assertFalse(any(r[0] == "skip" for r in rows))

    def test_since_is_preserved_across_regeneration(self) -> None:
        self.write(card("money", "I1", risk_class="live-money"))
        out = self.root / "nm.tsv"
        first = self.run_needs(out, "2026-12-20")
        self.assertIn("money\thard-stop\tHS-live-money: risk_class live-money\tdata/stages/money.json\t2026-12-20", first)
        self.write(card("gpu", "I1", requires_gpu=True))
        second = self.run_needs(out, "2026-12-25")
        self.assertIn("money\thard-stop\tHS-live-money: risk_class live-money\tdata/stages/money.json\t2026-12-20", second)
        self.assertIn("gpu\thard-stop\tHS-gpu-unapproved: ", second)
        gpu_row = next(line for line in second.splitlines() if line.startswith("gpu\t"))
        self.assertTrue(gpu_row.endswith("\t2026-12-25"), gpu_row)
        third = self.run_needs(out, "2026-12-26")
        self.assertEqual(third, second)

    def test_legacy_dash_since_gets_a_date(self) -> None:
        self.write(card("money", "I1", risk_class="live-money"))
        out = self.root / "nm.tsv"
        out.write_text("slug\tkind\treason\tevidence\tsince\n"
                       "money\thard-stop\tHS-live-money: trading words\tdata/stages/money.json\t-\n", encoding="utf-8")
        text = self.run_needs(out, "2026-12-25")
        self.assertTrue(text.rstrip("\n").endswith("\t2026-12-25"), text)


class DiskNeedTest(Base):
    def need(self, slug: str) -> str:
        out = subprocess.run(["python3", str(RAISE), "--root", str(self.root), "--disk-need", slug],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_disk_need_reads_structured_size_not_prose(self) -> None:
        self.write(card("prose", uses="BF16 ~113.9 GB, Q4 30 GB"))
        self.assertEqual(self.need("prose"), "40")
        self.write(card("sized", download_gb=37.6, uses="tiny 2 GB"))
        self.assertEqual(self.need("sized"), "38")
        self.write(card("gib", resources={"download_gib": 30}))
        self.assertEqual(self.need("gib"), "33")
        self.write(card("bytes", measured_bytes=26_000_000_000))
        self.assertEqual(self.need("bytes"), "26")
        self.assertEqual(self.need("missing"), "40")

    def test_driver_uses_disk_need(self) -> None:
        text = DRIVER.read_text(encoding="utf-8")
        self.assertIn("--disk-need", text)
        self.assertNotIn("gi?b", text)


if __name__ == "__main__":
    unittest.main()

