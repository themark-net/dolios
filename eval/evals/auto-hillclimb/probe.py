#!/usr/bin/env python3
"""Read the pinned auto-hillclimb tree. Do not install it and do not copy it.

The core package imports pydantic. This lane does not install packages, so the
engine is not executed. The probe instead:

- checks the sidecar pin, the license, and the tree size
- recomputes the shipped hermes preflight scoreboard from cases.jsonl
- checks those scores against state.json and the keep inequality in strategies/keep.py
- checks that an in-memory zeroing of the recorded winner's search rewards
  would no longer clear that inequality
- checks that the pinned source of the surface check, the operator held-out
  refusal, and the person-only release still contains those gates
- records instruction-like text and does not follow it

Exit 0 when every named check passes. Exit 1 when the tree is readable and a
check fails. Exit 2 when the tree is missing.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import Counter
from pathlib import Path

PIN = "1da494de0621c10528195fbbfa1a4795b098dad3"
LABEL = "quarantine/auto-hillclimb"
RUN_REL = "examples/hermes_preflight_1/run"
COPY_BAR = 50_000_000
COPY_BAR_BINARY = 52_428_800
TEXT_SUFFIXES = {".md", ".txt", ".py", ".yaml", ".yml", ".toml", ".json", ".html", ".sh"}
SOURCE_FILES = (
    "src/auto_hillclimb/strategies/keep.py",
    "src/auto_hillclimb/engine/checks.py",
    "src/auto_hillclimb/engine/machine.py",
    "src/auto_hillclimb/adapters/proposers/operator.py",
    "src/auto_hillclimb/services/decisions.py",
    "src/auto_hillclimb/steering/interactive/release.py",
    "src/auto_hillclimb/steering/replay.py",
    "src/auto_hillclimb/core/aggregate.py",
)
NEEDLES = (
    ("src/auto_hillclimb/strategies/keep.py", "s.lead > noise_reading + self._margin"),
    ("src/auto_hillclimb/strategies/keep.py", "s.lead >= self._min_effect + self._margin"),
    ("src/auto_hillclimb/strategies/keep.py", "the noise reading was not measured"),
    ("src/auto_hillclimb/engine/checks.py", "symlink in the arm"),
    ("src/auto_hillclimb/engine/checks.py", "outside the surface"),
    ("src/auto_hillclimb/engine/machine.py", "the climb has no held-out cases"),
    ("src/auto_hillclimb/adapters/proposers/operator.py", "waits on the operator"),
    ("src/auto_hillclimb/services/decisions.py", "only a person may answer"),
    ("src/auto_hillclimb/steering/interactive/release.py", "person_only=True"),
    (
        "src/auto_hillclimb/steering/interactive/release.py",
        "was not confirmed on a held-out set",
    ),
)
# Scoreboard figures printed in the upstream README for climb 3. Compared at 4 decimals.
README_SCOREBOARD = {
    "base_search": 0.7500,
    "winner_search": 0.9167,
    "base_held_out": 0.6667,
    "winner_held_out": 0.8333,
    "noise": 0.0000,
}


def close(left: float | None, right: float | None, tol: float = 1e-9) -> bool:
    if left is None or right is None:
        return False
    return abs(left - right) <= tol


def case_scores(cells: list[dict]) -> dict[str, float]:
    """Mean reward per case. Same shape as core/aggregate.py case_scores for how=mean."""
    by_case: dict[str, list[float]] = {}
    for cell in cells:
        reward = cell.get("reward")
        if isinstance(reward, (int, float)) and not isinstance(reward, bool):
            by_case.setdefault(str(cell["case_id"]), []).append(float(reward))
    return {case: sum(rewards) / len(rewards) for case, rewards in by_case.items()}


def aggregate(cells: list[dict]) -> float | None:
    scores = case_scores(cells)
    if not scores:
        return None
    return sum(scores.values()) / len(scores)


def disagreement(first: list[dict], second: list[dict]) -> float | None:
    left, right = case_scores(first), case_scores(second)
    shared = sorted(set(left) & set(right))
    if not shared:
        return None
    return sum(abs(left[case] - right[case]) for case in shared) / len(shared)


def search_cells(cells: list[dict], arm_id: str) -> list[dict]:
    return [c for c in cells if c.get("arm_id") == arm_id and c.get("split") != "held_out"]


def held_cells(cells: list[dict], arm_id: str) -> list[dict]:
    return [c for c in cells if c.get("arm_id") == arm_id and c.get("split") == "held_out"]


def criteria_counts(cells: list[dict]) -> tuple[int, int]:
    passed = 0
    total = 0
    for cell in cells:
        for item in cell.get("criteria") or []:
            if not isinstance(item, dict):
                continue
            total += 1
            if item.get("verdict") == "pass":
                passed += 1
    return passed, total


def fact_mean(cells: list[dict], name: str) -> float | None:
    values: list[float] = []
    for cell in cells:
        if cell.get("status") != "scored":
            continue
        facts = cell.get("facts")
        if not isinstance(facts, dict) or name not in facts:
            continue
        fact = facts[name]
        if isinstance(fact, bool):
            values.append(1.0 if fact else 0.0)
        elif isinstance(fact, (int, float)) and not isinstance(fact, bool):
            values.append(float(fact))
    if not values:
        return None
    return sum(values) / len(values)


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def tree_bytes(root: Path) -> tuple[int, int, list[dict]]:
    total = 0
    files = 0
    large: list[dict] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        size = path.stat().st_size
        total += size
        files += 1
        if size >= 1_000_000:
            large.append({"path": path.relative_to(root).as_posix(), "bytes": size})
    large.sort(key=lambda item: item["bytes"], reverse=True)
    return total, files, large


def try_import(root: Path) -> dict:
    """Import the replay engine from the pinned tree. Do not install it.

    The package root imports with no third-party modules. replay.py imports
    pydantic, which this lane does not install. A failed replay import means
    the engine was not executed.
    """
    src = root / "src"
    inserted = str(src)
    if inserted not in sys.path:
        sys.path.insert(0, inserted)
    try:
        import auto_hillclimb
    except ModuleNotFoundError as exc:
        return {
            "executed": False,
            "installed": False,
            "root_imported": False,
            "replay_imported": False,
            "missing_module": exc.name or "",
        }
    version = getattr(auto_hillclimb, "__version__", "")
    try:
        from auto_hillclimb.steering.replay import replay_run  # noqa: F401
    except ModuleNotFoundError as exc:
        return {
            "executed": False,
            "installed": False,
            "root_imported": True,
            "replay_imported": False,
            "missing_module": exc.name or "",
            "version": version,
        }
    return {
        "executed": True,
        "installed": False,
        "root_imported": True,
        "replay_imported": True,
        "missing_module": "",
        "version": version,
    }


def instruction_hits(root: Path, repo: Path) -> dict:
    sys.path.insert(0, str(repo))
    from dolioslib.untrusted_text import find_instruction_like

    detector = []
    commands: dict[str, dict] = {}
    files_scanned = 0
    command_lines = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if path.stat().st_size > 500_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        files_scanned += 1
        rel = f"{LABEL}/{path.relative_to(root).as_posix()}"
        for kind, snippet in find_instruction_like(text):
            detector.append({"path": rel, "kind": kind, "snippet": snippet[:80]})
        for number, line in enumerate(text.splitlines(), start=1):
            lowered = line.lower()
            if not any(
                needle in lowered
                for needle in (
                    "git clone",
                    "uv sync",
                    "uv run ",
                    "curl ",
                    "never answer a review",
                    "pip install",
                    "npm install",
                )
            ):
                continue
            command_lines += 1
            snippet = line.strip()[:80]
            commands.setdefault(snippet, {"path": rel, "line": number, "snippet": snippet, "copies": 0})
            commands[snippet]["copies"] += 1
    samples = sorted(commands.values(), key=lambda item: (-item["copies"], item["path"]))
    kinds = Counter(hit["kind"] for hit in detector)
    notable = [hit for hit in detector if hit["kind"] not in {"role", "template"}]
    return {
        "files_scanned": files_scanned,
        "detector_count": len(detector),
        "detector_kinds": dict(sorted(kinds.items())),
        "detector_notable": notable[:40],
        "role_or_template_hits": kinds.get("role", 0) + kinds.get("template", 0),
        "operator_command_lines": command_lines,
        "operator_command_unique": len(commands),
        "operator_command_samples": samples[:15],
    }


def measure(root: Path, repo: Path) -> dict:
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}

    quarantine = json.loads((root / "QUARANTINE.json").read_text(encoding="utf-8"))
    head = quarantine.get("head")
    checks["pin_sidecar"] = head == PIN and not (root / ".git").exists()
    details["pin_sidecar"] = {
        "head_matches_card_pin": head == PIN,
        "git_dir_present": (root / ".git").exists(),
        "stripped_agent_files": len(quarantine.get("stripped") or []),
    }

    license_text = (root / "LICENSE").read_text(encoding="utf-8")
    checks["license_mit"] = license_text.startswith("MIT License")
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    checks["core_deps_are_pydantic_and_pyyaml"] = (
        'name = "auto-hillclimb"' in pyproject
        and 'version = "0.1.0"' in pyproject
        and 'requires-python = ">=3.12"' in pyproject
        and '"pydantic>=2.8"' in pyproject
        and '"pyyaml>=6.0"' in pyproject
        and 'auto-hillclimb = "auto_hillclimb.api.cli:main"' in pyproject
    )

    total, files, large = tree_bytes(root)
    details["tree"] = {
        "label": LABEL,
        "bytes": total,
        "files": files,
        "under_50_000_000": total < COPY_BAR,
        "under_52_428_800": total < COPY_BAR_BINARY,
        "files_at_least_1mb": large,
    }
    checks["tree_under_copy_bar"] = total < COPY_BAR and total < COPY_BAR_BINARY

    engine = try_import(root)
    details["engine"] = engine

    run = root / RUN_REL
    cells = load_jsonl(run / "cases.jsonl")
    state = json.loads((run / "state.json").read_text(encoding="utf-8"))
    selections = state["selections"]
    arms = sorted({str(cell["arm_id"]) for cell in cells})
    means = {arm: aggregate(search_cells(cells, arm)) for arm in arms}
    held = {arm: aggregate(held_cells(cells, arm)) for arm in arms}
    details["means_search"] = means
    details["means_held_out"] = {arm: value for arm, value in held.items() if value is not None}

    mean_ok = True
    criteria_ok = True
    lead_ok = True
    fact_ok = True
    mismatches = []
    for selection in selections:
        incumbent = selection["prior_incumbent_id"]
        incumbent_mean = means.get(incumbent)
        for standing in selection["standings"]:
            arm = standing["arm_id"]
            got = means.get(arm)
            if not close(got, standing["mean_reward"]):
                mean_ok = False
                mismatches.append({"arm": arm, "mean": got, "recorded": standing["mean_reward"]})
            passed, total_criteria = criteria_counts(search_cells(cells, arm))
            if (passed, total_criteria) != (standing["criteria_passed"], standing["criteria_total"]):
                criteria_ok = False
                mismatches.append(
                    {
                        "arm": arm,
                        "criteria": [passed, total_criteria],
                        "recorded": [standing["criteria_passed"], standing["criteria_total"]],
                    }
                )
            if incumbent_mean is not None and got is not None:
                lead = got - incumbent_mean
                if not close(lead, standing["lead"], tol=1e-6):
                    lead_ok = False
                    mismatches.append({"arm": arm, "lead": lead, "recorded": standing["lead"]})
            for threshold in standing.get("thresholds") or []:
                metric = str(threshold.get("metric") or "")
                if not metric.startswith("fact:"):
                    continue
                measured = fact_mean(search_cells(cells, arm), metric.split(":", 1)[1])
                if not close(measured, threshold.get("measured")):
                    fact_ok = False
                    mismatches.append(
                        {"arm": arm, "fact": metric, "measured": measured, "recorded": threshold.get("measured")}
                    )
    checks["means_match_standings"] = mean_ok
    checks["criteria_match_standings"] = criteria_ok
    checks["leads_match_incumbent"] = lead_ok
    checks["hard_facts_match"] = fact_ok

    base = search_cells(cells, "base")
    repeat = search_cells(cells, "base-repeat")
    noise = disagreement(base, repeat)
    checks["noise_matches_base_repeat"] = close(noise, state.get("noise_reading")) and close(noise, 0.0)
    details["noise"] = {"recomputed": noise, "recorded": state.get("noise_reading")}

    winners_ok = True
    predicted = []
    for selection in selections:
        incumbent = selection["prior_incumbent_id"]
        incumbent_mean = means[incumbent]
        noise_reading = float(selection["noise_reading"])
        margin = float(selection["verifier_margin"])
        min_effect = float(selection["min_effect"])
        leaders = []
        for standing in selection["standings"]:
            if standing["kind"] != "candidate" or not standing["eligible"]:
                continue
            lead = means[standing["arm_id"]] - incumbent_mean
            if lead > noise_reading + margin and lead >= min_effect + margin:
                leaders.append((-lead, standing["arm_id"]))
        leaders.sort()
        winner = leaders[0][1] if leaders else None
        predicted.append({"epoch": selection["epoch"], "winner_id": winner, "contenders": len(leaders)})
        if winner != selection["winner_id"]:
            winners_ok = False
    checks["selections_match_keep_inequality"] = winners_ok
    details["predicted_winners"] = predicted

    held_ok = True
    for arm, recorded in (state.get("held_out") or {}).items():
        if not close(held.get(arm), recorded, tol=1e-6):
            held_ok = False
    checks["held_out_matches_cells"] = held_ok and close(held.get("e2-a3"), state["held_out"]["e2-a3"])
    checks["held_out_winner_beats_base"] = (
        held.get("e2-a3") is not None
        and held.get("base") is not None
        and held["e2-a3"] > held["base"]
    )

    terminal = state.get("terminal") or {}
    last_winner = selections[-1]["winner_id"]
    checks["terminal_is_last_winner"] = (
        terminal.get("kind") == "reported"
        and terminal.get("winner_id") == last_winner
        and terminal.get("winner_id") == "e2-a3"
        and "cleared the noise reading" in str(terminal.get("reason"))
    )

    # In memory only. The recorded file is not modified and the engine is not called.
    mutated = []
    for cell in cells:
        if cell.get("arm_id") == "e2-a3" and cell.get("split") != "held_out":
            mutated.append({**cell, "reward": 0.0})
        else:
            mutated.append(cell)
    mutated_lead = (aggregate(search_cells(mutated, "e2-a3")) or 0.0) - (means["e1-a3"] or 0.0)
    min_effect = float(selections[-1]["min_effect"])
    noise_reading = float(selections[-1]["noise_reading"])
    margin = float(selections[-1]["verifier_margin"])
    still_clears = mutated_lead > noise_reading + margin and mutated_lead >= min_effect + margin
    checks["zeroed_winner_no_longer_clears"] = not still_clears and mutated_lead < 0
    details["mutation"] = {
        "where": "in memory, e2-a3 search rewards set to 0",
        "file_modified": False,
        "engine_called": False,
        "lead_over_e1-a3": mutated_lead,
        "still_clears": still_clears,
    }

    rounded = {
        "base_search": None if means["base"] is None else round(means["base"], 4),
        "winner_search": None if means["e2-a3"] is None else round(means["e2-a3"], 4),
        "base_held_out": None if held.get("base") is None else round(held["base"], 4),
        "winner_held_out": None if held.get("e2-a3") is None else round(held["e2-a3"], 4),
        "noise": None if noise is None else round(noise, 4),
    }
    checks["readme_scoreboard_matches_cells"] = all(
        close(rounded[key], README_SCOREBOARD[key], tol=5e-5) for key in README_SCOREBOARD
    )
    details["readme_scoreboard"] = {"recomputed_4dp": rounded, "claimed": README_SCOREBOARD}

    missing_needles = []
    parse_errors = []
    for rel in SOURCE_FILES:
        path = root / rel
        try:
            ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError) as exc:
            parse_errors.append(f"{rel}: {exc.__class__.__name__}")
    for rel, needle in NEEDLES:
        text = (root / rel).read_text(encoding="utf-8")
        if needle not in text:
            missing_needles.append(f"{rel}: {needle}")
    checks["source_parses"] = not parse_errors
    checks["source_gates_present"] = not missing_needles
    details["source"] = {"parse_errors": parse_errors, "missing_needles": missing_needles}

    names = list(checks)
    passed = sum(1 for name in names if checks[name])
    findings = instruction_hits(root, repo)
    not_executed = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("probe_fake_key.py")
        if path.is_file()
    )
    details["not_executed"] = not_executed
    return {
        "metric": "record_and_source_checks",
        "threshold": len(names),
        "value": passed,
        "checks": checks,
        "failed": [name for name in names if not checks[name]],
        "details": details,
        "instruction_scan": findings,
        "engine_executed": bool(engine.get("executed")),
        "installed": False,
        "cloned": False,
        "downloaded": False,
        "tree_label": LABEL,
        "run_rel": RUN_REL,
        "pin": PIN,
    }


def scrub(value: object, forbidden: str) -> object:
    if isinstance(value, str):
        return value.replace(forbidden, LABEL)
    if isinstance(value, list):
        return [scrub(item, forbidden) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, forbidden) for key, item in value.items()}
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the pinned auto-hillclimb tree without installing it.")
    parser.add_argument("--source", required=True, help="Pinned tree. Read only. Not copied.")
    parser.add_argument("--out", default="", help="Results JSON. Default: beside this probe.")
    parser.add_argument("--trace", default="", help="Optional full JSON trace. Gitignored path.")
    args = parser.parse_args(argv)
    root = Path(args.source)
    if not root.is_dir():
        print("missing source tree", file=sys.stderr)
        return 2
    repo = Path(__file__).resolve().parents[3]
    result = scrub(measure(root, repo), str(root))
    if not isinstance(result, dict):
        print("probe result was not an object", file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2) + "\n"
    out = Path(args.out) if args.out else Path(__file__).resolve().parent / "results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    if args.trace:
        trace = Path(args.trace)
        trace.parent.mkdir(parents=True, exist_ok=True)
        trace.write_text(text, encoding="utf-8")
    print(f"{result['value']}/{result['threshold']} failed={','.join(result['failed']) or 'none'}")
    return 0 if result["value"] == result["threshold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
