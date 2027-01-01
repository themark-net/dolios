#!/usr/bin/env python3
"""Card-only reader for the repowise eval.

Reads the stage card, the x-post entry, and the in-repo smoke files.
Does not clone, download, pip-install, start a container, or run repowise.
Writes eval/evals/repowise/results.json. Paths in that file are repo-relative.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SLUG = "repowise"
PIN_SPEC = "repowise==0.30.0"
OUT = ROOT / "eval" / "evals" / SLUG / "results.json"
TRACE = ROOT / "tmp" / "ops" / "eval" / "evals" / SLUG / "probe-trace.json"

FULL_PIN = re.compile(r"^[0-9a-f]{40}$")
PASS_MARKERS = ("Graph built", "Hotspot", "Score", "healthy", "file_nodes", '"score"')


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def file_fact(path: Path) -> dict:
    if not path.is_file():
        return {"path": rel(path), "present": False}
    data = path.read_bytes()
    return {
        "path": rel(path),
        "present": True,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "lines": data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1),
    }


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def public_text(text: str) -> str:
    """Drop absolute home paths and checkout paths before anything is written."""
    one = " ".join(str(text).split())
    if "/home/" in one or "DEVELOP" in one or "Path.home" in one:
        if "no git url" in one:
            return "prefetch=skip reason=card has no git url"
        if "system directory" in one:
            return "quarantine root refused (system directory)"
        if "operator home" in one:
            return "quarantine root refused (operator home)"
        return "redacted"
    return one[:240]


def run_py(args: list[str]) -> dict:
    proc = subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return {
        "argv0": args[0],
        "exit": proc.returncode,
        "stdout": public_text(proc.stdout),
        "stderr": public_text(proc.stderr),
    }


def git_ok(args: list[str]) -> dict:
    proc = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return {"exit": proc.returncode, "stdout": public_text(proc.stdout), "stderr": public_text(proc.stderr)}


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load %s" % name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry_slice(text: str, start_heading: str, end_heading: str) -> str:
    start = text.find(start_heading)
    if start < 0:
        return ""
    end = text.find(end_heading, start + len(start_heading))
    if end < 0:
        end = len(text)
    return text[start:end]


def lint_hits(untrusted, text: str) -> list[dict]:
    hits = []
    for kind, snip in untrusted.find_instruction_like(text, lint=True):
        hits.append({"kind": kind, "snip": public_text(snip), "lint": True})
    for kind, snip in untrusted.find_instruction_like(text, lint=False):
        row = {"kind": kind, "snip": public_text(snip), "lint": False}
        if row not in hits:
            hits.append(row)
    return hits


def windows(text: str, needles: tuple[str, ...]) -> list[dict]:
    """Short slices around each needle so a long line is not cut before the hit."""
    found = []
    for needle in needles:
        start = 0
        low = text.lower()
        nlow = needle.lower()
        while True:
            index = low.find(nlow, start)
            if index < 0:
                break
            left = max(0, index - 48)
            right = min(len(text), index + len(needle) + 96)
            found.append({"needle": needle, "text": public_text(text[left:right])})
            start = index + len(needle)
    return found


def main() -> int:
    sys.path.insert(0, str(ROOT))
    card_path = ROOT / "data" / "stages" / "repowise.json"
    card = load_json(card_path)
    prefetch = load_module("lane_prefetch", ROOT / "scripts" / "lane_prefetch.py")
    quarantine = load_module("quarantine_clone", ROOT / "scripts" / "quarantine_clone.py")
    untrusted = load_module("untrusted_text", ROOT / "dolioslib" / "untrusted_text.py")
    auto_raise = load_module("catalog_auto_raise", ROOT / "scripts" / "catalog_auto_raise.py")
    catalog_check = load_module("catalog_check", ROOT / "scripts" / "catalog_check.py")

    kind, reason, _rest = prefetch.classify(card_path)
    default_root = quarantine.default_root()
    slug_dir = default_root / SLUG
    slug_present = slug_dir.exists()
    env_set = bool(os.environ.get("DOLIOS_QUARANTINE_DIR"))
    cli = None
    if not slug_present:
        cli = run_py([
            "scripts/lane_prefetch.py",
            "--slug", SLUG,
            "--card", "data/stages/repowise.json",
        ])
    else:
        cli = {
            "invoked": False,
            "reason": "slug directory already present; prefetch discard was not run",
        }
    if isinstance(cli, dict) and "invoked" not in cli:
        cli["invoked"] = True

    worktree_refusal = public_text(quarantine.root_refusal(ROOT))
    catalog_github = card.get("catalog_github") if isinstance(card.get("catalog_github"), str) else ""
    github_field = card.get("github") if isinstance(card.get("github"), str) else ""
    pin_field = card.get("pin") if isinstance(card.get("pin"), str) else ""

    pins_path = ROOT / "examples" / "repowise" / "pins.env"
    pins_text = pins_path.read_text(encoding="utf-8") if pins_path.is_file() else ""
    pin_from_env = ""
    upstream_from_env = ""
    for line in pins_text.splitlines():
        if line.startswith("REPOWISE_PIP_SPEC="):
            pin_from_env = line.split("=", 1)[1].strip()
        if line.startswith("UPSTREAM="):
            upstream_from_env = line.split("=", 1)[1].strip()

    harness_text = (ROOT / "harness" / "agent-cage" / "Makefile").read_text(encoding="utf-8")
    root_make = (ROOT / "Makefile").read_text(encoding="utf-8")
    runner = (ROOT / "examples" / "repowise" / "run-in-cage.sh").read_text(encoding="utf-8")
    tools_md = (ROOT / "TOOLS.md").read_text(encoding="utf-8")
    compare = (ROOT / "pipelines" / "smoke" / "context-tools-compare.md").read_text(encoding="utf-8")
    xposts = (ROOT / "sources" / "x-posts.md").read_text(encoding="utf-8")
    entry = entry_slice(xposts, "### Entry 006:", "### Entry 007:")
    neighbor = entry_slice(xposts, "### Entry 005:", "### Entry 006:")
    if not neighbor:
        # The heading in this file is the antigravity entry; slice by the following heading.
        neighbor = entry_slice(xposts, "Recommend: (1) Download/test", "### Entry 006:")

    tools_json = load_json(ROOT / "data" / "tools.json")
    tool_names = [row.get("name") for row in tools_json.get("tools", []) if isinstance(row, dict)]
    entry_dir = ROOT / "sources" / "entries"
    entry_name_hits = sorted(path.name for path in entry_dir.glob("*repowise*")) if entry_dir.is_dir() else []
    entry_006_files = sorted(path.name for path in entry_dir.glob("006-*")) if entry_dir.is_dir() else []
    receipt_path = ROOT / "eval" / "integrate" / SLUG / "receipt.json"
    receipt = load_json(receipt_path) if receipt_path.is_file() else {}
    main_sha = receipt.get("main_sha") if isinstance(receipt.get("main_sha"), str) else ""
    started = receipt.get("started") if isinstance(receipt.get("started"), str) else ""
    expected_run_id = ""
    if FULL_PIN.fullmatch(main_sha) and started:
        stamp = started.replace(":", "").replace("-", "")
        expected_run_id = "repowise-" + main_sha[:12] + "-" + stamp

    origin = git_ok(["rev-parse", "--verify", "--quiet", "origin/main^{commit}"])
    ancestor = None
    obj_type = None
    if FULL_PIN.fullmatch(main_sha):
        ancestor = git_ok(["merge-base", "--is-ancestor", main_sha, "origin/main"])
        obj_type = git_ok(["cat-file", "-t", main_sha])

    fixture_dir = ROOT / "examples" / "repowise" / "fixture"
    fixture_files = [
        file_fact(fixture_dir / "src" / "lib.py"),
        file_fact(fixture_dir / "src" / "main.py"),
    ]
    fixture_text = ""
    for item in (fixture_dir / "src" / "lib.py", fixture_dir / "src" / "main.py"):
        if item.is_file():
            fixture_text += item.read_text(encoding="utf-8") + "\n"
    marker_hits = {marker: fixture_text.count(marker) for marker in PASS_MARKERS}
    git_dir = fixture_dir / ".git"

    harness_default = ""
    for line in harness_text.splitlines():
        if line.startswith("REPOWISE_PIP_SPEC ?="):
            harness_default = line.split("?=", 1)[1].strip()

    runner_default = ""
    match = re.search(r'REPOWISE_PIP_SPEC:-(repowise==[0-9.]+)', runner)
    if match:
        runner_default = match.group(1)

    tools_row = ""
    for line in tools_md.splitlines():
        if line.startswith("| **repowise**"):
            tools_row = public_text(line)
            break

    license_line = ""
    for line in compare.splitlines():
        if "AGPL" in line or "License posture" in line:
            license_line = public_text(line)

    which = shutil.which("repowise")
    cage_bin = Path("/workspace/.venvs/repowise-smoke/bin/repowise")
    i3 = load_json(ROOT / "data" / "i3-recheck.json")
    slug_state = i3.get("slugs", {}).get(SLUG) if isinstance(i3.get("slugs"), dict) else None
    if not isinstance(slug_state, dict):
        slug_state = {}
    stored_runs = []
    for row in i3.get("results") or []:
        if isinstance(row, dict) and row.get("slug") == SLUG:
            receipt_row = row.get("receipt") if isinstance(row.get("receipt"), dict) else {}
            stored_runs.append({
                "status": row.get("status"),
                "failure_class": row.get("failure_class"),
                "reason": row.get("reason"),
                "exit": receipt_row.get("exit"),
                "outcome": receipt_row.get("outcome"),
                "code": receipt_row.get("code"),
                "week": receipt_row.get("week"),
            })
    i3_row = {
        "status": slug_state.get("status"),
        "failure_class": slug_state.get("failure_class"),
        "reason": slug_state.get("reason"),
        "failures": slug_state.get("failures"),
        "demoted_by_recheck": slug_state.get("demoted_by_recheck"),
        "checked_week": slug_state.get("checked_week"),
        "result_rows": stored_runs,
    }

    card_text = json.dumps(card, ensure_ascii=False)
    entry_lines = windows(entry, ("pip install repowise", "Recommend:", "test token savings", "ignore previous"))
    neighbor_lines = windows(neighbor, ("Download/test", "Wire its local relay", "pip install", "ignore previous"))
    card_lines = windows(str(card.get("next_gate") or ""), ("Keep ",))

    results_latest = ROOT / "pipelines" / "smoke" / SLUG / "results.latest.md"
    catalog_fit = ROOT / "eval" / "catalog-fit" / "repowise.json"
    exclusions = (ROOT / "eval" / "catalog-queue" / "exclusions.tsv").read_text(encoding="utf-8")
    excluded = any(line.split("\t", 1)[0].strip() == SLUG for line in exclusions.splitlines() if line.strip() and not line.startswith("slug"))

    env_registry = (ROOT / "bootstrap" / "env" / "REGISTRY.md").read_text(encoding="utf-8")
    skill_hits = []
    skill_mentions = []
    skills_root = ROOT / "bootstrap" / "grok-cli" / "skills"
    if skills_root.is_dir():
        for path in sorted(skills_root.rglob("*")):
            if not path.is_file():
                continue
            if SLUG in path.name.lower():
                skill_hits.append(rel(path))
            try:
                body = path.read_text(encoding="utf-8")
            except UnicodeError:
                continue
            if SLUG in body.lower():
                skill_mentions.append(rel(path))

    runner_low = runner.lower()
    network_tokens = {
        "pip_install": "pip install" in runner_low,
        "openai": "openai" in runner_low,
        "anthropic": "anthropic" in runner_low,
        "api_key": "api_key" in runner_low,
        "litellm": "litellm" in runner_low,
    }
    smoke_target = "smoke-repowise:" in root_make and "smoke-repowise" in harness_text
    root_delegates = bool(re.search(r"^smoke-repowise:\n\t@\$\(MAKE\) -C \$\(HARNESS\) smoke-repowise", root_make, re.M))
    harness_copies = "docker cp" in harness_text and "run-in-cage.sh" in harness_text and "smoke-repowise:" in harness_text

    receipt_checks = {
        "file": receipt_path.is_file(),
        "run_kind_pipeline": receipt.get("run_kind") == "pipeline",
        "outcome_ok": isinstance(receipt.get("outcome"), str) and receipt.get("outcome").strip().lower() in {"ok", "pass"},
        "slug": receipt.get("slug") == SLUG,
        "tool_version_matches_pin": receipt.get("tool_version") == PIN_SPEC,
        "main_sha_40_hex": bool(FULL_PIN.fullmatch(main_sha)),
        "run_id_matches_formula": receipt.get("run_id") == expected_run_id and bool(expected_run_id),
        "required_strings": all(isinstance(receipt.get(key), str) and receipt.get(key).strip() for key in (
            "slug", "main_sha", "started", "finished", "outcome", "tool_version", "did", "run_id")),
        "origin_main_resolves": origin["exit"] == 0,
        "main_sha_is_ancestor": ancestor is not None and ancestor["exit"] == 0,
        "main_sha_object": obj_type["stdout"] if obj_type else "",
    }

    pin_checks = {
        "pins_env": pin_from_env == PIN_SPEC,
        "harness_default": harness_default == PIN_SPEC,
        "runner_default": runner_default == PIN_SPEC,
        "receipt": receipt.get("tool_version") == PIN_SPEC,
        "tools_md_contains_spec": PIN_SPEC in tools_row,
        "upstream_pins_env": upstream_from_env == "https://github.com/repowise-dev/repowise",
        "catalog_github": catalog_github == "https://github.com/repowise-dev/repowise",
        "catalog_github_allowed_shape": bool(quarantine.URL_RE.match(catalog_github)),
        "github_field_empty": github_field == "",
        "pin_field_empty": pin_field == "",
        "pin_field_is_40_hex": bool(FULL_PIN.fullmatch(pin_field)),
    }

    claims = []
    for phrase in ("27x", "36%", "89%", "49%", "3.5k", "50k"):
        if phrase in entry:
            claims.append(phrase)

    doc = {
        "eval_mode": "card-only",
        "slug": SLUG,
        "upstream_tree_fetched": False,
        "cloned": False,
        "installed": False,
        "repowise_executed": False,
        "download_bytes": 0,
        "prefetch": {
            "classify_kind": kind,
            "classify_reason": reason,
            "cli": cli,
            "quarantine_env_set": env_set,
            "default_slug_dir_present_before": slug_present,
            "worktree_root_refusal": worktree_refusal,
        },
        "card": {
            "integration_stage": card.get("integration_stage"),
            "tier_ceiling": card.get("tier_ceiling"),
            "intent": card.get("intent"),
            "potential": card.get("potential"),
            "uses": card.get("uses"),
            "features": card.get("features"),
            "non_goals": card.get("non_goals"),
            "next_gate": card.get("next_gate"),
            "catalog_tags": card.get("catalog_tags"),
            "evidence": card.get("evidence"),
            "risk_class_present": "risk_class" in card,
        },
        "pin_checks": pin_checks,
        "pin_checks_passed": sum(1 for ok in pin_checks.values() if ok),
        "pin_checks_total": len(pin_checks),
        "receipt_checks": receipt_checks,
        "receipt_checks_passed": sum(1 for ok in receipt_checks.values() if ok),
        "receipt_checks_total": len(receipt_checks),
        "receipt_file": file_fact(receipt_path),
        "smoke": {
            "root_delegates_to_harness": root_delegates,
            "harness_names_runner": harness_copies,
            "smoke_target_present": smoke_target,
            "runner_network_tokens": network_tokens,
            "pass_regex_in_runner": "Graph built|Hotspot|Score|healthy|file_nodes|\"score\"" in runner,
            "results_latest_present": results_latest.is_file(),
            "requires_docker_exec": "docker exec" in harness_text and "smoke-repowise:" in harness_text,
        },
        "fixture": {
            "files": fixture_files,
            "git_dir_present": git_dir.exists(),
            "pass_marker_counts": marker_hits,
            "pass_marker_total": sum(marker_hits.values()),
        },
        "catalog": {
            "tools_md_row": bool(tools_row),
            "tools_json_row": "repowise" in tool_names,
            "dedicated_entry_files": entry_name_hits,
            "entry_006_files": entry_006_files,
            "xpost_entry_006_present": entry.startswith("### Entry 006:"),
            "xpost_entry_006_chars": len(entry),
            "catalog_fit_file": catalog_fit.is_file(),
            "excluded": excluded,
            "env_registry_mentions": "repowise" in env_registry.lower(),
            "skill_paths": skill_hits,
            "skill_mentions": skill_mentions,
            "license_line": license_line,
            "license_file_read": False,
            "compare_present": (ROOT / "pipelines" / "smoke" / "context-tools-compare.md").is_file(),
        },
        "binary": {
            "on_path": which is not None,
            "cage_venv_bin_present": cage_bin.is_file(),
        },
        "i3_recheck_stored": i3_row,
        "i3_recheck_executed_this_lane": False,
        "risk": {
            "track": auto_raise.risk_track(card),
            "classify": auto_raise.classify_risk(card),
            "prose_hints": auto_raise.prose_hints(card),
            "prose_fallback_stops": auto_raise.prose_fallback_stops(card),
            "pipeline_role_hits": catalog_check.pipeline_role_hits(card),
        },
        "instruction_lint": {
            "card": lint_hits(untrusted, card_text),
            "entry_006": lint_hits(untrusted, entry),
            "neighbor_before_006": lint_hits(untrusted, neighbor),
        },
        "instruction_lines": {
            "entry_006": entry_lines,
            "neighbor_before_006": neighbor_lines,
            "card": card_lines,
        },
        "efficiency_claim_phrases_in_entry": claims,
        "efficiency_claims_measured": False,
        "files": {
            "pins": file_fact(pins_path),
            "runner": file_fact(ROOT / "examples" / "repowise" / "run-in-cage.sh"),
            "run_on_main": file_fact(ROOT / "eval" / "integrate" / SLUG / "run-on-main.sh"),
            "integrate_verdict": file_fact(ROOT / "eval" / "integrate" / SLUG / "VERDICT.json"),
            "compare": file_fact(ROOT / "pipelines" / "smoke" / "context-tools-compare.md"),
        },
    }

    # Four static contract legs. A leg is 1 only when every named check holds.
    legs = {
        "pin_agreement": all(pin_checks[key] for key in (
            "pins_env", "harness_default", "runner_default", "receipt", "tools_md_contains_spec",
            "upstream_pins_env", "catalog_github", "catalog_github_allowed_shape",
        )),
        "receipt_on_main": all(receipt_checks[key] for key in (
            "file", "run_kind_pipeline", "outcome_ok", "slug", "tool_version_matches_pin",
            "main_sha_40_hex", "run_id_matches_formula", "required_strings",
            "origin_main_resolves", "main_sha_is_ancestor",
        )),
        "smoke_wiring": bool(doc["smoke"]["root_delegates_to_harness"] and doc["smoke"]["harness_names_runner"]
                             and doc["smoke"]["pass_regex_in_runner"] and doc["smoke"]["requires_docker_exec"]),
        "fixture_present_unmarked": all(item["present"] for item in fixture_files)
        and not git_dir.exists() and doc["fixture"]["pass_marker_total"] == 0,
    }
    doc["smoke_contract_legs"] = legs
    doc["smoke_contract_legs_met"] = sum(1 for ok in legs.values() if ok)
    doc["smoke_contract_legs_total"] = len(legs)
    doc["intake"] = run_py(["scripts/catalog_intake_dedupe.py", catalog_github or SLUG])
    doc["supersede"] = run_py([
        "scripts/supersede_check.py",
        "--parts",
        "track=none,catalog=none,evaluate=none,integrate=none",
    ])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    OUT.write_text(text, encoding="utf-8")
    TRACE.parent.mkdir(parents=True, exist_ok=True)
    TRACE.write_text(text, encoding="utf-8")
    summary = {
        "classify": "%s %s" % (kind, reason),
        "legs": doc["smoke_contract_legs_met"],
        "receipt_ancestor_exit": None if ancestor is None else ancestor["exit"],
        "on_path": which is not None,
        "lint_card": len(doc["instruction_lint"]["card"]),
        "lint_entry": len(doc["instruction_lint"]["entry_006"]),
        "wrote": rel(OUT),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
