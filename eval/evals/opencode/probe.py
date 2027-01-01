#!/usr/bin/env python3
"""Card-only measurement for the OpenCode catalog card.

Reads files already in this worktree. Does not clone, download, install, or
execute the opencode binary. Does not run make smoke targets. Does not write
a stage card.

Exit 0: the card is readable and i0_exit_legs equals the three leg booleans.
Exit 2: the stage card is missing or not an object.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
METRIC = "i0_exit_legs"
THRESHOLD = 3
SOURCE = "https://github.com/anomalyco/opencode"
CARD_REL = "data/stages/opencode.json"
PIN_RE_LEN = 40

SCAN_RELS = (
    "data/stages/opencode.json",
    "bootstrap/opencode/README.md",
    "bootstrap/opencode/manifest.json",
    "examples/opencode-ollama/README.md",
    "examples/opencode-cage/README.md",
    "examples/opencode-ollama/smoke.sh",
    "examples/opencode-cage/smoke.sh",
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_bytes(root: Path, rel: str) -> bytes | None:
    path = root / rel
    if not path.is_file():
        return None
    return path.read_bytes()


def _read(root: Path, rel: str) -> str | None:
    raw = _read_bytes(root, rel)
    if raw is None:
        return None
    return raw.decode("utf-8", errors="replace")


def _file_fact(root: Path, rel: str) -> dict:
    raw = _read_bytes(root, rel)
    if raw is None:
        return {"rel": rel, "present": False}
    return {"rel": rel, "present": True, "bytes": len(raw), "sha256": _sha(raw)}


def _pin_bare(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    return len(text) == PIN_RE_LEN and all(ch in "0123456789abcdef" for ch in text)


def _tools_row(doc: object) -> bool:
    tools = doc.get("tools") if isinstance(doc, dict) else None
    if not isinstance(tools, list):
        return False
    for row in tools:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        github = row.get("github")
        if name in ("OpenCode", "opencode"):
            return True
        if isinstance(github, str) and github.rstrip("/").lower().endswith("anomalyco/opencode"):
            return True
    return False


def _tools_md_row(text: str) -> bool:
    for line in text.splitlines():
        cell = line.strip()
        if cell.startswith("| **OpenCode** |") or cell.startswith("| OpenCode |"):
            return True
    return False


def _entry_hits(root: Path) -> list[str]:
    entries = root / "sources" / "entries"
    if not entries.is_dir():
        return []
    needle = "anomalyco/opencode"
    found = []
    for path in sorted(entries.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if needle in text:
            found.append(path.relative_to(root).as_posix())
    return found


def _watch_row(doc: object) -> dict | None:
    projects = doc.get("projects") if isinstance(doc, dict) else None
    if not isinstance(projects, list):
        return None
    for row in projects:
        if not isinstance(row, dict):
            continue
        url = row.get("url")
        if isinstance(url, str) and url.rstrip("/").lower().endswith("anomalyco/opencode"):
            coverage = row.get("coverage") if isinstance(row.get("coverage"), dict) else {}
            return {
                "name": row.get("name") if isinstance(row.get("name"), str) else "",
                "verdict": row.get("verdict") if isinstance(row.get("verdict"), str) else "",
                "coverage": {
                    "track": coverage.get("track"),
                    "catalog": coverage.get("catalog"),
                    "evaluate": coverage.get("evaluate"),
                    "integrate": coverage.get("integrate"),
                },
            }
    return None


def _harness(doc: object) -> dict:
    rows = doc.get("harnesses") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        rows = doc if isinstance(doc, list) else []
    for row in rows:
        if isinstance(row, dict) and row.get("id") == "opencode":
            return {
                "present": True,
                "status": row.get("status") if isinstance(row.get("status"), str) else "",
                "github_null": row.get("github") is None,
                "catalog_null": row.get("catalog") is None,
                "role": row.get("role") if isinstance(row.get("role"), str) else "",
            }
    return {"present": False}


def _instruction_hits(root: Path) -> list[dict]:
    from dolioslib.untrusted_text import find_instruction_like

    hits = []
    for rel in SCAN_RELS:
        text = _read(root, rel)
        if text is None:
            continue
        for kind, snip in find_instruction_like(text, lint=True):
            if "/home/" in snip:
                snip = "[redacted-home-path]"
            hits.append({"rel": rel, "kind": kind, "snippet": snip[:80]})
    return hits


def _contains(root: Path, rel: str, needle: str) -> bool:
    text = _read(root, rel)
    return text is not None and needle in text


def _make_target(text: str, name: str) -> bool:
    """True when a Makefile rule name is exactly name, not a name-body sibling."""
    return any(line.split(":", 1)[0].strip() == name for line in text.splitlines())


def measure(root: Path) -> tuple[dict, int]:
    card_text = _read(root, CARD_REL)
    if card_text is None:
        return {
            "metric": METRIC,
            "threshold": THRESHOLD,
            "i0_exit_legs": 0,
            "consistent": False,
            "error": "missing-card",
            "eval_mode": "card-only",
            "binary_executed": False,
            "installed": False,
            "cloned": False,
        }, 2
    try:
        card = json.loads(card_text)
    except json.JSONDecodeError:
        return {
            "metric": METRIC,
            "threshold": THRESHOLD,
            "i0_exit_legs": 0,
            "consistent": False,
            "error": "card-not-json",
            "eval_mode": "card-only",
            "binary_executed": False,
            "installed": False,
            "cloned": False,
        }, 2
    if not isinstance(card, dict):
        return {
            "metric": METRIC,
            "threshold": THRESHOLD,
            "i0_exit_legs": 0,
            "consistent": False,
            "error": "card-not-object",
            "eval_mode": "card-only",
            "binary_executed": False,
            "installed": False,
            "cloned": False,
        }, 2

    tools_text = _read(root, "data/tools.json")
    tools_doc: object = None
    if tools_text is not None:
        try:
            tools_doc = json.loads(tools_text)
        except json.JSONDecodeError:
            tools_doc = None
    tools_md = _read(root, "TOOLS.md") or ""
    entry_hits = _entry_hits(root)
    catalog_row = bool(
        (tools_doc is not None and _tools_row(tools_doc))
        or _tools_md_row(tools_md)
        or entry_hits
    )
    pin_ok = _pin_bare(card.get("pin"))
    slug_receipt = (root / "eval" / "integrate" / "opencode" / "receipt.json").is_file()
    legs = {
        "pin_bare_40_hex": pin_ok,
        "catalog_row": catalog_row,
        "slug_receipt": slug_receipt,
    }
    score = sum(1 for ok in legs.values() if ok)

    bakeoff_rel = "pipelines/dogfood/hermes-bakeoff/results.json"
    bakeoff_text = _read(root, bakeoff_rel)
    bakeoff: dict = {"present": False}
    if bakeoff_text is not None:
        try:
            doc = json.loads(bakeoff_text)
        except json.JSONDecodeError:
            doc = None
        if isinstance(doc, dict):
            meta = doc.get("meta") if isinstance(doc.get("meta"), dict) else {}
            summary = doc.get("summary") if isinstance(doc.get("summary"), dict) else {}
            base = summary.get("baseline") if isinstance(summary.get("baseline"), dict) else {}
            hermes = summary.get("hermes") if isinstance(summary.get("hermes"), dict) else {}
            bakeoff = {
                "present": True,
                "rel": bakeoff_rel,
                "opencode_version": meta.get("opencode_version") if isinstance(meta.get("opencode_version"), str) else "",
                "baseline_driver": meta.get("baseline_driver") if isinstance(meta.get("baseline_driver"), str) else "",
                "bakeoff_verdict": doc.get("verdict") if isinstance(doc.get("verdict"), str) else "",
                "baseline_n": base.get("n") if isinstance(base.get("n"), int) else None,
                "baseline_n_pass": base.get("n_pass") if isinstance(base.get("n_pass"), int) else None,
                "baseline_attempts": base.get("attempts") if isinstance(base.get("attempts"), int) else None,
                "baseline_valid": base.get("valid") if isinstance(base.get("valid"), int) else None,
                "hermes_n_pass": hermes.get("n_pass") if isinstance(hermes.get("n_pass"), int) else None,
                "hermes_n": hermes.get("n") if isinstance(hermes.get("n"), int) else None,
            }

    harness2_rel = "pipelines/dogfood/harness2-local/receipt.json"
    harness2_pin = ""
    harness2_text = _read(root, harness2_rel)
    if harness2_text is not None:
        try:
            hdoc = json.loads(harness2_text)
        except json.JSONDecodeError:
            hdoc = None
        if isinstance(hdoc, dict):
            pins = hdoc.get("pins") if isinstance(hdoc.get("pins"), dict) else {}
            pin = pins.get("opencode")
            if isinstance(pin, str):
                harness2_pin = pin
    card_pin = card.get("pin") if isinstance(card.get("pin"), str) else ""

    watch_text = _read(root, "data/supersede-watchlist.json")
    watch = None
    if watch_text is not None:
        try:
            watch = _watch_row(json.loads(watch_text))
        except json.JSONDecodeError:
            watch = None

    harness_text = _read(root, "data/harnesses.json")
    harness = {"present": False}
    if harness_text is not None:
        try:
            harness = _harness(json.loads(harness_text))
        except json.JSONDecodeError:
            harness = {"present": False}

    manifest_text = _read(root, "bootstrap/opencode/manifest.json")
    manifest = {"present": False}
    if manifest_text is not None:
        try:
            man = json.loads(manifest_text)
        except json.JSONDecodeError:
            man = None
        if isinstance(man, dict):
            excluded = man.get("not_included")
            names = excluded if isinstance(excluded, list) else []
            manifest = {
                "present": True,
                "primary_cli": man.get("primary_cli") if isinstance(man.get("primary_cli"), str) else "",
                "secondary_cli": man.get("secondary_cli") if isinstance(man.get("secondary_cli"), str) else "",
                "binary_not_included": "OpenCode binary" in names,
            }

    fit_rel = "eval/catalog-fit/opencode.json"
    fit_text = _read(root, fit_rel)
    catalog_fit = {"present": False}
    if fit_text is not None:
        try:
            fit = json.loads(fit_text)
        except json.JSONDecodeError:
            fit = None
        if isinstance(fit, dict):
            catalog_fit = {
                "present": True,
                "verdict": fit.get("verdict") if isinstance(fit.get("verdict"), str) else "",
                "fit": fit.get("fit") if isinstance(fit.get("fit"), bool) else None,
                "confidence": fit.get("confidence") if isinstance(fit.get("confidence"), (int, float)) and not isinstance(fit.get("confidence"), bool) else None,
            }

    make_text = _read(root, "Makefile") or ""
    prefetch_kind = ""
    prefetch_reason = ""
    try:
        from scripts.lane_prefetch import classify

        kind, reason, _rest = classify(root / CARD_REL)
        prefetch_kind = kind
        prefetch_reason = reason
    except Exception as exc:  # noqa: BLE001 - record the failure, do not fetch
        prefetch_kind = "error"
        prefetch_reason = type(exc).__name__

    quarantine_env = "set" if __import__("os").environ.get("DOLIOS_QUARANTINE_DIR") else "unset"
    slug_dir_present = False
    try:
        from scripts import quarantine_clone as qc

        slug_dir_present = (qc.default_root() / "opencode").is_dir()
    except Exception:
        slug_dir_present = False

    evidence = card.get("evidence") if isinstance(card.get("evidence"), list) else []
    evidence_strings = [item for item in evidence if isinstance(item, str)]

    result = {
        "metric": METRIC,
        "threshold": THRESHOLD,
        "i0_exit_legs": score,
        "legs": legs,
        "consistent": score == sum(1 for ok in legs.values() if ok) and score <= THRESHOLD,
        "eval_mode": "card-only",
        "upstream_tree_fetched": False,
        "cloned": False,
        "downloaded": False,
        "installed": False,
        "binary_executed": False,
        "smoke_executed": False,
        "card": {
            "rel": CARD_REL,
            "integration_stage": card.get("integration_stage") if isinstance(card.get("integration_stage"), str) else "",
            "intent": card.get("intent") if isinstance(card.get("intent"), str) else "",
            "license": card.get("license") if isinstance(card.get("license"), str) else "",
            "pin_field": "pin" in card,
            "pin_bare_40_hex": pin_ok,
            "github": card.get("github") if isinstance(card.get("github"), str) else "",
            "github_matches_source": card.get("github") == SOURCE,
            "evidence": evidence_strings,
            "tier_ceiling_field": "tier_ceiling" in card,
            "potential": card.get("potential") if isinstance(card.get("potential"), str) else "",
        },
        "catalog_row_parts": {
            "tools_json": bool(tools_doc is not None and _tools_row(tools_doc)),
            "tools_md": _tools_md_row(tools_md),
            "entries": entry_hits,
        },
        "slug_receipt_rel": "eval/integrate/opencode/receipt.json",
        "slug_receipt": slug_receipt,
        "bakeoff": bakeoff,
        "harness2_opencode_pin": harness2_pin,
        "harness2_pin_is_card_pin": bool(harness2_pin) and harness2_pin == card_pin.strip(),
        "watchlist": watch,
        "harness": harness,
        "manifest": manifest,
        "catalog_fit": catalog_fit,
        "make_targets": {
            "smoke-opencode-ollama": _make_target(make_text, "smoke-opencode-ollama"),
            "smoke-opencode-cage": _make_target(make_text, "smoke-opencode-cage"),
        },
        "binary_on_path": {
            "opencode": shutil.which("opencode") is not None,
            "opencode-cli": shutil.which("opencode-cli") is not None,
        },
        "contract": {
            "launch_config_content": _contains(root, "dolioslib/launch.py", "OPENCODE_CONFIG_CONTENT"),
            "launch_does_not_write_config_note": _contains(
                root, "dolioslib/launch.py", "The caller does not write a config file."
            ),
            "bot_sets_xdg_config_home": _contains(root, "dolioslib/bot_interface.py", "XDG_CONFIG_HOME"),
            "bot_disables_autoupdate": _contains(
                root, "dolioslib/bot_interface.py", "OPENCODE_DISABLE_AUTOUPDATE"
            ),
            "bot_default_empty_is_opencode": _contains(
                root, "dolioslib/bot_interface.py", 'if raw in ("", "opencode", "off"):'
            ),
            "adapter_home_config_default": _contains(
                root,
                "dolioslib/adapters/opencode.py",
                'Path.home() / ".config" / "opencode" / "opencode.json"',
            ),
            "flags_module": _contains(root, "dolioslib/opencode_flags.py", "opencode run --pure"),
        },
        "files": [
            _file_fact(root, rel)
            for rel in (
                "bootstrap/opencode/README.md",
                "bootstrap/opencode/manifest.json",
                "dolioslib/launch.py",
                "dolioslib/opencode_flags.py",
                "dolioslib/bot_interface.py",
                "dolioslib/adapters/opencode.py",
                "data/harnesses.json",
                CARD_REL,
                bakeoff_rel,
            )
        ],
        "prefetch": {"kind": prefetch_kind, "reason": prefetch_reason},
        "quarantine_env": quarantine_env,
        "quarantine_slug_dir_present": slug_dir_present,
        "instruction_hits": _instruction_hits(root),
        "installer_line_in_example_readme": _contains(
            root, "examples/opencode-ollama/README.md", "curl -fsSL https://opencode.ai/install | bash"
        ),
        "runs": 0,
    }
    return result, 0 if result["consistent"] else 1


def main() -> int:
    result, code = measure(ROOT)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out = Path(__file__).resolve().parent / "results.json"
    out.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
