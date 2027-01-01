#!/usr/bin/env python3
"""Read-only card-only probe for codebase-memory-mcp.

Does not clone, download, install, or execute the upstream binary.
Does not call the prefetch CLI, so it does not discard a quarantine tree.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SLUG = "codebase-memory-mcp"
CARD_REL = f"data/stages/{SLUG}.json"
RECEIPT_REL = f"eval/integrate/{SLUG}/receipt.json"
EXAMPLE = Path("examples") / SLUG
FIXTURE_APP = EXAMPLE / "fixture" / "src" / "app.py"
SMOKE = EXAMPLE / "run-in-cage.sh"
PINS = EXAMPLE / "pins.env"
README = EXAMPLE / "README.md"
MAKEFILE = Path("harness") / "agent-cage" / "Makefile"
ROOT_MAKEFILE = Path("Makefile")
TOOLSET = Path("scripts") / "dolios_code_graph_215.py"
TOOLS = Path("data") / "tools.json"
SHADOW = Path("docs") / "ops" / "CBM-SHADOW-1107.md"
DECISION = Path("docs") / "evaluation" / "codebase-memory-vs-graphify.md"
OUT = Path("eval") / "evals" / SLUG / "results.json"
TRACE = Path("tmp") / "ops" / "eval" / "evals" / SLUG / "probe-trace.json"

LEGS = (
    "make_target",
    "smoke_contract",
    "fixture_greet",
    "receipt_valid",
    "catalog_row",
    "toolset_names_binary",
    "card_evidence_typed",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def path_kind(text: str) -> str:
    if not text:
        return "absent"
    low = text.replace("\\", "/")
    if low.startswith("/home/") or "/home/" in low:
        return "home"
    if low.startswith(str(ROOT)):
        return "worktree"
    return "other"


def git_ok(args: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return 127, "git-unavailable"
    err = (proc.stderr or "").strip().splitlines()
    out = (proc.stdout or "").strip().splitlines()
    line = (out or err or [""])[-1]
    # Never keep an absolute home path in the public result.
    if "/home/" in line:
        line = "path-redacted"
    return proc.returncode, line[:200]


def instruction_hits(path: Path) -> list[dict]:
    from dolioslib.untrusted_text import find_instruction_like

    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    hits = []
    for kind, snip in find_instruction_like(text, lint=False):
        clean = snip.replace("\n", " ")
        if "/home/" in clean:
            clean = "path-redacted"
        hits.append({"kind": kind, "snippet": clean[:80]})
    return hits


def main() -> int:
    os.chdir(ROOT)
    card = json.loads(Path(CARD_REL).read_text(encoding="utf-8"))
    tools = json.loads(TOOLS.read_text(encoding="utf-8"))
    row = next(
        (item for item in tools.get("tools", []) if isinstance(item, dict) and item.get("name") == SLUG),
        None,
    )
    from scripts.lane_prefetch import classify
    from scripts.quarantine_clone import default_root, root_refusal

    kind, reason, extra = classify(ROOT / CARD_REL)
    qroot = default_root()
    slug_dir = qroot / SLUG
    refusal = root_refusal(qroot)
    which = shutil.which(SLUG) or ""

    from scripts.catalog_apply_verdict import receipt_problem
    from scripts.catalog_auto_raise import hard_stops, prose_fallback_stops, risk_track
    from scripts.catalog_check import pipeline_role_hits, self_pipeline_problems

    receipt_problem_code = receipt_problem(card, ROOT, SLUG)
    receipt = {}
    if Path(RECEIPT_REL).is_file():
        receipt = json.loads(Path(RECEIPT_REL).read_text(encoding="utf-8"))
    main_sha = receipt.get("main_sha") if isinstance(receipt.get("main_sha"), str) else ""
    ancestor_rc, ancestor_line = (-1, "no-sha")
    if main_sha:
        ancestor_rc, ancestor_line = git_ok(["merge-base", "--is-ancestor", main_sha, "origin/main"])
    origin_rc, origin_line = git_ok(["rev-parse", "--verify", "--quiet", "origin/main^{commit}"])

    smoke_text = SMOKE.read_text(encoding="utf-8") if SMOKE.is_file() else ""
    pins_text = PINS.read_text(encoding="utf-8") if PINS.is_file() else ""
    app_text = FIXTURE_APP.read_text(encoding="utf-8") if FIXTURE_APP.is_file() else ""
    make_text = MAKEFILE.read_text(encoding="utf-8") if MAKEFILE.is_file() else ""
    root_make = ROOT_MAKEFILE.read_text(encoding="utf-8") if ROOT_MAKEFILE.is_file() else ""
    toolset_text = TOOLSET.read_text(encoding="utf-8") if TOOLSET.is_file() else ""
    evidence = card.get("evidence") if isinstance(card.get("evidence"), list) else []
    typed = [item for item in evidence if isinstance(item, str) and item.startswith(("make:", "receipt:", "path:", "probe:"))]
    full_pin = ""
    for line in pins_text.splitlines():
        if line.startswith("PINNED_COMMIT="):
            full_pin = line.split("=", 1)[1].strip()
    short_pin = ""
    if isinstance(row, dict) and isinstance(row.get("pinned_commit"), str):
        short_pin = row["pinned_commit"].strip()

    contract_names = ("index_repository", "list_projects", "search_code", "greet")
    legs = {
        "make_target": ("\nsmoke-codebase-memory:" in make_text or make_text.startswith("smoke-codebase-memory:"))
        and "smoke-codebase-memory" in root_make,
        "smoke_contract": all(name in smoke_text for name in contract_names),
        "fixture_greet": "def greet(" in app_text,
        "receipt_valid": receipt_problem_code is None,
        "catalog_row": isinstance(row, dict)
        and isinstance(row.get("github"), str)
        and row["github"].startswith("https://github.com/")
        and bool(short_pin),
        "toolset_names_binary": "codebase-memory-mcp" in toolset_text and "not axon" in toolset_text,
        "card_evidence_typed": any(isinstance(item, str) and item.startswith("make:") for item in evidence)
        and any(isinstance(item, str) and item.startswith("receipt:") for item in evidence),
    }
    met = sum(1 for name in LEGS if legs[name])
    example_files = [p for p in EXAMPLE.rglob("*") if p.is_file()]
    example_bytes = sum(p.stat().st_size for p in example_files)

    result = {
        "eval_mode": "card-only",
        "slug": SLUG,
        "upstream_tree_fetched": False,
        "cloned": False,
        "downloaded": False,
        "installed": False,
        "binary_executed": False,
        "smoke_executed": False,
        "prefetch_cli_ran": False,
        "prefetch": {"kind": kind, "reason": reason, "extra_empty": extra == ""},
        "card_github_field": isinstance(card.get("github"), str) and bool(card.get("github", "").strip()),
        "card_pin_field": isinstance(card.get("pin"), str) and bool(card.get("pin", "").strip()),
        "card_catalog_github": card.get("catalog_github") if isinstance(card.get("catalog_github"), str) else "",
        "card_integration_stage": card.get("integration_stage"),
        "card_tier_ceiling": card.get("tier_ceiling"),
        "card_intent": card.get("intent"),
        "card_evidence": evidence,
        "typed_evidence": typed,
        "tools_json_row": row is not None,
        "tools_json_pin": short_pin,
        "pins_env_full_pin": full_pin,
        "pin_prefix_match": bool(short_pin) and full_pin.startswith(short_pin),
        "quarantine_env_set": bool(os.environ.get("DOLIOS_QUARANTINE_DIR")),
        "quarantine_slug_present": slug_dir.exists(),
        "default_root_refused": bool(refusal),
        "binary_on_path": bool(which),
        "binary_path_kind": path_kind(which),
        "download_bytes": 0,
        "example_file_count": len(example_files),
        "example_bytes": example_bytes,
        "license_on_card": isinstance(card.get("license"), str) and bool(card.get("license", "").strip()),
        "license_file_in_example": any(p.name.upper().startswith("LICENSE") or p.name == "COPYING" for p in example_files),
        "recorded_binary_claim": "about 270 MB static ELF in pins.env; not measured this lane",
        "installer_block": "curl" in smoke_text and "install.sh" in smoke_text,
        "install_mode_line": "INSTALL_MODE=copy-or-install" in pins_text,
        "makefile_prefers_host_binary": "Prefer host binary" in make_text,
        "shadow_doc_bytes": SHADOW.stat().st_size if SHADOW.is_file() else 0,
        "shadow_doc_is_pointer": SHADOW.is_file() and "private ops checkout" in SHADOW.read_text(encoding="utf-8"),
        "decision_doc_present": DECISION.is_file(),
        "receipt_rel": RECEIPT_REL,
        "receipt_problem": receipt_problem_code,
        "receipt_sha256": sha256(ROOT / RECEIPT_REL) if Path(RECEIPT_REL).is_file() else "",
        "receipt_run_kind": receipt.get("run_kind"),
        "receipt_outcome": receipt.get("outcome"),
        "receipt_tool_version": receipt.get("tool_version"),
        "receipt_main_sha": main_sha,
        "receipt_sha_on_origin_main": ancestor_rc == 0,
        "origin_main_rc": origin_rc,
        "origin_main_line": origin_line,
        "ancestor_line": ancestor_line,
        "risk_track": risk_track(card),
        "hard_stops": [{"rule": rid, "detail": detail} for rid, detail in hard_stops(card, frozenset(), target="I3", mode="apply", root=ROOT)],
        "prose_fallback": prose_fallback_stops(card, frozenset(), "I3", ROOT),
        "pipeline_role_hits": pipeline_role_hits(card),
        "self_pipeline_problems": self_pipeline_problems(card.get("name") or SLUG, card),
        "catalog_fit_file": (ROOT / "eval" / "catalog-fit" / f"{SLUG}.json").is_file(),
        "legs": legs,
        "legs_met": met,
        "legs_total": len(LEGS),
        "met_threshold": met == len(LEGS),
        "instruction_hits": {
            CARD_REL: instruction_hits(Path(CARD_REL)),
            rel(SMOKE): instruction_hits(SMOKE),
            rel(README): instruction_hits(README),
            rel(PINS): instruction_hits(PINS),
            rel(DECISION): instruction_hits(DECISION),
        },
        "files": {
            rel(SMOKE): {"bytes": SMOKE.stat().st_size, "sha256": sha256(SMOKE)} if SMOKE.is_file() else None,
            rel(FIXTURE_APP): {"bytes": FIXTURE_APP.stat().st_size, "sha256": sha256(FIXTURE_APP)} if FIXTURE_APP.is_file() else None,
            rel(PINS): {"bytes": PINS.stat().st_size, "sha256": sha256(PINS)} if PINS.is_file() else None,
            rel(TOOLSET): {"bytes": TOOLSET.stat().st_size, "sha256": sha256(TOOLSET)} if TOOLSET.is_file() else None,
            RECEIPT_REL: {"bytes": Path(RECEIPT_REL).stat().st_size, "sha256": sha256(ROOT / RECEIPT_REL)} if Path(RECEIPT_REL).is_file() else None,
        },
    }
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    TRACE.parent.mkdir(parents=True, exist_ok=True)
    TRACE.write_text(text, encoding="utf-8")
    print(f"legs_met={met} legs_total={len(LEGS)} receipt_problem={receipt_problem_code} prefetch={kind}:{reason}")
    print(f"sha_on_main={ancestor_rc == 0} hard_stops={len(result['hard_stops'])} installer_block={result['installer_block']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
