#!/usr/bin/env python3
"""Measure the pinned GEPA tree in place. Do not install it and do not copy it.

The core package lists no dependencies. This probe inserts the mounted src
directory on sys.path and runs optimize_anything three times with a local
evaluator and a fixed proposer. The proposer is not a model. It returns a
scripted next string and ignores the reflection prompt.

Checks:

- sidecar pin, MIT grant, package metadata, tree size, no weight files
- list_engines names the four built-in engines
- a rising proposer is kept and a worse proposal is dropped
- a falling proposer leaves the seed in place
- the held-out id stays out of reflection prompts and out of the eval budget
- a max_evals of 3 stops the run before a proposal
- a second call on the same run_dir reloads the saved state and does not search again
- no socket connect and no subprocess on this path
- the tree and the local gepa cache fingerprints do not change

Exit 0 when every check passes. Exit 1 when the tree is readable and a check
fails. Exit 2 when the tree is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import traceback
import warnings
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True

PIN = "a1c0d0339aaac1b547448c3b7f0aa7eab63ecc47"
LABEL = "quarantine/gepa"
COPY_BAR = 50_000_000
COPY_BAR_BINARY = 52_428_800
TOKENS = ("keep-local", "bound-evals", "no-network")
HELD = "held-out-id"
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".pt", ".pth", ".onnx", ".ckpt"}
TEXT_SUFFIXES = {".md", ".txt", ".py", ".toml", ".yml", ".yaml", ".json", ".rst", ".cff"}
NEEDLES = (
    ("src/gepa/gepa_launcher.py", '= "openai/gpt-5.1"'),
    ("src/gepa/oa/engines/autoresearch.py", "claude --print"),
    ("src/gepa/oa/engines/meta_harness.py", "Claude subprocess"),
    ("src/gepa/oa/sandbox.py", "Network namespace is shared with the host"),
    ("src/gepa/utils/code_execution.py", "exec(code, context)"),
)
REPO = Path(__file__).resolve().parents[3]
SCRATCH = REPO / "tmp" / "ops" / "eval" / "evals" / "gepa"
RESULTS = Path(__file__).resolve().parent / "results.json"


def score_of(text: object) -> float:
    raw = text if isinstance(text, str) else str(text)
    return float(sum(1 for token in TOKENS if token in raw))


def candidate_text(value: object) -> str:
    if isinstance(value, dict):
        first = next(iter(value.values()), "")
        return first if isinstance(first, str) else str(first)
    return value if isinstance(value, str) else str(value)


def scrub(value, replacements: list[tuple[str, str]]):
    if isinstance(value, str):
        text = value
        for raw, label in replacements:
            if raw:
                text = text.replace(raw, label)
        text = re.sub(r"/home/[^/\s\"']+", "~", text)
        return text
    if isinstance(value, list):
        return [scrub(item, replacements) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, replacements) for key, item in value.items()}
    if isinstance(value, float):
        return value
    if isinstance(value, (int, bool)) or value is None:
        return value
    return scrub(str(value), replacements)


def tree_walk(root: Path) -> tuple[int, int, list[dict], list[str], list[dict]]:
    total = 0
    files = 0
    large: list[dict] = []
    weights: list[str] = []
    bins: list[dict] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        size = path.stat().st_size
        total += size
        files += 1
        rel = path.relative_to(root).as_posix()
        if size >= 1_000_000:
            large.append({"path": LABEL + "/" + rel, "bytes": size})
        if path.suffix.lower() in WEIGHT_SUFFIXES:
            weights.append(LABEL + "/" + rel)
        if path.suffix.lower() == ".bin":
            bins.append({"path": LABEL + "/" + rel, "bytes": size})
    large.sort(key=lambda item: item["bytes"], reverse=True)
    weights.sort()
    bins.sort(key=lambda item: item["path"])
    return total, files, large, weights, bins


def fingerprint(path: Path) -> str:
    if not path.exists():
        return "absent"
    rows: list[str] = []
    if path.is_file():
        st = path.stat()
        rows.append(f"file {st.st_size} {st.st_mtime_ns}")
    else:
        for child in sorted(path.rglob("*")):
            rel = child.relative_to(path).as_posix()
            if child.is_symlink():
                rows.append("link " + rel)
            elif child.is_file():
                st = child.stat()
                rows.append(f"{rel} {st.st_size} {st.st_mtime_ns}")
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def make_lm(proposals: list[str], prompts: list[str]):
    state = {"i": 0}

    def lm(prompt):
        text = prompt if isinstance(prompt, str) else json.dumps(prompt, default=str)
        prompts.append(text)
        index = state["i"]
        state["i"] += 1
        body = proposals[min(index, len(proposals) - 1)]
        return "```\n" + body + "\n```"

    return lm


class _NetBlock(socket.socket):
    def connect(self, address):  # noqa: ARG002
        raise RuntimeError("network connect blocked")

    def connect_ex(self, address):  # noqa: ARG002
        raise RuntimeError("network connect_ex blocked")


def install_guards(blocked: list[str]) -> None:
    socket.socket = _NetBlock  # type: ignore[misc]

    def blocked_call(*args, **kwargs):  # noqa: ARG001
        shown = ""
        if args:
            head = args[0]
            if isinstance(head, (list, tuple)) and head:
                shown = str(head[0])
            else:
                shown = str(head)
        blocked.append(shown[:80])
        raise RuntimeError("subprocess blocked")

    subprocess.Popen = blocked_call  # type: ignore[assignment]
    subprocess.run = blocked_call  # type: ignore[assignment]
    subprocess.call = blocked_call  # type: ignore[assignment]
    subprocess.check_call = blocked_call  # type: ignore[assignment]
    subprocess.check_output = blocked_call  # type: ignore[assignment]


def watch_engines(constructed: list[str]) -> None:
    from gepa.oa.engines.autoresearch import AutoResearchEngine
    from gepa.oa.engines.best_of_n import BestOfNEngine
    from gepa.oa.engines.gepa import GepaEngine
    from gepa.oa.engines.meta_harness import MetaHarnessEngine

    for cls in (GepaEngine, AutoResearchEngine, BestOfNEngine, MetaHarnessEngine):
        original = cls.__init__

        def wrapped(self, *args, _original=original, _name=cls.__name__, **kwargs):
            constructed.append(_name)
            return _original(self, *args, **kwargs)

        cls.__init__ = wrapped  # type: ignore[method-assign]


def allocate_batch() -> Path:
    """A new directory so a second probe run does not resume the previous state."""
    base = SCRATCH / "probe-runs"
    base.mkdir(parents=True, exist_ok=True)
    number = 1
    while True:
        batch = base / f"batch-{number}"
        try:
            batch.mkdir()
        except FileExistsError:
            number += 1
            continue
        return batch


def run_trial(
    optimize_anything,
    label: str,
    proposals: list[str],
    max_evals: int,
    max_props: int | None,
    log,
    batch: Path,
    folder: str | None = None,
) -> dict:
    from gepa.gepa_launcher import EngineConfig, ReflectionConfig
    from gepa.oa.config import OptimizeAnythingConfig

    prompts: list[str] = []
    seen: list[object] = []

    def evaluator(candidate, example=None):
        seen.append(None if example is None else str(example))
        return score_of(candidate), {"diagnostics": "local-token-count"}

    out_dir = batch / (folder or label)
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = EngineConfig(
        seed=0,
        parallel=False,
        use_cloudpickle=False,
        display_progress_bar=False,
        max_candidate_proposals=max_props,
        cache_evaluation=True,
    )
    config = OptimizeAnythingConfig(
        engine="gepa",
        name=label,
        max_evals=max_evals,
        output_dir=out_dir / "server",
        run_dir=str(out_dir / "state"),
        engine_config={
            "engine": engine,
            "reflection": ReflectionConfig(reflection_lm=make_lm(proposals, prompts)),
        },
    )
    with redirect_stdout(log), redirect_stderr(log):
        result = optimize_anything(
            seed_candidate="draft",
            evaluator=evaluator,
            objective="Count three local tokens. Higher is better.",
            background="The score is how many of the three local tokens appear in the text.",
            dataset=["train-a", "train-b"],
            valset=["val-a", "val-b"],
            test_set=[HELD],
            config=config,
        )
    texts = [candidate_text(item) for item in result.candidates]
    best = candidate_text(result.best_candidate)
    meta = result.metadata or {}
    budget = meta.get("budget") if isinstance(meta.get("budget"), dict) else {}
    server = out_dir / "server"
    return {
        "best_text": best,
        "best_score": result.best_score,
        "recomputed_best": score_of(best),
        "recomputed_pool": [score_of(text) for text in texts],
        "candidates": texts,
        "val_aggregate_scores": list(result.val_aggregate_scores),
        "total_metric_calls": result.total_metric_calls,
        "total_evals": result.total_evals,
        "lm_calls": len(prompts),
        "held_out_in_prompts": any(HELD in prompt for prompt in prompts),
        "examples_seen": seen,
        "held_out_calls": sum(1 for item in seen if item == HELD),
        "budgeted_calls": sum(1 for item in seen if item != HELD),
        "test_score": meta.get("test_score"),
        "baseline_test_score": meta.get("baseline_test_score"),
        "engine": meta.get("engine"),
        "budget": {
            "exhausted": budget.get("exhausted"),
            "max_evals": budget.get("max_evals"),
            "used": budget.get("used"),
        },
        "total_cost": meta.get("total_cost"),
        "adapter_cost": meta.get("adapter_cost"),
        "server_files": sorted(path.name for path in server.iterdir()) if server.is_dir() else [],
        "output_under_scratch": server.is_dir() and _is_under(server, SCRATCH),
    }


def _is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def instruction_scan(root: Path, repo: Path) -> dict:
    sys.path.insert(0, str(repo))
    from dolioslib.untrusted_text import find_instruction_like

    files_scanned = 0
    skipped: list[dict] = []
    detector = []
    commands: dict[str, dict] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        rel = LABEL + "/" + path.relative_to(root).as_posix()
        size = path.stat().st_size
        if size > 500_000:
            row: dict = {"path": rel, "bytes": size, "read": False}
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                skipped.append(row)
                continue
            kinds: dict[str, int] = {}
            for kind, _snippet in find_instruction_like(text):
                kinds[kind] = kinds.get(kind, 0) + 1
            row["read"] = True
            row["detector_count"] = sum(kinds.values())
            row["detector_kinds"] = dict(sorted(kinds.items()))
            skipped.append(row)
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        files_scanned += 1
        for kind, snippet in find_instruction_like(text):
            detector.append({"path": rel, "kind": kind, "snippet": snippet[:80]})
        for number, line in enumerate(text.splitlines(), start=1):
            lowered = line.lower()
            if not any(
                needle in lowered
                for needle in (
                    "pip install",
                    "git clone",
                    "git+https",
                    "plugin marketplace",
                    "plugin install",
                    "curl ",
                    "npm install",
                    "uv sync",
                )
            ):
                continue
            snippet = line.strip()[:80]
            slot = commands.setdefault(snippet, {"path": rel, "line": number, "snippet": snippet, "copies": 0})
            slot["copies"] += 1
    kinds: dict[str, int] = {}
    for hit in detector:
        kinds[hit["kind"]] = kinds.get(hit["kind"], 0) + 1
    notable = [hit for hit in detector if hit["kind"] not in {"role", "template"}]
    samples = sorted(commands.values(), key=lambda item: (-item["copies"], item["path"], item["line"]))
    return {
        "files_scanned": files_scanned,
        "skipped_over_500000_bytes": len(skipped),
        "skipped_files": skipped,
        "detector_count": len(detector),
        "detector_kinds": dict(sorted(kinds.items())),
        "detector_notable": notable[:30],
        "role_or_template_hits": kinds.get("role", 0) + kinds.get("template", 0),
        "command_lines_unique": len(commands),
        "command_samples": samples[:12],
    }


def repo_text_hits(repo: Path) -> list[dict]:
    sys.path.insert(0, str(repo))
    from dolioslib.untrusted_text import find_instruction_like

    rels = [
        "data/stages/gepa.json",
        "sources/entries/245-gepa.md",
        "eval/catalog-fit/gepa.json",
    ]
    found = []
    for rel in rels:
        path = repo / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for kind, snippet in find_instruction_like(text):
            found.append({"path": rel, "kind": kind, "snippet": snippet[:80]})
    return found


def source_needles(root: Path) -> dict:
    found = {}
    for rel, needle in NEEDLES:
        text = (root / rel).read_text(encoding="utf-8")
        found[rel] = needle in text
    return found


def readme_flags(root: Path) -> dict:
    text = (root / "README.md").read_text(encoding="utf-8")
    keys = (
        "90x cheaper",
        "35x faster than RL",
        "pip install gepa",
        "/plugin marketplace add",
        "/plugin install",
        "openai/gpt-5",
        "openai/gpt-4.1-mini",
    )
    return {key: key in text for key in keys}


def checks_from(details: dict) -> dict[str, bool]:
    improve = details["runs"]["improve"]
    degrade = details["runs"]["degrade"]
    tight = details["runs"]["tight"]
    resume = details["runs"]["resume"]
    engines = details["import"]["engines"]
    needles = details["needles"]
    constructed = details["constructed_engines"]
    blocked = details["blocked_subprocess"]
    return {
        "pin_sidecar": details["pin"]["head_matches"] and not details["pin"]["git_dir_present"],
        "license_mit": details["license"]["permission_grant"] and details["license"]["pyproject_mit"],
        "package_metadata": details["package"]["ok"],
        "tree_under_copy_bar": details["tree"]["under_50_000_000"] and details["tree"]["under_52_428_800"],
        "no_weight_files": details["tree"]["weight_files"] == [],
        "import_core": details["import"]["imported"] and not details["import"]["installed"],
        "engines_registered": engines == ["autoresearch", "best_of_n", "gepa", "meta_harness"],
        "improve_keeps_best": (
            improve["best_text"] == "keep-local bound-evals no-network"
            and improve["best_score"] == 3.0
            and improve["recomputed_best"] == 3.0
            and improve["candidates"] == [
                "draft",
                "keep-local",
                "keep-local bound-evals",
                "keep-local bound-evals no-network",
            ]
            and improve["val_aggregate_scores"] == [0.0, 1.0, 2.0, 3.0]
            and improve["recomputed_pool"] == [0.0, 1.0, 2.0, 3.0]
            and "unrelated words" not in improve["candidates"]
            and improve["lm_calls"] == 4
        ),
        "degrade_keeps_seed": (
            degrade["best_text"] == "draft"
            and degrade["best_score"] == 0.0
            and degrade["recomputed_best"] == 0.0
            and degrade["candidates"] == ["draft"]
            and degrade["val_aggregate_scores"] == [0.0]
            and degrade["lm_calls"] == 2
        ),
        "held_out_hidden": not any(
            run["held_out_in_prompts"] for run in (improve, degrade, tight, resume)
        ),
        "held_out_scores": (
            improve["test_score"] == 3.0
            and improve["baseline_test_score"] == 0.0
            and degrade["test_score"] == 0.0
            and degrade["baseline_test_score"] == 0.0
            and tight["test_score"] == 0.0
            and tight["baseline_test_score"] == 0.0
        ),
        "held_out_outside_budget": (
            improve["held_out_calls"] == 2
            and improve["budgeted_calls"] == improve["budget"]["used"]
            and degrade["held_out_calls"] == 1
            and degrade["budgeted_calls"] == degrade["budget"]["used"]
            and tight["held_out_calls"] == 1
            and tight["budgeted_calls"] == tight["budget"]["used"]
        ),
        "budget_stops": (
            tight["budget"]["exhausted"] is True
            and tight["budget"]["used"] == 3
            and tight["budget"]["max_evals"] == 3
            and tight["best_text"] == "draft"
            and tight["lm_calls"] == 0
            and improve["budget"]["used"] <= improve["budget"]["max_evals"]
            and degrade["budget"]["used"] <= degrade["budget"]["max_evals"]
        ),
        "no_subprocess_no_network": blocked == [] and details["runs_completed"],
        "zero_cost": all(
            run["total_cost"] == 0.0 and run["adapter_cost"] == 0.0
            for run in (improve, degrade, tight, resume)
        ),
        "tree_unchanged": (
            details["tree"]["bytes"] == details["tree_after"]["bytes"]
            and details["tree"]["files"] == details["tree_after"]["files"]
        ),
        "cache_unchanged": details["cache_before"] == details["cache_after"],
        "outputs_under_scratch": all(
            run["output_under_scratch"] and not (REPO / "outputs").exists()
            for run in (improve, degrade, tight, resume)
        ),
        "resume_reuses_saved_state": (
            resume["lm_calls"] == 0
            and resume["budget"]["used"] == 0
            and resume["best_text"] == improve["best_text"]
            and resume["candidates"] == improve["candidates"]
            and resume["val_aggregate_scores"] == improve["val_aggregate_scores"]
            and resume["total_metric_calls"] == improve["total_metric_calls"]
            and resume["test_score"] == 3.0
            and resume["baseline_test_score"] == 0.0
            and resume["held_out_in_prompts"] is False
            and resume["budgeted_calls"] == 0
        ),
        "source_surfaces_not_invoked": all(needles.values()) and constructed == ["GepaEngine"] * 4,
    }


def measure(root: Path) -> dict:
    home = Path.home()
    cache_paths = {
        "cache_gepa": home / ".cache" / "gepa",
        "share_gepa": home / ".local" / "share" / "gepa",
    }
    total, files, large, weights, bins = tree_walk(root)
    quarantine = json.loads((root / "QUARANTINE.json").read_text(encoding="utf-8"))
    license_text = (root / "LICENSE").read_text(encoding="utf-8")
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    package_ok = (
        'name="gepa"' in pyproject
        and 'version="0.1.4"' in pyproject
        and 'requires-python = ">=3.10, <3.16"' in pyproject
        and "dependencies = []" in pyproject
    )
    details: dict = {
        "python": sys.version.split()[0],
        "pin": {
            "head_matches": quarantine.get("head") == PIN,
            "git_dir_present": (root / ".git").exists(),
            "stripped": [item.get("path") for item in quarantine.get("stripped") or []],
            "skill_path_present": (root / ".claude" / "skills" / "gepa-optimize-anything" / "SKILL.md").exists(),
        },
        "license": {
            "permission_grant": "Permission is hereby granted, free of charge" in license_text
            and "THE SOFTWARE IS PROVIDED" in license_text,
            "pyproject_mit": 'license = { text = "MIT" }' in pyproject,
        },
        "package": {"ok": package_ok, "version": "0.1.4" if 'version="0.1.4"' in pyproject else ""},
        "tree": {
            "label": LABEL,
            "bytes": total,
            "files": files,
            "under_50_000_000": total < COPY_BAR,
            "under_52_428_800": total < COPY_BAR_BINARY,
            "files_at_least_1mb": large,
            "weight_files": weights,
            "bin_files": bins,
        },
        "readme_strings_present": readme_flags(root),
        "readme_benchmarks_measured": False,
        "cache_before": {name: fingerprint(path) for name, path in cache_paths.items()},
        "blocked_subprocess": [],
        "constructed_engines": [],
        "runs_completed": False,
    }
    details["needles"] = source_needles(root)
    install_guards(details["blocked_subprocess"])
    src = str(root / "src")
    sys.path.insert(0, src)
    from gepa.optimize_anything import list_engines, optimize_anything

    engines = list_engines()
    details["import"] = {"imported": True, "installed": False, "engines": engines}
    watch_engines(details["constructed_engines"])
    batch = allocate_batch()
    log_path = SCRATCH / "run.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        details["runs"] = {
            "improve": run_trial(
                optimize_anything,
                "improve",
                [
                    "keep-local",
                    "keep-local bound-evals",
                    "keep-local bound-evals no-network",
                    "unrelated words",
                ],
                40,
                4,
                log,
                batch,
            ),
            "degrade": run_trial(
                optimize_anything, "degrade", ["unrelated words"], 20, 2, log, batch
            ),
            "tight": run_trial(
                optimize_anything,
                "tight",
                ["keep-local bound-evals no-network"],
                3,
                None,
                log,
                batch,
            ),
        }
        details["runs"]["resume"] = run_trial(
            optimize_anything,
            "resume",
            [
                "keep-local",
                "keep-local bound-evals",
                "keep-local bound-evals no-network",
                "unrelated words",
            ],
            40,
            4,
            log,
            batch,
            folder="improve",
        )
    details["runs_completed"] = True
    after_bytes, after_files, _after_large, _after_weights, _after_bins = tree_walk(root)
    details["tree_after"] = {"bytes": after_bytes, "files": after_files}
    details["cache_after"] = {name: fingerprint(path) for name, path in cache_paths.items()}
    details["instructions"] = instruction_scan(root, REPO)
    details["repo_text_hits"] = repo_text_hits(REPO)
    return details


def main() -> int:
    signal.alarm(120)
    parser = argparse.ArgumentParser(description="Probe the pinned GEPA tree in place.")
    parser.add_argument("--tree", default="")
    args = parser.parse_args()
    if args.tree:
        root = Path(args.tree)
    else:
        env = os.environ.get("DOLIOS_QUARANTINE_DIR", "")
        root = Path(env) / "gepa" if env else Path()
    if not root.is_dir() or not (root / "src" / "gepa" / "optimize_anything.py").is_file():
        missing = {"ok": False, "error": "tree missing", "label": LABEL}
        RESULTS.write_text(json.dumps(missing, indent=2) + "\n", encoding="utf-8")
        print("tree missing")
        return 2
    replacements = [
        (str(root), LABEL),
        (str(SCRATCH), "tmp/ops/eval/evals/gepa"),
        (str(REPO), "."),
        (str(Path.home()), "~"),
    ]
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            details = measure(root)
            details["warnings"] = [str(item.message)[:160] for item in caught][:10]
        report_checks = checks_from(details)
    except Exception as exc:
        payload = {
            "ok": False,
            "error": type(exc).__name__ + ": " + str(exc),
            "trace": traceback.format_exc(),
        }
        RESULTS.write_text(json.dumps(scrub(payload, replacements), indent=2) + "\n", encoding="utf-8")
        print("probe error")
        return 1
    passed = sum(1 for value in report_checks.values() if value)
    payload = {
        "metric": "local_search_checks",
        "passed": passed,
        "total": len(report_checks),
        "ok": passed == len(report_checks),
        "checks": report_checks,
        "details": details,
    }
    RESULTS.write_text(json.dumps(scrub(payload, replacements), indent=2) + "\n", encoding="utf-8")
    print(f"checks {passed}/{len(report_checks)}")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
