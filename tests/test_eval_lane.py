"""Eval lane against a local bare remote and a stub grok. No model."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from tests.lane_key import setUpModule, tearDownModule  # noqa: F401  fake key, fix #53 gate

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "eval_lane.sh"

STUBS = {
    "scripts/catalog_check.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
    "scripts/grill_ticket.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
    "scripts/check_no_encoded_payloads.py": "#!/usr/bin/env python3\nraise SystemExit(0)\n",
    "scripts/test_select.py": (
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'mode': 'none', 'reason': 'fixture', 'modules': [], "
        "'changed': [], 'source': 'ast'}))\n"
    ),
    "scripts/run_tests.py": "#!/usr/bin/env python3\nraise SystemExit(3)\n",
    "README": "fixture\n",
    ".gitignore": "tmp/\n",
}


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if k != "DOLIOS_OPS_ROOT"}  # never the real ops checkout
    env.update({
        "GIT_AUTHOR_NAME": "Lane",
        "GIT_AUTHOR_EMAIL": "lane@example.com",
        "GIT_COMMITTER_NAME": "Lane",
        "GIT_COMMITTER_EMAIL": "lane@example.com",
        "GIT_TERMINAL_PROMPT": "0",
    })
    subprocess.check_call(["git", *args], cwd=repo, env=env)


def card(slug, **extra):
    body = {
        "name": slug,
        "integration_stage": "I1",
        "intent": "staged_evaluation",
        "next_gate": "eval",
        "uses": "format logs",
        "features": [],
        "potential": "ambiguous",
        "non_goals": ["no install"],
        "evidence": ["notes:local"],
        "tier_ceiling": "I1",
        "risk_class": "none",
    }
    body.update(extra)
    return body


def make_fixture(td: Path, cards: dict) -> tuple[Path, Path]:
    seed = td / "seed"
    bare = td / "origin.git"
    clone = td / "clone"
    seed.mkdir()
    subprocess.check_call(["git", "init", "-b", "main", str(seed)])
    git(seed, "config", "user.email", "lane@example.com")
    git(seed, "config", "user.name", "Lane")
    for rel, text in STUBS.items():
        path = seed / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    stages = seed / "data" / "stages"
    stages.mkdir(parents=True)
    (stages / "_registry.json").write_text("{}\n", encoding="utf-8")
    for slug, body in cards.items():
        (stages / f"{slug}.json").write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    git(seed, "add", ".")
    git(seed, "commit", "-m", "seed")
    subprocess.check_call(["git", "init", "--bare", str(bare)])
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-u", "origin", "main")
    subprocess.check_call(["git", "--git-dir", str(bare), "symbolic-ref", "HEAD", "refs/heads/main"])
    subprocess.check_call(["git", "clone", str(bare), str(clone)])
    git(clone, "config", "user.email", "lane@example.com")
    git(clone, "config", "user.name", "Lane")
    return clone, bare


def write_grok(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def lane_env(td: Path, grok: Path, *, approve: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "DOLIOS_OPS_ROOT"}  # never the real ops checkout
    env.update({
        "DOLIOS_GROK_BIN": str(grok),
        "DOLIOS_MODEL_LOCK": str(td / "model.lock"),
        "DOLIOS_LOOP_STATE": str(td / "loopstate"),
        "DOLIOS_DCG_DISABLE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GIT_TERMINAL_PROMPT": "0",
    })
    if approve:
        env["DOLIOS_CLOUD_YES"] = "1"
        env["DOLIOS_CLOUD_MAX_USD"] = "99"
    return env


class EvalLaneTest(unittest.TestCase):
    def test_dry_run_skips_grok_and_does_not_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_fixture(td, {"widget": card("widget")})
            before = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"],
                text=True,
            ).strip()
            state = td / "evalstate"
            grok = td / "bin" / "grok"
            write_grok(grok, "#!/bin/sh\necho called >&2\nexit 99\n")
            proc = subprocess.run(
                [
                    "bash", str(SCRIPT), "--dry-run",
                    "--root", str(clone),
                    "--state", str(state),
                    "--slug", "widget",
                    "--date", "1108",
                ],
                cwd=clone,
                env=lane_env(td, grok),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(
                proc.stdout.strip(),
                "dry-run slug=widget state=%s skip-marker skip-fetch skip-grok skip-apply skip-push"
                % state,
            )
            self.assertNotIn("called", proc.stderr)
            self.assertFalse((state / "widget.dispatched").exists())
            after = subprocess.check_output(
                ["git", "--git-dir", str(bare), "rev-parse", "main"],
                text=True,
            ).strip()
            self.assertEqual(before, after)
            missing = subprocess.run(
                ["bash", str(SCRIPT), "--dry-run", "--slug", "widget", "--root", str(clone)],
                cwd=clone,
                env=lane_env(td, grok),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(missing.returncode, 1, missing.stdout)
            self.assertIn("dry-run needs --state", missing.stderr)
            self.assertFalse((state / "widget.dispatched").exists())

    def test_lane_writes_its_pid_for_the_loop_running_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, _bare = make_fixture(td, {"widget": card("widget")})
            state = td / "evalstate"
            grok = td / "bin" / "grok"
            write_grok(grok, "#!/bin/sh\nexit 99\n")
            (td / "loopstate").mkdir()
            (td / "loopstate" / "STOP").write_text("stop\n", encoding="utf-8")
            proc = subprocess.run(
                ["bash", str(SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1108"],
                cwd=clone, env=lane_env(td, grok), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual((state / "widget.parked").read_text(encoding="utf-8").strip(), "STOP file")
            parts = (state / "widget.pid").read_text(encoding="utf-8").split()
            self.assertEqual(len(parts), 2, parts)
            self.assertTrue(parts[0].isdigit(), parts)
            self.assertTrue(parts[1].isdigit(), parts)
            self.assertFalse(Path(f"/proc/{parts[0]}").exists())

    def test_lane_pid_file_start_time_is_field_22_of_its_own_stat(self):
        """Run the lane's own pid-file snippet in a live shell and compare.

        The loop trusts this value to tell the lane from a reused pid. A wrong
        field, or none, would make every live lane look dead or every pid look live.
        """
        text = SCRIPT.read_text(encoding="utf-8")
        start = text.index('_stat=$(cat "/proc/$$/stat"')
        end = text.index("esac\n", start) + len("esac\n")
        snippet = text[start:end]
        with tempfile.TemporaryDirectory() as tmp:
            mark = Path(tmp)
            proc = subprocess.run(
                ["bash", "-c", f'MARK_DIR="{mark}"; SLUG=probe; {snippet}\ncat /proc/$$/stat'],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            stat = proc.stdout
            expected = stat[stat.rfind(")") + 1:].split()[19]
            parts = (mark / "probe.pid").read_text(encoding="utf-8").split()
            self.assertEqual(len(parts), 2, parts)
            self.assertEqual(parts[0], stat.split()[0])
            self.assertEqual(parts[1], expected)

    def test_missing_guard_script_names_fall_open_and_still_runs_git(self):
        """A missing guard.sh used to return with no line.

        Failure: the lane looks the same as a real allow, and the built-in
        denylist is skipped with no trace. Recovery: stderr names that
        fall-open, git still runs, and a fetch failure parks. The stub
        records fetch and does not see a push.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            script_dir = td / "scripts"
            script_dir.mkdir()
            script = script_dir / "eval_lane.sh"
            shutil.copy2(SCRIPT, script)
            script.chmod(script.stat().st_mode | stat.S_IEXEC)
            helper = script_dir / "lane_git_env.sh"
            shutil.copy2(ROOT / "scripts" / "lane_git_env.sh", helper)
            shutil.copy2(ROOT / "scripts" / "lane_prefetch.sh", script_dir / "lane_prefetch.sh")
            self.assertFalse((script_dir / "integrations" / "dcg" / "guard.sh").exists())
            log = td / "git.log"
            bindir = td / "bin"
            bindir.mkdir()
            git = bindir / "git"
            git.write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + str(log) + "\nexit 1\n",
                encoding="utf-8",
            )
            git.chmod(git.stat().st_mode | stat.S_IEXEC)
            state = td / "evalstate"
            env = {k: v for k, v in os.environ.items() if k != "DOLIOS_OPS_ROOT"}  # never the real ops checkout
            env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
            env["DOLIOS_MODEL_LOCK"] = str(td / "model.lock")
            env["DOLIOS_GROK_BIN"] = str(td / "missing-grok")
            env["GATE_CLOUD_ROOT"] = str(ROOT)
            env.pop("DOLIOS_DCG_DISABLE", None)
            env.pop("DOLIOS_LOOP_STATE", None)
            proc = subprocess.run(
                [
                    "bash", str(script),
                    "--slug", "widget",
                    "--root", str(td / "root"),
                    "--state", str(state),
                    "--date", "1108",
                ],
                cwd=td,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
            self.assertIn(
                "dcg-fallback: guard.sh missing; built-in denylist not applied; command unchanged",
                proc.stderr,
            )
            self.assertIn("parked: git fetch failed", proc.stderr)
            self.assertTrue(log.is_file(), proc.stderr)
            recorded = log.read_text(encoding="utf-8")
            self.assertIn("fetch", recorded)
            self.assertNotIn("push", recorded)
            self.assertFalse((state / "widget.done").exists())

    def test_refusal_lands_only_the_rule_ledger(self):
        """A rule refusal changes no stage: only promotion_history names the failed rules."""
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            body = card("widget", integration_stage="I0", tier_ceiling="I0", evidence=[])
            clone, bare = make_fixture(td, {"widget": body})
            original = (clone / "data" / "stages" / "widget.json").read_bytes()
            grok = td / "bin" / "grok"
            write_grok(grok, textwrap.dedent("""\
                #!/bin/sh
                set -e
                prompt=""
                prev=""
                for arg in "$@"; do
                  if [ "$prev" = "--prompt-file" ]; then
                    prompt=$arg
                  fi
                  prev=$arg
                done
                if grep -q "Self-review" "$prompt"; then
                  exit 0
                fi
                mkdir -p eval/evals/widget
                cat > eval/evals/widget/VERDICT.json <<'EOF'
                {
                  "metric": "probe_score",
                  "threshold": 1,
                  "value_gate": "pass",
                  "modularity_gate": "pass",
                  "proposed_stage": "I3"
                }
                EOF
                printf '%s\\n' "report" > eval/evals/widget/REPORT.md
                git add eval/evals/widget
                git commit -m "eval verdict"
                exit 0
            """))
            state = td / "evalstate"
            proc = subprocess.run(
                ["bash", str(SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1108"],
                cwd=clone,
                env=lane_env(td, grok, approve=True),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            remote = subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/widget.json"]
            )
            landed = json.loads(remote)
            history = landed.pop("promotion_history")
            self.assertEqual(landed, json.loads(original))
            self.assertEqual(history[-1]["result"], "refuse")
            self.assertIn("R-tier-ceiling", [item["rule"] for item in history[-1]["failed"]])
            refused = (state / "widget.refused").read_text(encoding="utf-8")
            self.assertIn("refused:", refused)
            progress = (state / "progress.md").read_text(encoding="utf-8")
            self.assertIn("skill=catalog-eval-lane sha=", progress)
            self.assertIn("apply refused", progress)
            self.assertIn("rule refusal recorded", progress)
            self.assertIn("landed", progress)
            prompt = (state / "widget-implement.prompt").read_text(encoding="utf-8")
            self.assertIn("bootstrap/grok-cli/skills/catalog-eval-lane/SKILL.md", prompt)
            self.assertIn("bootstrap/grok-cli/skills/catalog-intake-dedupe/SKILL.md", prompt)
            self.assertIn("bootstrap/grok-cli/skills/catalog-integrate-lane/SKILL.md", prompt)
            self.assertIn("bootstrap/grok-cli/skills/catalog-apply-and-ceiling/SKILL.md", prompt)
            self.assertIn("bootstrap/grok-cli/skills/catalog-loop-operator/SKILL.md", prompt)
            self.assertIn("tmp/TICKET-widget.md", prompt)
            # Fail: the lane agent wrote scratch under /tmp and its rm was refused
            # headless (permission required), which ended the session early.
            # Recover: both prompts keep scratch in the worktree and forbid rm.
            for name in ("widget-implement.prompt", "widget-review.prompt"):
                text = (state / name).read_text(encoding="utf-8")
                self.assertIn("tmp/ops/eval/evals/widget/", text, name)
                self.assertIn("never under /tmp", text, name)
                self.assertIn("Do not run rm", text, name)

    def test_guard_keeps_another_lanes_card_after_rebase(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            clone, bare = make_fixture(td, {
                "widget": card("widget"),
                "other": card("other"),
            })
            grok = td / "bin" / "grok"
            write_grok(grok, textwrap.dedent("""\
                #!/bin/sh
                set -e
                prompt=""
                prev=""
                for arg in "$@"; do
                  if [ "$prev" = "--prompt-file" ]; then
                    prompt=$arg
                  fi
                  prev=$arg
                done
                if grep -q "Self-review" "$prompt"; then
                  exit 0
                fi
                python3 - <<'PY'
                import json
                from pathlib import Path
                path = Path("data/stages/widget.json")
                card = json.loads(path.read_text(encoding="utf-8"))
                card["tier_ceiling"] = "I4"
                path.write_text(json.dumps(card, indent=2) + "\\n", encoding="utf-8")
                PY
                git add data/stages/widget.json
                git commit -m "lane ceiling"
                common=$(git rev-parse --path-format=absolute --git-common-dir)
                root=$(dirname "$common")
                python3 - "$root" <<'PY'
                import json, sys
                from pathlib import Path
                root = Path(sys.argv[1])
                path = root / "data" / "stages" / "other.json"
                card = json.loads(path.read_text(encoding="utf-8"))
                card["integration_stage"] = "I3"
                path.write_text(json.dumps(card, indent=2) + "\\n", encoding="utf-8")
                PY
                git -C "$root" add data/stages/other.json
                git -C "$root" commit -m "other lane"
                git -C "$root" push origin HEAD:refs/heads/main
                exit 0
            """))
            state = td / "evalstate"
            proc = subprocess.run(
                ["bash", str(SCRIPT), "--root", str(clone), "--state", str(state), "--slug", "widget", "--date", "1108"],
                cwd=clone,
                env=lane_env(td, grok, approve=True),
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            progress = (state / "progress.md").read_text(encoding="utf-8")
            self.assertIn("card guard ok", progress)
            self.assertIn("rebase attempt", progress)
            self.assertIn("missing verdict", (state / "widget.parked").read_text(encoding="utf-8"))
            wt = state / "wt" / "widget"
            widget = json.loads((wt / "data" / "stages" / "widget.json").read_text(encoding="utf-8"))
            other = json.loads((wt / "data" / "stages" / "other.json").read_text(encoding="utf-8"))
            self.assertEqual(widget["tier_ceiling"], "I1")
            self.assertEqual(other["integration_stage"], "I3")
            remote_other = subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/other.json"],
                text=True,
            )
            self.assertIn('"integration_stage": "I3"', remote_other)
            remote_widget = subprocess.check_output(
                ["git", "--git-dir", str(bare), "show", "main:data/stages/widget.json"],
                text=True,
            )
            self.assertIn('"tier_ceiling": "I1"', remote_widget)
            self.assertNotIn('"I4"', remote_widget)
