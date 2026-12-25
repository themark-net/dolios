#!/usr/bin/env python3
"""Apply a VERDICT.json to one stage card, or scan for stages above the ceiling.

The one-line VERDICT (no extension) is generated from the JSON. The JSON is
the canonical record: metric, threshold, value_gate, modularity_gate, and
proposed_stage.

  python3 scripts/catalog_apply_verdict.py --card CARD.json --verdict VERDICT.json
  python3 scripts/catalog_apply_verdict.py --card CARD.json --verdict VERDICT.json --write-one-line VERDICT
  python3 scripts/catalog_apply_verdict.py --scan
  python3 scripts/catalog_apply_verdict.py --scan --report eval/catalog-verdicts/CEILING-MISMATCHES.md

Apply writes integration_stage when proposed_stage is within the allowed
ceiling. When a higher stage fails and a stage strictly above the current
stage still passes, apply clamps to that stage, prints
"clamped I3 -> I2", and writes the clamped stage. A proposal where no higher
stage passes still exits nonzero, names the reason, and leaves the evidence
list unchanged (a refusal ledger may still be appended). An excluded slug is
never clamped. The same legal verdict applied twice leaves the card bytes
unchanged the second time. Scan never writes a card.

Ceiling rule (same I0-I4 scale as docs/ops/integration-stages.md):

Allowed stage is the lower of the evidence ceiling and tier_ceiling when the
card has one. tier_ceiling is a cap. It does not raise weaker evidence.

Evidence comes only from the card's evidence list:

- I4: submodule: or subtree:, and a valid main-run receipt
- I3: a valid main-run receipt (receipt:eval/integrate/<slug>/receipt.json
  on origin/main, run_kind pipeline or gate). make: and path: do not reach I3.
- I2: a measured probe (results.json, check-results.json, *-results.json,
  *-bench.json, receipt.json, receipt:, tools/_probe/, probe:) or an
  operator path (make:, path:)
- I1: any other listed artifact (notes, pin, entry, report, scan summary,
  VERDICT, summary, script)
- I0: evidence list empty

Rules (operator decision 2026-11-10, 7:04am PT): the allowed stage comes
from data/promotion-rules.json through scripts/promotion_rules.py. Nobody
signs off. The stage table lists, for each step, the rule IDs that must pass:
I1 not excluded, evidence, tier_ceiling; I2 adds the modularity gate
(catalog-fit is advisory and never caps; the hard stops are listed from I2
but apply only to host promotion, I3 or I4); I3 adds the value gate, a valid main-run receipt, and the
self_pipeline check; I4 adds an embed. A security scanner or guard (the
security track) also needs, at I2, a verdict with "sandbox": "sandlock", and
at I3 a clean sandlock trial (eval/integrate/<slug>/sandbox-trial.json), a
read-only profile in that trial, advisory, non-blocking, or deny-only wiring,
and eval-structural green on origin/main. There is no GATE.json.

Ledger: every promotion, demotion, and refusal writes one promotion_history
entry on the card (kind stage) with the passed and failed rule IDs. A stay
writes nothing. A refusal writes
only that entry: integration_stage and evidence stay as they were. An entry
equal to the last one apart from the date is not appended again.

Retry: --retry-refused re-applies the recorded verdict for every card whose
last stage entry is a refusal with no hard-stop rule and no failed verdict
gate, once eval-structural is green on origin/main (DOLIOS_MAIN_GREEN=1 or 0
overrides, as in catalog_park_retry.py). The catalog loop calls it each tick.

Receipt link: when a verdict proposes I3 or I4 and the card lists no valid
main-run receipt, apply checks the conventional eval/integrate/<slug>/receipt.json.
If that file is a valid main-run receipt on origin/main, apply adds
receipt:eval/integrate/<slug>/receipt.json to the evidence before the rules
run, and writes it with the stage. A hard stop does not block the link.
Stage rules still refuse I3, and the refusal names the HS-* rule. A refusal
does not write the link.

Clamp: when the proposed stage fails and a stage strictly above the current
stage still passes, apply writes that stage and prints "clamped I3 -> I2"
before the PROMOTE line. Nothing higher, or an excluded slug, still refuses.

I3 and I4 also need that receipt when applying a stage. A missing file is
missing-main-receipt. Bad JSON or a run_kind other than pipeline or gate is
receipt-malformed. A main_sha that is not an ancestor of origin/main is
receipt-sha-not-on-main. When origin/main cannot be resolved, the reason is
git-unavailable. The card bytes stay as they are on every refusal. Scan flags
cards already at I3 or I4 that fail this rule and does not demote them.

On apply, a failing modularity gate (R-modularity-gate) caps the write at
I1. A failing value gate (R-value-gate) caps the write at I2. A CI, testing,
or review tool cannot go above I2 unless self_pipeline passes the same check
as scripts/catalog_check.py (R-self-pipeline). That check does not promote a
card.

Intent on a new verdict must be in the enum or an alias. Stored card intents
are left as they are, including one-off strings.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dolioslib.stage_registry import VALID_STAGES, load_stages, slug_for  # noqa: E402
from scripts.catalog_eval_queue import QueueError, exclusion_reason  # noqa: E402

STAGES = VALID_STAGES
RANK = {stage: index for index, stage in enumerate(STAGES)}

INTENT_ENUM = (
    "awareness",
    "catalog_default",
    "staged_evaluation",
    "ad_hoc_probe",
    "onboard",
    "embedded",
)
INTENT_ALIASES = {
    "staged_eval": "staged_evaluation",
    "adhoc_probe": "ad_hoc_probe",
    "ad-hoc-probe": "ad_hoc_probe",
    "ad-hoc_probe": "ad_hoc_probe",
}

REPORT_INTRO = """# Ceiling mismatches

This scan does not change integration_stage. A flagged card stays where it is. Each row names the failed rule from data/promotion-rules.json; the loop re-checks it every tick.

Allowed stage is the lower of the evidence ceiling and tier_ceiling when the card has one. tier_ceiling is a cap from the catalog tier and posture. It does not raise a card whose evidence is weaker.

Evidence ceiling, from the evidence list only:

- I4 when an item starts with `submodule:` or `subtree:` and a valid main-run receipt is an ancestor of `origin/main`.
- I3 when the card has a valid main-run receipt: an evidence item `receipt:eval/integrate/<slug>/receipt.json` whose file parses, whose `run_kind` is `pipeline` or `gate`, and whose `main_sha` is an ancestor of `origin/main`.
- `make:` and `path:` are operator paths. They support I2. They do not support I3 or I4.
- I2 when an item is a measured probe: `results.json`, `check-results.json`, a name ending in `-results.json` or `-bench.json`, `receipt.json`, a `receipt:` item, `tools/_probe/`, or `probe:`.
- I1 when the list has any other artifact (notes, pin, entry, report, scan summary, VERDICT, summary, script).
- I0 when the evidence list is empty.

A card already at I3 or I4 without a valid receipt is flagged with `missing-main-receipt`, `receipt-malformed`, `receipt-sha-not-on-main`, or `git-unavailable`. The scan does not demote it. Cards below I3 do not get those codes.

Apply adds two write caps the scan does not need. A failing modularity gate caps the write at I1. A failing value gate caps the write at I2. Both gates must pass before a write of I3 or I4.

A tool whose uses, features, or tags cover CI, testing, or review cannot sit above I2 unless self_pipeline passes the same check as scripts/catalog_check.py (applied with evidence, not_applicable with a reason, or pending with grace). That check does not promote a card. Notes, a scan summary, and a report stay I1 even when tier_ceiling is I3.

"""

_CATALOG_CHECK = None


class Refuse(Exception):
    """A named refusal. The card is not written."""


_AUTO_RAISE = None


def _auto_raise():
    global _AUTO_RAISE
    if _AUTO_RAISE is None:
        path = ROOT / "scripts" / "catalog_auto_raise.py"
        spec = importlib.util.spec_from_file_location("catalog_auto_raise_for_verdict", path)
        if spec is None or spec.loader is None:
            raise Refuse("malformed-verdict: cannot load scripts/catalog_auto_raise.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _AUTO_RAISE = mod
    return _AUTO_RAISE


def link_main_receipt(card: dict, repo: Path, slug: str) -> tuple[dict, str | None, str]:
    """Return (card, linked_rel, note).

    linked_rel is the receipt: item added to a copy of the card, or None when
    the card is unchanged. note names why nothing was linked.

    A hard stop does not block the link. Stage rules still refuse I3. A
    receipt: item that is already present and valid is left alone. A bad
    receipt: item is not replaced by the on-disk file.
    """
    rels = _receipt_rels(card)
    if rels:
        problem = receipt_problem(card, repo, slug)
        if problem is None:
            return card, None, "already-linked"
        return card, None, problem
    rel = f"eval/integrate/{slug}/receipt.json"
    problem = _one_receipt(card, repo, rel, slug)
    if problem is not None:
        return card, None, problem
    raiser = _auto_raise()
    if raiser.risk_track(card) == "unknown":
        return card, None, "risk-class unknown"
    updated = dict(card)
    evidence = list(card.get("evidence") or []) if isinstance(card.get("evidence"), list) else []
    evidence.append(f"receipt:{rel}")
    updated["evidence"] = evidence
    return updated, f"receipt:{rel}", "linked"


def _catalog_check():
    global _CATALOG_CHECK
    if _CATALOG_CHECK is None:
        path = ROOT / "scripts" / "catalog_check.py"
        spec = importlib.util.spec_from_file_location("catalog_check_for_verdict", path)
        if spec is None or spec.loader is None:
            raise Refuse("malformed-verdict: cannot load scripts/catalog_check.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CATALOG_CHECK = mod
    return _CATALOG_CHECK


def canonical_intent(value: object) -> str | None:
    """Return the enum value for a new write, or None when it is not allowed."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text in INTENT_ENUM:
        return text
    return INTENT_ALIASES.get(text)


def _stage(value: object) -> str | None:
    if isinstance(value, str) and value in RANK:
        return value
    return None


def _min_stage(left: str, right: str) -> str:
    if RANK[right] < RANK[left]:
        return right
    return left


def classify_item(item: str) -> tuple[int, str]:
    """Rank and a short kind label for one evidence string. Rank 0 is unused."""
    low = item.strip().lower().replace("\\", "/")
    if not low:
        return 0, "empty"
    name = low.rsplit("/", 1)[-1]
    if low.startswith("submodule:") or low.startswith("subtree:"):
        return 4, "embed"
    if low.startswith("make:"):
        return 2, "make target"
    if low.startswith("path:"):
        return 2, "repo path"
    if low.startswith("probe:") or "tools/_probe/" in low:
        return 2, "probe artifact"
    if (
        name in {"results.json", "check-results.json", "receipt.json"}
        or name.endswith("-results.json")
        or name.endswith("-bench.json")
        or low.startswith("receipt:")
    ):
        return 2, "probe artifact"
    if "scan-summary" in name or "scan_summary" in name:
        return 1, "scan summary"
    if name.startswith("report"):
        return 1, "report"
    if name in {"verdict", "verdict.json"}:
        return 1, "VERDICT"
    if name.startswith("notes") or low.startswith("notes_doc:"):
        return 1, "notes"
    if low.startswith("pin:") or low.startswith("pin ") or name == "pin":
        return 1, "pin"
    if low.startswith("entry:"):
        return 1, "entry"
    if low.startswith("scripts/") or name.endswith(".py"):
        return 1, "script"
    if name in {"summary.json", "summary.md"}:
        return 1, "summary"
    if low.startswith((
        "scored:",
        "shadow:",
        "release:",
        "version:",
        "npm:",
        "tarball_sha256:",
        "binary_sha256:",
    )):
        return 1, "record"
    return 1, "other"


_SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")
_RUN_KINDS = frozenset({"pipeline", "gate"})


def _expected_slug(card: dict, fallback: str) -> str:
    slug = card.get("slug")
    if isinstance(slug, str) and slug.strip():
        return slug.strip()
    name = card.get("name")
    if isinstance(name, str) and name.strip():
        return slug_for(name)
    return fallback


def _has_embed(card: dict) -> bool:
    raw = card.get("evidence")
    if not isinstance(raw, list):
        return False
    for item in raw:
        if not isinstance(item, str):
            continue
        low = item.strip().lower()
        if low.startswith("submodule:") or low.startswith("subtree:"):
            return True
    return False


def _receipt_rels(card: dict) -> list[str]:
    raw = card.get("evidence")
    if not isinstance(raw, list):
        return []
    rels: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if text.lower().startswith("receipt:"):
            rels.append(text.split(":", 1)[1].strip())
    return rels


def _nonempty(data: dict, key: str) -> bool:
    value = data.get(key)
    return isinstance(value, str) and bool(value.strip())


def _sha_on_origin_main(repo: Path, sha: str) -> str | None:
    """None when sha is an ancestor of origin/main. Else a reason code."""
    try:
        probe = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "origin/main^{commit}"],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return "git-unavailable"
    if probe.returncode != 0:
        return "git-unavailable"
    try:
        anc = subprocess.run(
            ["git", "-C", str(repo), "merge-base", "--is-ancestor", sha, "origin/main"],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return "git-unavailable"
    if anc.returncode == 0:
        return None
    if anc.returncode == 1:
        return "receipt-sha-not-on-main"
    return "git-unavailable"


# Set by --bind-land SHA:NONCE (integrate lane). Then a receipt counts only
# when its main_sha and land_nonce are this land's, so an older receipt on
# main cannot stand in for a check that failed or never ran. Kept in the
# process env too: promotion_rules imports this module under another name.
# It can only make a receipt stricter, never looser.
_BIND_ENV = "DOLIOS_APPLY_BIND_LAND"


_NONCES_ENV = "DOLIOS_APPLY_NONCES"


def _recorded_nonce_problem(rel: str, slug: str, data: dict) -> str | None:
    """With DOLIOS_APPLY_NONCES=FILE (the tick), the integrate main-run receipt
    eval/integrate/<slug>/receipt.json counts only when FILE has the line
    "<slug> <land_nonce>", recorded by a land (integrate_lane.sh) or a tick
    main-check re-run. Other receipt paths are not affected."""
    path = os.environ.get(_NONCES_ENV, "")
    if not path:
        return None
    if not slug or rel != f"eval/integrate/{slug}/receipt.json":
        return None
    nonce = data.get("land_nonce")
    if not isinstance(nonce, str) or re.fullmatch(r"[0-9a-f]{16,64}", nonce) is None:
        return "receipt-not-a-recorded-land"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            lines = handle.read(4 * 1024 * 1024).splitlines()
    except (OSError, UnicodeError):
        return "receipt-not-a-recorded-land"
    return None if f"{slug} {nonce}" in {line.strip() for line in lines} else "receipt-not-a-recorded-land"


def _land_bind() -> tuple[str, str] | None:
    raw = os.environ.get(_BIND_ENV, "")
    if not raw:
        return None
    sha, _sep, nonce = raw.partition(":")
    return sha, nonce


def _one_receipt(card: dict, repo: Path, rel: str, slug: str) -> str | None:
    """None when this receipt file is a valid main-run receipt."""
    rel = rel.replace("\\", "/").strip()
    if not rel or rel.startswith("/") or any(part == ".." for part in Path(rel).parts):
        return "receipt-malformed"
    path = (repo / rel).resolve()
    try:
        path.relative_to(repo.resolve())
    except ValueError:
        return "receipt-malformed"
    if not path.is_file():
        return "missing-main-receipt"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "receipt-malformed"
    if not isinstance(data, dict):
        return "receipt-malformed"
    if data.get("run_kind") not in _RUN_KINDS:
        return "receipt-malformed"
    for key in ("slug", "main_sha", "started", "finished", "outcome", "tool_version", "did"):
        if not _nonempty(data, key):
            return "receipt-malformed"
    if not (_nonempty(data, "run_id") or _nonempty(data, "log") or _nonempty(data, "log_path")):
        return "receipt-malformed"
    outcome = data.get("outcome")
    if not isinstance(outcome, str) or outcome.strip().lower() not in {"ok", "pass"}:
        return "receipt-malformed"
    if slug and data["slug"] != slug:
        return "receipt-malformed"
    if _SHA.fullmatch(data["main_sha"]) is None:
        return "receipt-malformed"
    recorded = _recorded_nonce_problem(rel, slug, data)
    if recorded is not None:
        return recorded
    bind = _land_bind()
    if bind is not None:
        if data.get("main_sha") != bind[0] or data.get("land_nonce") != bind[1]:
            return "receipt-not-this-land"
    return _sha_on_origin_main(repo, data["main_sha"])


def _rules():
    from scripts import promotion_rules
    return promotion_rules


def _approved(repo: Path, slug: str) -> frozenset:
    try:
        return _auto_raise().load_approvals(repo).get(slug, frozenset())
    except Exception as exc:  # noqa: BLE001 - a bad approvals file fails closed
        raise Refuse(f"approvals: {exc}") from exc


def _load_rules(repo: Path) -> dict:
    pr = _rules()
    try:
        return pr.load_rules(repo)
    except pr.RuleError as exc:
        raise Refuse(f"rules: {exc}") from exc


def _ctx(name: str, card: dict, verdict: dict | None, repo: Path, slug: str, mode: str):
    return _rules().Ctx(card=card, slug=slug, root=repo, name=name, verdict=verdict,
                        approved=_approved(repo, slug), mode=mode)


def receipt_problem(card: dict, repo: Path, slug: str = "") -> str | None:
    """None when a receipt: item, or eval/integrate/<slug>/receipt.json, is valid.

    Otherwise the first named reason. A bad receipt: item is not ignored in
    favor of the on-disk file. No item and no file is missing-main-receipt.
    """
    rels = _receipt_rels(card)
    if not rels:
        if not slug:
            return "missing-main-receipt"
        return _one_receipt(card, repo, f"eval/integrate/{slug}/receipt.json", slug)
    first = "missing-main-receipt"
    for rel in rels:
        problem = _one_receipt(card, repo, rel, slug)
        if problem is None:
            return None
        if first == "missing-main-receipt":
            first = problem
    return first


def evidence_ceiling(card: dict, repo: Path | None = None, slug: str = "") -> tuple[str, str]:
    """Highest stage the evidence list supports, plus a short kind list.

    make: and path: stop at I2. A valid main-run receipt lifts the ceiling to
    I3, or to I4 when the list also has submodule: or subtree:.
    """
    raw = card.get("evidence")
    items = [item for item in raw if isinstance(item, str)] if isinstance(raw, list) else []
    best = 0
    embed = False
    kinds: list[str] = []
    for item in items:
        rank, kind = classify_item(item)
        if rank >= 4:
            embed = True
        if rank > best:
            best = rank
        if kind not in kinds and kind != "empty":
            kinds.append(kind)
    if not items:
        return "I0", "no evidence listed"
    valid = False
    if repo is not None and _receipt_rels(card):
        valid = receipt_problem(card, repo, slug) is None
    if valid:
        best = 4 if embed else max(best, 3)
        if "main-run receipt" not in kinds:
            kinds.append("main-run receipt")
    elif best > 2:
        best = 2
    return STAGES[best], ", ".join(kinds)


def _self_pipeline_cap(name: str, card: dict) -> str | None:
    """I2 when catalog_check would reject this card at I3. None when it would not."""
    probe = dict(card)
    probe["integration_stage"] = "I3"
    problems = _catalog_check().self_pipeline_problems(name, probe)
    if problems:
        return "I2"
    return None


def decide_ceiling(
    name: str,
    card: dict,
    verdict: dict | None = None,
    repo: Path | None = None,
    slug: str = "",
) -> tuple[str, str, str | None, str]:
    """Return allowed stage, evidence stage, tier ceiling, and the reason.

    The allowed stage is the highest step of data/promotion-rules.json whose
    rules all pass. Rules that need a verdict run only when one is passed
    (mode apply). The scan passes none (mode scan).
    """
    root = repo if repo is not None else ROOT
    slug = slug or _expected_slug(card, "")
    evidence_stage, kinds = evidence_ceiling(card, root, slug)
    bits = [f"evidence {evidence_stage}: {kinds}"]
    tier = _stage(card.get("tier_ceiling"))
    if tier is not None:
        if RANK[tier] < RANK[evidence_stage]:
            bits.append(f"tier_ceiling {tier} caps the evidence")
        elif RANK[tier] > RANK[evidence_stage]:
            bits.append(f"tier_ceiling {tier} does not raise it")
        else:
            bits.append(f"tier_ceiling {tier} agrees")
    rules = _load_rules(root)
    ctx = _ctx(name, card, verdict, root, slug, "apply" if verdict is not None else "scan")
    pr = _rules()
    allowed, _passed, failing = pr.stage_allowed(rules, ctx)
    named: list[str] = []
    for rid, ok, detail in failing:
        if not ok:
            named.append(f"{rid}: {detail}")
    stage = _stage(card.get("integration_stage"))
    if stage is not None and RANK[stage] > RANK[allowed] + 1:
        # Name every rule the card's own stage fails, not only the first step.
        for rid, ok, detail in pr.evaluate(rules, ctx, pr.rule_ids(rules, "stage", pr.track_of(card), stage), stage):
            text = f"{rid}: {detail}"
            if not ok and text not in named:
                named.append(text)
    bits.extend(named)
    return allowed, evidence_stage, tier, "; ".join(bits)


def rule_results(name: str, card: dict, verdict: dict | None, repo: Path, slug: str, target: str) -> list:
    """Every rule for target on this card's track: (rule, ok, detail)."""
    pr = _rules()
    rules = _load_rules(repo)
    ctx = _ctx(name, card, verdict, repo, slug, "apply" if verdict is not None else "scan")
    return pr.evaluate(rules, ctx, pr.rule_ids(rules, "stage", pr.track_of(card), target), target)


def _threshold_text(value: int | float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def movement(old: object, new: str) -> str:
    old_stage = _stage(old)
    if old_stage is None or RANK[new] > RANK[old_stage]:
        return "PROMOTE"
    if RANK[new] < RANK[old_stage]:
        return "DEMOTE"
    return "STAY"


def render_one_line(action: str, stage: str, verdict: dict) -> str:
    return (
        f"{action} {stage} {verdict['metric']} "
        f"threshold={_threshold_text(verdict['threshold'])} "
        f"value_gate={verdict['value_gate']} "
        f"modularity_gate={verdict['modularity_gate']}\n"
    )


def _read_object(path: Path, kind: str) -> dict:
    if not path.is_file():
        raise Refuse(f"missing-{kind}: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise Refuse(f"malformed-{kind}: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise Refuse(f"malformed-{kind}: top level is not an object")
    return data


GATE_VALUES = ("pass", "fail", "unscored")
VALUE_CRITERIA = ("gap_fill", "operator_leverage", "evidence", "blast_radius")
# A synthesized verdict copies a one-line batch note. It measured nothing, so
# it can only say unscored.
SYNTHESIZED_METRICS = frozenset({"batch_report_verdict"})


def value_criteria_count(data: dict) -> int | None:
    """How many of the 4 value criteria are true, or None when absent/invalid."""
    crit = data.get("value_criteria")
    if not isinstance(crit, dict):
        return None
    if "trial_ok" in crit and not isinstance(crit.get("trial_ok"), bool):
        return None
    count = 0
    for key in VALUE_CRITERIA:
        leg = crit.get(key)
        if not isinstance(leg, dict) or not isinstance(leg.get("met"), bool):
            return None
        note = leg.get("note", "")
        if not isinstance(note, str):
            return None
        count += 1 if leg["met"] else 0
    return count


COST_QUALITY_KEYS = (
    "incumbent",
    "quality_delta_pts",
    "decode_speedup_x",
    "footprint_ratio",
    "local_zero_dollar",
    "tool_calls_ok",
    "basis",
)
PARETO_QUALITY_FLOOR_PTS = -5.0
PARETO_DECODE_SPEEDUP_X = 1.4
PARETO_FOOTPRINT_RATIO = 0.7


def _num(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def cost_quality_problem(data: dict) -> str | None:
    """Why the optional cost_quality block is not valid, or None.

    Pareto cost-efficiency clause (docs/ops/integration-stages.md): a block,
    when present, must carry every COST_QUALITY_KEYS field with the right
    type. When operator_leverage is met through the clause
    (operator_leverage.via == "pareto"), the block is required and must show
    the quality floor (quality_delta_pts >= -5), tool_calls_ok true, and at
    least one material cost win: decode_speedup_x >= 1.4, footprint_ratio
    <= 0.7, or local_zero_dollar true.
    """
    crit = data.get("value_criteria")
    leg = crit.get("operator_leverage") if isinstance(crit, dict) else None
    via_pareto = isinstance(leg, dict) and leg.get("via") == "pareto"
    if "cost_quality" not in data:
        if via_pareto:
            return "operator_leverage via pareto needs a cost_quality block"
        return None
    cq = data["cost_quality"]
    if not isinstance(cq, dict):
        return "cost_quality must be an object"
    missing = [k for k in COST_QUALITY_KEYS if k not in cq]
    if missing:
        return "cost_quality missing " + ", ".join(missing)
    for k in ("incumbent", "basis"):
        if not isinstance(cq[k], str) or not cq[k].strip():
            return f"cost_quality.{k} must be a non-empty string"
    for k in ("quality_delta_pts", "decode_speedup_x", "footprint_ratio"):
        if not _num(cq[k]):
            return f"cost_quality.{k} must be a number"
    for k in ("local_zero_dollar", "tool_calls_ok"):
        if not isinstance(cq[k], bool):
            return f"cost_quality.{k} must be true or false"
    if via_pareto:
        if not (isinstance(leg, dict) and leg.get("met") is True):
            return "operator_leverage via pareto must be met"
        if cq["quality_delta_pts"] < PARETO_QUALITY_FLOOR_PTS:
            return "cost_quality quality_delta_pts is below the -5 point floor"
        if not cq["tool_calls_ok"]:
            return "cost_quality tool_calls_ok is false"
        win = (
            cq["decode_speedup_x"] >= PARETO_DECODE_SPEEDUP_X
            or cq["footprint_ratio"] <= PARETO_FOOTPRINT_RATIO
            or cq["local_zero_dollar"]
        )
        if not win:
            return "cost_quality shows no material cost win"
    return None


def value_gate_backing_problem(data: dict) -> str | None:
    """Why value_gate is not backed, or None.

    value_criteria, when present, is 4 objects {met: bool, note: str}.
    value_gate is pass only when at least 3 are true, fail when fewer are.
    A pass or fail with no value_criteria needs a real lane metric: a named
    metric other than the synthesized batch_report_verdict.
    """
    gate = data.get("value_gate")
    problem = cost_quality_problem(data)
    if problem:
        return problem
    if "value_criteria" in data:
        n = value_criteria_count(data)
        if n is None:
            return "value_criteria must give gap_fill, operator_leverage, evidence, blast_radius as {met: bool, note: str}"
        want = "pass" if n >= 3 else "fail"
        # A writer may also require its trial to have run (trial_ok false
        # turns a 3-of-4 into fail). It can never turn fewer than 3 into pass.
        if want == "fail" and gate == "fail":
            return None
        if want == "pass" and gate == "fail" and data["value_criteria"].get("trial_ok") is False:
            return None
        if gate != want:
            return f"value_gate {gate} disagrees with value_criteria ({n} of 4 met, so {want})"
        return None
    if gate in ("pass", "fail") and data.get("metric") in SYNTHESIZED_METRICS:
        return f"value_gate {gate} on synthesized {data.get('metric')} needs value_criteria or unscored"
    return None


def parse_verdict(path: Path) -> dict:
    data = _read_object(path, "verdict")
    metric = data.get("metric")
    if not isinstance(metric, str) or not metric.strip() or any(ch in metric for ch in "\r\n"):
        raise Refuse("malformed-verdict: metric must be a single-line string")
    threshold = data.get("threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise Refuse("malformed-verdict: threshold must be a number")
    for gate in ("value_gate", "modularity_gate"):
        if data.get(gate) not in GATE_VALUES:
            raise Refuse(f"malformed-verdict: {gate} must be pass, fail, or unscored")
    problem = value_gate_backing_problem(data)
    if problem:
        raise Refuse(f"malformed-verdict: {problem}")
    if _stage(data.get("proposed_stage")) is None:
        raise Refuse("malformed-verdict: proposed_stage must be I0, I1, I2, I3, or I4")
    if "intent" in data and canonical_intent(data.get("intent")) is None:
        shown = data.get("intent")
        raise Refuse(f"bad-intent: {shown!r} is not an allowed intent")
    return data


def _write_json(path: Path, obj: dict) -> None:
    text = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def apply_stage(card_path: Path, target: str, repo_root: Path) -> str | None:
    """Write target onto the card, or return a named refusal.

    A refusal leaves the card bytes unchanged. None means the stage is target.
    I3 and I4 need a valid main-run receipt and a tier_ceiling at or above
    the target. I4 also needs a submodule: or subtree: evidence item.
    The self_pipeline cap still blocks a CI, testing, or review tool that
    would fail catalog_check at I3.
    """
    path = Path(card_path)
    repo = Path(repo_root)
    before = path.read_bytes()
    try:
        card = json.loads(before.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return "receipt-malformed"
    if not isinstance(card, dict) or _stage(target) is None:
        return "missing-main-receipt"
    current = _stage(card.get("integration_stage"))
    if current is not None and RANK[current] > RANK[target]:
        # Monotonic: this path only raises or keeps. Demotes go through the
        # I3 recheck, which records its own receipt.
        return "would-lower"
    tier = _stage(card.get("tier_ceiling"))
    if tier is not None and RANK[tier] < RANK[target]:
        return "tier_ceiling"
    name = card.get("name") if isinstance(card.get("name"), str) and str(card.get("name")).strip() else path.stem
    cap = _self_pipeline_cap(str(name), card)
    if cap is not None and RANK[cap] < RANK[target]:
        return "self_pipeline"
    if RANK[target] >= RANK["I3"]:
        problem = receipt_problem(card, repo, _expected_slug(card, path.stem))
        if problem:
            return problem
    if target == "I4" and not _has_embed(card):
        return "missing-embed"
    if RANK[target] >= RANK["I3"] and _rules().track_of(card) == "security":
        slug = _expected_slug(card, path.stem)
        for rid, ok, _detail in rule_results(str(name), card, None, repo, slug, target):
            if not ok and rid.startswith("S-"):
                return rid
    if card.get("integration_stage") != target:
        updated = dict(card)
        updated["integration_stage"] = target
        _write_json(path, updated)
    return None


def _today() -> str:
    return _auto_raise().pt_today()


def _files_root(card_path: Path, root: Path) -> Path:
    """Repo that holds the card's evidence files. Rules may use a different root."""
    parent = card_path.parent
    if parent.name == "stages" and parent.parent.name == "data":
        return parent.parent.parent
    return root


def _rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


# Bare evidence that already names a type. Never retitle these, or URLs.
_TYPED_PREFIXES = (
    "path:",
    "probe:",
    "make:",
    "receipt:",
    "pin:",
    "entry:",
    "license:",
    "notes:",
    "notes_doc:",
    "submodule:",
    "subtree:",
    "scored:",
    "shadow:",
    "release:",
    "version:",
    "npm:",
    "tarball_sha256:",
    "binary_sha256:",
    "readme:",
)
_RETYPE_ROOTS = ("scripts/", "harness/", "bootstrap/", "examples/", "docs/")


def _retype_one(item: str, repo: Path) -> str:
    """Turn one existing repo-relative path into path:<rel>. Otherwise return item."""
    text = item.strip()
    low = text.lower().replace("\\", "/")
    if "://" in low or low.startswith(_TYPED_PREFIXES):
        return item
    name = low.rsplit("/", 1)[-1]
    if name.startswith("notes"):
        return item
    rel = text.replace("\\", "/").strip()
    if rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or any(part == ".." for part in Path(rel).parts):
        return item
    rel_low = rel.lower()
    if not rel_low.startswith(_RETYPE_ROOTS):
        return item
    path = repo / rel
    if not path.is_file():
        return item
    try:
        stayed = path.resolve().relative_to(repo.resolve()).as_posix()
    except (OSError, ValueError):
        return item
    if not stayed.lower().startswith(_RETYPE_ROOTS):
        return item
    return f"path:{rel}"


def retype_evidence(card: dict, repo: Path, slug: str) -> dict:
    """Copy card, retyping bare existing paths and appending probe: artifacts.

    Only an evidence item that is an existing file under scripts/, harness/,
    bootstrap/, examples/, or docs/ becomes path:. URLs, pin:, entry:,
    license:, and notes stay as written. When eval/evals/<slug>/results.json
    or probe.py exists, the matching probe: item is appended if missing.
    """
    raw = card.get("evidence")
    items = list(raw) if isinstance(raw, list) else []
    out: list = []
    changed = False
    for item in items:
        if not isinstance(item, str):
            out.append(item)
            continue
        new = _retype_one(item, repo)
        if new != item:
            changed = True
        out.append(new)
    if slug:
        for rel in (f"eval/evals/{slug}/results.json", f"eval/evals/{slug}/probe.py"):
            probe = f"probe:{rel}"
            if probe in out:
                continue
            if (repo / rel).is_file():
                out.append(probe)
                changed = True
    if not changed:
        return card
    updated = dict(card)
    updated["evidence"] = out
    return updated


def _emit(one_line_path: Path | None, line: str) -> None:
    if one_line_path is not None:
        _write_text(one_line_path, line)
    sys.stdout.write(line)


def _loop_block(root: Path, slug: str) -> str | None:
    """Why this slug must not move up through the I1 path. None when it may."""
    try:
        reason = exclusion_reason(root, slug)
    except QueueError as exc:
        return f"exclusions unreadable: {exc}"
    if reason:
        return reason
    fit = root / "eval" / "catalog-fit" / f"{slug}.json"
    if not fit.is_file():
        return None
    # catalog-fit is advisory (queue order only). Only a malformed file fails closed.
    from scripts.catalog_fit_triage import FitError, load_stored
    try:
        load_stored(fit, slug)
    except FitError as exc:
        return str(exc)
    return None


def apply_verdict(
    card_path: Path,
    verdict_path: Path,
    one_line_path: Path | None,
    repo: Path | None = None,
) -> int:
    root = repo if repo is not None else ROOT
    original = _read_object(card_path, "card")
    slug = card_path.stem
    verdict = parse_verdict(verdict_path)
    name = original.get("name") if isinstance(original.get("name"), str) and original.get("name").strip() else card_path.stem
    proposed = verdict["proposed_stage"]
    pr = _rules()
    rules = _load_rules(root)
    # Retype and link on a copy. A refusal ledger is written from original.
    # Evidence files live next to the card (the lane worktree). Rules use root.
    card = retype_evidence(original, _files_root(card_path, root), slug)
    linked: str | None = None
    if RANK[proposed] >= RANK["I3"]:
        card, linked, _note = link_main_receipt(card, root, slug)
    results = rule_results(name, card, verdict, root, slug, proposed)
    failed = [(rid, detail) for rid, ok, detail in results if not ok]
    verdict_rel = _rel(root, verdict_path)
    old = original.get("integration_stage")
    old_stage = _stage(old)

    def _refuse() -> None:
        ledgered = dict(original)
        if pr.append_ledger(ledgered, pr.ledger_entry(rules, "stage", old, proposed, "refuse", results, _today(), verdict_rel)):
            _write_json(card_path, ledgered)
        if any(rid == "R-not-excluded" for rid, _d in failed):
            raise Refuse(f"excluded: {slug}")
        allowed, _evidence, _tier, reason = decide_ceiling(name, card, verdict, root, slug)
        raise Refuse(f"above-ceiling: proposed {proposed} is above allowed {allowed} ({reason})")

    blocked = _loop_block(root, slug)
    moving_up = proposed in RANK and (
        old_stage is None or RANK[proposed] > RANK.get(old_stage, -1)
    )
    if blocked and moving_up:
        if failed:
            _refuse()
        raise Refuse(f"excluded: {slug} {blocked}")

    if failed:
        if any(rid == "R-not-excluded" for rid, _d in failed):
            _refuse()
        allowed, _evidence, _tier, reason = decide_ceiling(name, card, verdict, root, slug)
        if (
            old_stage is not None
            and allowed in RANK
            and RANK[allowed] > RANK[old_stage]
            and RANK[allowed] < RANK[proposed]
        ):
            target_results = rule_results(name, card, verdict, root, slug, allowed)
            if target_results and all(ok for _rid, ok, _d in target_results):
                updated = dict(card)
                updated["integration_stage"] = allowed
                pr.append_ledger(
                    updated,
                    pr.ledger_entry(rules, "stage", old, allowed, "promote", target_results, _today(), verdict_rel),
                )
                _write_json(card_path, updated)
                if linked is not None:
                    sys.stdout.write(f"linked {linked}\n")
                sys.stdout.write(f"clamped {proposed} -> {allowed}\n")
                _emit(one_line_path, render_one_line("PROMOTE", allowed, verdict))
                return 0
        _refuse()
    action = movement(old, proposed)
    if action == "DEMOTE":
        # Stage writes are monotonic. An older or weaker verdict never lowers
        # a card; only the I3 recheck demote path may (catalog_i3_recheck.py).
        sys.stdout.write(f"kept {old_stage}: verdict proposes {proposed}; apply never lowers a stage\n")
        _emit(one_line_path, render_one_line("STAY", old_stage, verdict))
        return 0
    updated = dict(card)
    updated["integration_stage"] = proposed
    if action != "STAY":
        result = "promote" if action == "PROMOTE" else "demote"
        pr.append_ledger(updated, pr.ledger_entry(rules, "stage", old, proposed, result, results, _today(), verdict_rel))
    if updated != original:
        _write_json(card_path, updated)
    if linked is not None:
        sys.stdout.write(f"linked {linked}\n")
    _emit(one_line_path, render_one_line(action, proposed, verdict))
    return 0


VERDICT_FIXED = frozenset({"R-value-gate", "R-modularity-gate", "S-sandlock-verdict", "R-not-excluded"})


_I_ORDER = ("I0", "I1", "I2", "I3", "I4")


def card_at_stage(card_path: Path, verdict_path: Path) -> bool:
    """True when the card's integration_stage is already at or above the
    verdict's proposed_stage (both I0-I4), so an apply could only add a no-op
    or a refusal row. The tick skips those: a land that a pre-FU lane already
    promoted with its own bound apply is not re-judged by the nonce rule."""
    try:
        card = json.loads(card_path.read_text(encoding="utf-8"))
        verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False
    have = card.get("integration_stage") if isinstance(card, dict) else None
    want = verdict.get("proposed_stage") if isinstance(verdict, dict) else None
    if have not in _I_ORDER or want not in _I_ORDER:
        return False
    return _I_ORDER.index(have) >= _I_ORDER.index(want)


def retry_refused(root: Path) -> list[str]:
    """Re-apply the recorded verdict of each rule-refused card once main is green."""
    import contextlib
    import io
    pr = _rules()
    rules = _load_rules(root)
    stages = root / "data" / "stages"
    out: list[str] = []
    green: bool | None = None
    for path in sorted(p for p in stages.glob("*.json") if not p.name.startswith("_")):
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        history = card.get("promotion_history") if isinstance(card, dict) else None
        if not isinstance(history, list):
            continue
        last = [e for e in history if isinstance(e, dict) and e.get("kind") == "stage"]
        if not last or last[-1].get("result") != "refuse":
            continue
        entry = last[-1]
        ids = [f.get("rule") for f in entry.get("failed", []) if isinstance(f, dict)]
        slug = path.stem
        if any(pr.is_hard_stop(rules, rid) for rid in ids if isinstance(rid, str)):
            out.append(f"hold\t{slug}\thard-stop")
            continue
        if any(rid in VERDICT_FIXED for rid in ids):
            out.append(f"hold\t{slug}\tverdict-fixed")
            continue
        verdict_rel = entry.get("verdict")
        verdict_path = root / verdict_rel if isinstance(verdict_rel, str) and verdict_rel else None
        if verdict_path is None or not verdict_path.is_file():
            out.append(f"hold\t{slug}\tno-verdict")
            continue
        if green is None:
            from scripts.catalog_park_retry import main_green, main_sha
            green = main_green(root, main_sha(root))
        if not green:
            out.append(f"hold\t{slug}\tmain-not-green")
            continue
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                apply_verdict(path, verdict_path, None, root)
        except Refuse as exc:
            text = str(exc)
            fresh = json.loads(path.read_text(encoding="utf-8")).get("promotion_history") or [{}]
            failed = [f.get("rule") for f in fresh[-1].get("failed", []) if isinstance(f, dict)]
            out.append(f"refuse\t{slug}\t{','.join(failed) or text}")
            continue
        out.append(f"promote\t{slug}\t{entry.get('to')}")
    return out


def _intent_notes(tools: dict) -> list[tuple[str, str]]:
    notes = []
    for name in sorted(tools):
        intent = tools[name].get("intent")
        if isinstance(intent, str) and intent.strip() and canonical_intent(intent) is None:
            notes.append((name, intent.strip()))
    return notes


def render_report(tools: dict, root: Path) -> str:
    mismatches = []
    for name in sorted(tools):
        card = tools[name]
        stage = _stage(card.get("integration_stage"))
        allowed, evidence_stage, tier, reason = decide_ceiling(name, card, None, root, slug_for(name))
        if stage is None:
            mismatches.append((name, str(card.get("integration_stage")), evidence_stage, tier, allowed, reason))
            continue
        if RANK[stage] > RANK[allowed]:
            mismatches.append((name, stage, evidence_stage, tier, allowed, reason))
    lines = [REPORT_INTRO.rstrip(), "", f"Scanned {len(tools)} cards. Mismatches {len(mismatches)}.", ""]
    lines.append("| Tool | Stage | Evidence ceiling | Tier ceiling | Allowed | Why |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    if not mismatches:
        lines.append("| (none) | - | - | - | - | - |")
    for name, stage, evidence_stage, tier, allowed, reason in mismatches:
        why = reason.replace("|", "/")
        lines.append(
            f"| {name} | {stage} | {evidence_stage} | {tier or '-'} | {allowed} | {why} |"
        )
    lines.append("")
    lines.append("## Intent values outside the enum")
    lines.append("")
    lines.append(
        "Existing card intent strings are left in place. "
        "New verdict writes must use the enum or an alias."
    )
    lines.append(
        "Enum: " + ", ".join(f"`{item}`" for item in INTENT_ENUM) + "."
    )
    alias_bits = [f"`{src}` -> `{dst}`" for src, dst in INTENT_ALIASES.items()]
    lines.append("Aliases: " + ", ".join(alias_bits) + ".")
    lines.append("")
    notes = _intent_notes(tools)
    lines.append("| Tool | Intent |")
    lines.append("| --- | --- |")
    if not notes:
        lines.append("| (none) | - |")
    for name, intent in notes:
        lines.append(f"| {name} | `{intent}` |")
    lines.append("")
    return "\n".join(lines)


def scan(root: Path, report_path: Path) -> int:
    try:
        doc = load_stages(root)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise Refuse(f"malformed-card: {exc}") from exc
    tools = doc.get("tools") or {}
    text = render_report(tools, root)
    _write_text(report_path, text)
    sys.stdout.write(text)
    return 0


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _abs(text: str) -> Path:
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply a catalog VERDICT.json or scan ceiling mismatches.")
    parser.add_argument("--card", help="Stage card JSON. Written only when the proposed stage is legal.")
    parser.add_argument("--verdict", help="VERDICT.json (metric, threshold, gates, proposed_stage).")
    parser.add_argument("--write-one-line", metavar="PATH", help="Write the generated one-line VERDICT here.")
    parser.add_argument("--scan", action="store_true", help="Report cards above the evidence ceiling. Does not write cards.")
    parser.add_argument("--root", default="", help="Repo root for --scan. Default: this repo.")
    parser.add_argument("--report", default="", help="Mismatch report path. Default: eval/catalog-verdicts/CEILING-MISMATCHES.md under --root.")
    parser.add_argument("--retry-refused", action="store_true", help="Re-apply rule-refused cards once main is green. Prints promote, refuse, or hold per card.")
    parser.add_argument("--at-stage", action="store_true",
                        help="With --card and --verdict: exit 0 if the card is already at or above the proposed I-stage, else 3. Writes nothing.")
    parser.add_argument("--bind-land", default="", metavar="SHA:NONCE",
                        help="Integrate lane: a receipt counts only with this main_sha and land_nonce. SHA may be 'none'.")
    args = parser.parse_args(argv)
    if args.at_stage:
        if not args.card or not args.verdict:
            return 2
        return 0 if card_at_stage(Path(args.card), Path(args.verdict)) else 3
    try:
        if args.bind_land:
            sha, sep, nonce = args.bind_land.partition(":")
            if not sep or not nonce or not (sha == "none" or _SHA.fullmatch(sha)):
                raise Refuse("bad --bind-land: want SHA:NONCE")
            os.environ[_BIND_ENV] = f"{sha}:{nonce}"
        if args.retry_refused:
            root = _abs(args.root) if args.root else ROOT
            for line in retry_refused(root):
                print(line)
            return 0
        if args.scan:
            if args.card or args.verdict or args.write_one_line:
                raise Refuse("scan-only: --scan does not take --card, --verdict, or --write-one-line")
            root = _abs(args.root) if args.root else ROOT
            report = _abs(args.report) if args.report else root / "eval" / "catalog-verdicts" / "CEILING-MISMATCHES.md"
            return scan(root, report)
        if not args.card:
            raise Refuse("missing-card: pass --card and --verdict, or pass --scan")
        if not args.verdict:
            raise Refuse("missing-verdict: pass --verdict")
        one_line = _abs(args.write_one_line) if args.write_one_line else None
        root = _abs(args.root) if args.root else None
        return apply_verdict(_abs(args.card), _abs(args.verdict), one_line, root)
    except Refuse as exc:
        sys.stderr.write(f"refused: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
