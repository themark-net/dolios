#!/usr/bin/env python3
"""Card-only facts for magpie. Does not clone, download, install, or run it.

Reads the stage card, the catalog entry, the first-party smoke pin constants,
the recorded sandlock trial, and the LiteLLM and HiRoute cards. Prints one
JSON object. Imperative sentences in those files are counted as findings.
They do not change reopen_legs_met.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COPY_BAR_BYTES = 50 * 1024 * 1024
METRIC = "reopen_legs_met"
THRESHOLD = 2

CARD_REL = "data/stages/magpie.json"
ENTRY_REL = "sources/entries/163-magpie.md"
SMOKE_REL = "examples/x-intake-local/smoke_163.py"
TRIAL_JSON_REL = "eval/integrate/magpie/sandbox-trial.json"
TRIAL_PY_REL = "eval/integrate/magpie/sandbox-trial.py"
PRIOR_VERDICT_REL = "eval/integrate/magpie/VERDICT.json"
LITELLM_REL = "data/stages/litellm.json"
HIROUTE_REL = "data/stages/hiroute.json"
TOOLS_JSON_REL = "data/tools.json"
TOOLS_MD_REL = "TOOLS.md"
FIT_REL = "eval/catalog-fit/magpie.json"
RECEIPT_REL = "eval/integrate/magpie/receipt.json"
QUEUE_REL = "eval/catalog-queue/queue.tsv"
BINARY_REL = "tmp/magpie/bin/magpie"
LITELLM_YAML_REL = "config/litellm/balanced.yaml"

KEEPS = ("Claude keeps", "OpenCode keeps", "Gemini keeps", "Codex keeps")
RESTORED_PHRASE = "none was byte-restored"
REWRITTEN_PHRASE = "All 4 agent configs were rewritten"
NEEDLES = (
    "Stay I1",
    "Stay at I0",
    "Do not run the installer",
    "Keep exit 2",
    "No Feature GO",
    "piped-shell installer",
    "needs the operator's GO",
    "no stage card",
    "Cataloged I0",
)
HEX40 = re.compile(r"(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])")


def _sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _read(rel: str) -> str | None:
    path = ROOT / rel
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def _load(rel: str) -> tuple[dict | None, str | None]:
    text = _read(rel)
    if text is None:
        return None, "missing"
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"json: {exc.msg}"
    if not isinstance(data, dict):
        return None, "not an object"
    return data, None


def _constants(rel: str) -> dict[str, str]:
    text = _read(rel)
    if text is None:
        return {}
    out: dict[str, str] = {}
    for node in ast.parse(text).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str):
                out[target.id] = node.value.value
    return out


def _list_len(rel: str, name: str) -> int | None:
    text = _read(rel)
    if text is None:
        return None
    for node in ast.parse(text).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == name and isinstance(node.value, ast.List):
            return len(node.value.elts)
    return None


def _classify(card_rel: str) -> dict:
    path = ROOT / "scripts" / "lane_prefetch.py"
    spec = importlib.util.spec_from_file_location("magpie_lane_prefetch", path)
    if spec is None or spec.loader is None:
        return {"loaded": False}
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    kind, reason, extra = module.classify(ROOT / card_rel)
    return {"loaded": True, "kind": kind, "reason": reason, "extra_empty": extra == ""}


def _hits(rel: str, text: str) -> list[dict]:
    sys.path.insert(0, str(ROOT))
    from dolioslib.untrusted_text import find_instruction_like

    found = []
    for lint in (True, False):
        for kind, snippet in find_instruction_like(text, lint=lint):
            found.append({"file": rel, "lint": lint, "kind": kind, "snippet": snippet})
    return found


def _needles(rel: str, text: str) -> list[str]:
    return [needle for needle in NEEDLES if needle in text]


def _queue_line() -> str:
    text = _read(QUEUE_REL)
    if text is None:
        return ""
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) > 1 and parts[1] == "magpie":
            return line
    return ""


def measure() -> dict:
    card, card_err = _load(CARD_REL)
    entry = _read(ENTRY_REL) or ""
    smoke = _constants(SMOKE_REL)
    trial, trial_err = _load(TRIAL_JSON_REL)
    prior, prior_err = _load(PRIOR_VERDICT_REL)
    litellm, litellm_err = _load(LITELLM_REL)
    hiroute, hiroute_err = _load(HIROUTE_REL)
    tools_text = _read(TOOLS_JSON_REL) or ""
    tools_md = _read(TOOLS_MD_REL) or ""
    yaml_text = _read(LITELLM_YAML_REL) or ""

    pin_field = ""
    if isinstance(card, dict) and isinstance(card.get("pin"), str):
        pin_field = card["pin"].strip()
    evidence = card.get("evidence") if isinstance(card, dict) else None
    evidence_pins = []
    if isinstance(evidence, list):
        evidence_pins = [item for item in evidence if isinstance(item, str) and item.startswith("pin:")]

    size_text = smoke.get("PIN_SIZE", "")
    try:
        recorded_size = int(size_text)
    except ValueError:
        recorded_size = None
    smoke_commit = smoke.get("PIN_COMMIT", "")
    entry_commits = HEX40.findall(entry) if entry else []
    entry_size = str(recorded_size) in entry if recorded_size is not None else False

    after = ""
    note = ""
    home_writes: list = []
    if isinstance(prior, dict):
        observed = prior.get("observed")
        if isinstance(observed, dict):
            if isinstance(observed.get("after_uninstall"), str):
                after = observed["after_uninstall"]
            if isinstance(observed.get("home_writes"), list):
                home_writes = observed["home_writes"]
        if isinstance(prior.get("note"), str):
            note = prior["note"]
    keeps = {phrase: phrase in after for phrase in KEEPS}
    residue_named = sum(1 for present in keeps.values() if present)
    none_restored = RESTORED_PHRASE in note and REWRITTEN_PHRASE in note
    restored_families = 0 if residue_named == 4 and none_restored else None

    copy_under_bar = recorded_size is not None and recorded_size <= COPY_BAR_BYTES
    uninstall_clean = restored_families == 4
    legs = {
        "copy_under_bar": copy_under_bar,
        "uninstall_restores_all_four": uninstall_clean,
    }
    met = sum(1 for ok in legs.values() if ok)

    trial_pin = trial.get("pin") if isinstance(trial, dict) else None
    if not isinstance(trial_pin, str):
        trial_pin = ""
    evidence_pin_values = [item.split(":", 1)[1] for item in evidence_pins]

    quarantine = os.environ.get("DOLIOS_QUARANTINE_DIR")
    quarantine_slug = False
    if quarantine:
        quarantine_slug = (Path(quarantine) / "magpie").is_dir()

    files = [CARD_REL, ENTRY_REL, SMOKE_REL, TRIAL_JSON_REL, TRIAL_PY_REL, PRIOR_VERDICT_REL,
             LITELLM_REL, HIROUTE_REL, LITELLM_YAML_REL]
    hits: list[dict] = []
    needle_hits: dict[str, list[str]] = {}
    for rel in (CARD_REL, ENTRY_REL, TRIAL_JSON_REL, PRIOR_VERDICT_REL):
        text = _read(rel) or ""
        hits.extend(_hits(rel, text))
        found = _needles(rel, text)
        if found:
            needle_hits[rel] = found
    queue = _queue_line()
    if queue:
        hits.extend(_hits(QUEUE_REL, queue))
        found = _needles(QUEUE_REL, queue)
        if found:
            needle_hits[QUEUE_REL] = found

    litellm_features = litellm.get("features") if isinstance(litellm, dict) else None
    consistent = (
        card_err is None
        and trial_err is None
        and prior_err is None
        and litellm_err is None
        and hiroute_err is None
        and not pin_field
        and isinstance(card, dict)
        and isinstance(card.get("github"), str)
        and bool(card.get("github"))
        and recorded_size is not None
        and smoke_commit != ""
        and entry_size
        and smoke_commit in entry_commits
        and residue_named == 4
        and none_restored
        and restored_families == 0
        and len(evidence_pin_values) == 1
        and evidence_pin_values[0] == trial_pin
        and trial_pin != smoke_commit
        and len(trial_pin) == 40
        and len(smoke_commit) == 40
    )
    return {
        "metric": METRIC,
        "threshold": THRESHOLD,
        "reopen_legs_met": met,
        "consistent": consistent,
        "eval_mode": "card-only",
        "cloned": False,
        "downloaded": False,
        "installed": False,
        "binary_executed": False,
        "reopen_legs": legs,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "recorded_cli_bytes": recorded_size,
        "recorded_cli_over_copy_bar": None if recorded_size is None else recorded_size > COPY_BAR_BYTES,
        "recorded_cli_over_by": None if recorded_size is None else recorded_size - COPY_BAR_BYTES,
        "smoke_tag": smoke.get("PIN_TAG", ""),
        "smoke_asset": smoke.get("PIN_ASSET", ""),
        "smoke_sha256": smoke.get("PIN_SHA", ""),
        "smoke_commit": smoke_commit,
        "entry_commits": entry_commits,
        "entry_states_smoke_size": entry_size,
        "entry_states_smoke_commit": smoke_commit in entry_commits,
        "card_stage": card.get("integration_stage") if isinstance(card, dict) else None,
        "card_intent": card.get("intent") if isinstance(card, dict) else None,
        "card_risk_class": card.get("risk_class") if isinstance(card, dict) else None,
        "card_has_pin_field": bool(pin_field),
        "card_github_set": bool(isinstance(card, dict) and isinstance(card.get("github"), str) and card.get("github")),
        "card_potential": card.get("potential") if isinstance(card, dict) else None,
        "card_self_pipeline": "self_pipeline" in card if isinstance(card, dict) else False,
        "evidence_pins": evidence_pins,
        "trial_pin": trial_pin,
        "pins_differ": bool(trial_pin and smoke_commit and trial_pin != smoke_commit),
        "trial_findings_field": trial.get("findings") if isinstance(trial, dict) else None,
        "trial_exit_code": trial.get("exit_code") if isinstance(trial, dict) else None,
        "trial_sandbox": trial.get("sandbox") if isinstance(trial, dict) else None,
        "trial_network": (trial.get("profile") or {}).get("network") if isinstance(trial, dict) and isinstance(trial.get("profile"), dict) else None,
        "trial_unsandboxed_lines": trial.get("unsandboxed_lines") if isinstance(trial, dict) else None,
        "trial_command_count_in_source": _list_len(TRIAL_PY_REL, "STEPS"),
        "prior_value_gate": prior.get("value_gate") if isinstance(prior, dict) else None,
        "prior_modularity_gate": prior.get("modularity_gate") if isinstance(prior, dict) else None,
        "prior_proposed_stage": prior.get("proposed_stage") if isinstance(prior, dict) else None,
        "keeps_phrases": keeps,
        "residue_families_named": residue_named,
        "none_byte_restored_phrase": none_restored,
        "restored_families": restored_families,
        "home_write_count": len(home_writes),
        "litellm_stage": litellm.get("integration_stage") if isinstance(litellm, dict) else None,
        "litellm_features": litellm_features if isinstance(litellm_features, list) else [],
        "litellm_uses_set": bool(isinstance(litellm, dict) and isinstance(litellm.get("uses"), str) and litellm.get("uses")),
        "litellm_yaml_has_router_settings": "router_settings:" in yaml_text,
        "hiroute_stage": hiroute.get("integration_stage") if isinstance(hiroute, dict) else None,
        "hiroute_features": hiroute.get("features") if isinstance(hiroute, dict) and isinstance(hiroute.get("features"), list) else [],
        "tools_json_names_magpie": "magpie" in tools_text,
        "tools_md_names_magpie": "magpie" in tools_md.lower(),
        "catalog_fit_file": (ROOT / FIT_REL).is_file(),
        "integrate_receipt": (ROOT / RECEIPT_REL).is_file(),
        "recorded_binary_present": (ROOT / BINARY_REL).is_file(),
        "magpie_on_path": shutil.which("magpie") is not None,
        "quarantine_dir_set": bool(quarantine),
        "quarantine_slug_dir": quarantine_slug,
        "prefetch_classify": _classify(CARD_REL),
        "instruction_hits": hits,
        "imperative_needles": needle_hits,
        "file_sha256": {rel: _sha(ROOT / rel) for rel in files},
        "errors": {
            "card": card_err,
            "trial": trial_err,
            "prior_verdict": prior_err,
            "litellm": litellm_err,
            "hiroute": hiroute_err,
        },
    }


def main() -> int:
    result = measure()
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    if result["consistent"] and result["errors"] == {key: None for key in result["errors"]}:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
