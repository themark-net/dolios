#!/usr/bin/env python3
"""Raise tier_ceiling when the promotion rules pass (data/promotion-rules.json).

Rule-based promotion (operator decision 2026-11-10, 7:04am PT)
    Nobody signs off. A card's ceiling is raised when every rule in the
    rules file's "ceiling" table passes for its track (default or security).
    Default track: I3 when not excluded, no hard stop, classifiable, and the
    latest verdict passes both gates. Security track (a scanner or guard):
    I2 for the sandlock trial, then I3 when the trial is clean, its profile
    is read-only, and the card is wired advisory, non-blocking, or deny-only
    with a fail-open test. Each raise and each refusal writes the rule IDs
    that passed and failed to the card's promotion_history (kind ceiling).
    A refusal with no verdict yet and no hard stop is not written.

Hard stops (the only rules that write a needs-mark row)
    HS-live-money, HS-release-deploy, HS-secrets, HS-runtime-takeover,
    HS-gpu-unapproved, HS-pull-over-25gb-unapproved. GPU and over-25 GB
    blocks are cleared per slug by eval/catalog-queue/approvals.tsv in the
    private ops checkout (scripts/ops_paths.py). --launch-check prints
    skip <slug> gpu-driver for a card with an approved block, because the
    loop must not start GPU lanes in parallel: scripts/gpu_lane_driver.sh
    runs them one at a time.

--launch-check prints launch or skip with the failed rule ID. A security
card below I2 with a ceiling of I2 or more launches with reason
security-sandbox: the loop starts the eval lane with DOLIOS_LANE_SANDBOX=sandlock.

Writes only tier_ceiling and ceiling_history. Never lowers a ceiling.
Never edits a card whose ceiling is already I3 or I4. --dry-run writes nothing.

Risk class
    The card field risk_class wins when it is security, live-money,
    runtime-takeover, or none. Otherwise a keyword classifier reads tags,
    catalog_tags, uses, features, and next_gate. Two classes at once, an
    invalid risk_class, or no classifiable text yields unknown. unknown
    fails safe and is not raised.

Word lists (whole tokens, hyphenated compounds kept)
    security: security, secret, secrets, credential, credentials, password,
    pentest, penetration, exploit, vulnerability, sast
    secrets handling (hard stop): keyring, vault, password-manager,
    secrets-manager, secret-store, credential-store, credential-helper
    live-money: trading, broker, payment, payments, wallet, invoice, bank,
    funds, stripe, live-money
    runtime-takeover: runtime-takeover, takeover, privilege, sudo, rootkit,
    host-control
    gpu: gpu, vulkan, rocm, hip, cuda, weights
    launch block (also never raised): release, deploy, deployment
    A size strictly over 25 GB or 25 GiB in that text is pull-over-25gb.

Latest verdict
    eval/**/<slug>/VERDICT.json, last path in sorted order. Both gates must
    pass. The date defaults to America/Los_Angeles today, or --date, or
    DOLIOS_LOOP_TODAY.

Exclusions
    A slug listed in eval/catalog-queue/exclusions.tsv is refused. The card
    is not written. atomic-task-graph-atg stays on that list. Passing gates
    do not raise it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.catalog_eval_queue import QueueError, exclusion_reason  # noqa: E402

STAGES = ("I0", "I1", "I2", "I3", "I4")
RANK = {stage: index for index, stage in enumerate(STAGES)}
RISK_ENUM = ("security", "live-money", "runtime-takeover", "secrets", "none")
TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SIZE_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(gb|gib)\b", re.IGNORECASE)

SECURITY_TOKENS = frozenset({
    "security", "secret", "secrets", "credential", "credentials", "password",
    "pentest", "penetration", "exploit", "vulnerability", "sast",
})
SECRETS_TOKENS = frozenset({
    "keyring", "vault", "password-manager", "secrets-manager", "secret-store",
    "secrets-store", "credential-store", "credential-helper", "secrets-handling",
})
LIVE_MONEY_TOKENS = frozenset({
    "trading", "broker", "payment", "payments", "wallet", "invoice", "bank",
    "funds", "stripe", "live-money",
})
RUNTIME_TOKENS = frozenset({
    "runtime-takeover", "takeover", "privilege", "sudo", "rootkit", "host-control",
})
GPU_TOKENS = frozenset({"gpu", "vulkan", "rocm", "hip", "cuda", "weights"})
RELEASE_TOKENS = frozenset({"release", "deploy", "deployment"})
TEXT_FIELDS = ("uses", "features", "tags", "catalog_tags", "next_gate")


class RaiseError(Exception):
    """A named failure. No card is written after the failing card."""


def pt_today() -> str:
    override = os.environ.get("DOLIOS_LOOP_TODAY", "").strip()
    if override:
        return override
    return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


def tokens_of(card: dict) -> set[str]:
    found: set[str] = set()
    for key in TEXT_FIELDS:
        value = card.get(key)
        blobs: list[str] = []
        if isinstance(value, str):
            blobs.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    blobs.append(item)
        for blob in blobs:
            found.update(TOKEN_RE.findall(blob.lower()))
    return found


def text_of(card: dict) -> str:
    parts: list[str] = []
    for key in TEXT_FIELDS:
        value = card.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(item for item in value if isinstance(item, str))
    return "\n".join(parts)


def size_over_25(card: dict) -> bool:
    for match in SIZE_RE.finditer(text_of(card)):
        try:
            number = float(match.group(1))
        except ValueError:
            continue
        if number > 25:
            return True
    return False


def classify_risk(card: dict) -> str:
    """Return security, live-money, runtime-takeover, none, or unknown."""
    raw = card.get("risk_class")
    if isinstance(raw, str) and raw.strip():
        key = raw.strip().lower()
        if key in RISK_ENUM:
            return key
        return "unknown"
    if raw not in (None, ""):
        return "unknown"
    tokens = tokens_of(card)
    if not tokens:
        return "unknown"
    hits: list[str] = []
    if tokens & SECURITY_TOKENS:
        hits.append("security")
    if tokens & LIVE_MONEY_TOKENS:
        hits.append("live-money")
    if tokens & RUNTIME_TOKENS:
        hits.append("runtime-takeover")
    if tokens & SECRETS_TOKENS:
        hits.append("secrets")
    if len(hits) > 1:
        return "unknown"
    if len(hits) == 1:
        return hits[0]
    return "none"


def has_gpu(tokens: set[str]) -> bool:
    """gpu, vulkan, rocm, hip, and cuda match inside a hyphenated tag. weights matches whole."""
    if "weights" in tokens:
        return True
    parts: set[str] = set()
    for token in tokens:
        parts.update(token.split("-"))
    return bool(parts & {"gpu", "vulkan", "rocm", "hip", "cuda"})


APPROVABLE = ("gpu", "pull-over-25gb", "live-money", "release-deploy", "runtime-takeover", "secrets")
APPROVALS_REL = "eval/catalog-queue/approvals.tsv"
APPROVALS_HEADER = "slug	block	decided	note"
APPROVAL_STAGES = ("*",) + STAGES
PULL_LIMIT_GB = 25.0
GB = 1_000_000_000  # decimal GB, as model downloads are published

# Structured resource and action fields. Card prose (uses, features, tags,
# catalog_tags, next_gate) never blocks a sandboxed eval launch. At host
# promotion it still gates a category whose structured field is absent.
DOWNLOAD_GB_KEYS = ("download_gb", "measured_download_gb", "artifact_gb", "pull_gb")
DOWNLOAD_GIB_KEYS = ("download_gib", "measured_download_gib", "artifact_gib")
DOWNLOAD_BYTES_KEYS = ("download_bytes", "artifact_bytes", "measured_bytes", "measured_download_bytes")
ARTIFACT_PATH_KEYS = ("artifact_path", "local_artifact")
GPU_KEYS = ("requires_gpu", "gpu_required", "gpu_device", "device_passthrough", "host_model_lock")
MANIFEST_KEYS = ("resources", "resource_manifest", "measured")
ACTION_KEYS = ("planned_actions", "host_actions", "observed_effects", "observed_findings", "sandbox_findings")
ACTION_ALIASES = {
    "gpu": "gpu",
    "pull-over-25gb": "pull-over-25gb",
    "live-money": "live-money",
    "release-deploy": "release-deploy",
    "release": "release-deploy",
    "deploy": "release-deploy",
    "runtime-takeover": "runtime-takeover",
    "secrets": "secrets",
}
CATEGORY_RULE = {
    "live-money": "HS-live-money",
    "release-deploy": "HS-release-deploy",
    "secrets": "HS-secrets",
    "runtime-takeover": "HS-runtime-takeover",
    "gpu": "HS-gpu-unapproved",
    "pull-over-25gb": "HS-pull-over-25gb-unapproved",
}
RULE_CATEGORY = {rid: cat for cat, rid in CATEGORY_RULE.items()}
STOP_ORDER = ["HS-live-money", "HS-release-deploy", "HS-secrets", "HS-runtime-takeover",
              "HS-gpu-unapproved", "HS-pull-over-25gb-unapproved"]


class ApprovalSet(frozenset):
    """Approved categories for one slug. Behaves like the old frozenset of
    blocks; .stages maps a category to the stages its rows name ("*" = any)."""

    def __new__(cls, blocks=(), stages: dict | None = None):
        obj = super().__new__(cls, blocks)
        obj.stages = {k: frozenset(v) for k, v in (stages or {}).items()}
        return obj

    def allows(self, block: str, stage: str | None) -> bool:
        """True when a row approves block at stage. A row naming stage S covers
        S and every later stage. A legacy row (no stage) covers every stage."""
        if block not in self:
            return False
        scopes = self.stages.get(block) or frozenset({"*"})
        if "*" in scopes or stage is None:
            return True
        want = RANK.get(stage, 0)
        return any(RANK.get(s, 99) <= want for s in scopes)


def _stage_token(text: str) -> str | None:
    key = text.strip()
    if key in ("*", "all", "any"):
        return "*"
    up = key.upper()
    return up if up in STAGES else None


def load_approvals(root: Path) -> dict[str, ApprovalSet]:
    """slug -> ApprovalSet. A missing file is no approvals. Bad rows raise RaiseError.

    Legacy rows: slug, block, decided, note (or slug, block). Optional stage
    column: header "slug block decided note stage", or slug, block, stage.
    block is one of the six categories: gpu, pull-over-25gb, live-money,
    release-deploy, runtime-takeover, secrets.
    When the header has a stage column, every row must fill it with an
    explicit stage or *; a blank or missing stage cell raises RaiseError.
    """
    from scripts.ops_paths import ops_path

    path = ops_path(APPROVALS_REL, Path(root))
    if not path.is_file():
        return {}
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].rstrip("\r").split("	") if lines else []
    header = [h.strip() for h in header]
    if header[:4] != APPROVALS_HEADER.split("	") and header != ["slug", "block"]:
        raise RaiseError(f"{APPROVALS_REL}: header must be {APPROVALS_HEADER!r}")
    stage_col = header.index("stage") if "stage" in header else None
    found: dict[str, set[str]] = {}
    stages: dict[str, dict[str, set[str]]] = {}
    date_re = re.compile(r"\d{4}-\d{2}-\d{2}")
    for lineno, raw in enumerate(lines[1:], start=2):
        if not raw.strip():
            continue
        parts = [part.strip() for part in raw.rstrip("\r").split("	")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise RaiseError(f"{APPROVALS_REL}:{lineno}: need at least slug and block")
        slug, block = parts[0], parts[1]
        block = ACTION_ALIASES.get(block, block)
        if block not in APPROVABLE:
            raise RaiseError(f"{APPROVALS_REL}:{lineno}: block must be one of {', '.join(APPROVABLE)}")
        stage = "*"
        if stage_col is not None:
            # The header names a stage column: a blank cell or a missing
            # column is not an approval for every stage. Fail closed.
            if len(parts) <= stage_col or not parts[stage_col]:
                raise RaiseError(f"{APPROVALS_REL}:{lineno}: stage is blank or missing; "
                                 "write *, I0, I1, I2, I3, or I4")
            stage = _stage_token(parts[stage_col]) or ""
        elif len(parts) == 3 and not date_re.fullmatch(parts[2]):
            stage = _stage_token(parts[2]) or ""
        elif len(parts) == 5 and stage_col is None:
            stage = _stage_token(parts[4]) or ""
        if not stage:
            raise RaiseError(f"{APPROVALS_REL}:{lineno}: stage must be *, I0, I1, I2, I3, or I4")
        if len(parts) >= 4 or (len(parts) == 3 and stage == "*" and not date_re.fullmatch(parts[2])):
            decided = parts[2]
            if not date_re.fullmatch(decided):
                raise RaiseError(f"{APPROVALS_REL}:{lineno}: decided must be YYYY-MM-DD")
            if not parts[3]:
                raise RaiseError(f"{APPROVALS_REL}:{lineno}: need slug, block, decided, note")
        elif len(parts) == 3 and not date_re.fullmatch(parts[2]) and stage == "*":
            raise RaiseError(f"{APPROVALS_REL}:{lineno}: decided must be YYYY-MM-DD")
        if len(parts) > max(4, (stage_col or 0) + 1):
            raise RaiseError(f"{APPROVALS_REL}:{lineno}: too many columns")
        found.setdefault(slug, set()).add(block)
        stages.setdefault(slug, {}).setdefault(block, set()).add(stage)
    return {slug: ApprovalSet(blocks, stages.get(slug)) for slug, blocks in found.items()}


def _blobs(card: dict) -> list[dict]:
    out = [card]
    for key in MANIFEST_KEYS:
        value = card.get(key)
        if isinstance(value, dict):
            out.append(value)
    return out


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def structured_download_gb(card: dict, root: Path | None = None) -> tuple[float, str] | None:
    """Largest measured or declared artifact size in GB, with its source.

    Reads structured fields only (download_gb, download_bytes, ... on the card
    or in resources / resource_manifest / measured), plus the byte size of a
    local artifact_path under root. Card prose is never read.
    """
    best: tuple[float, str] | None = None

    def keep(gb: float, source: str) -> None:
        nonlocal best
        if best is None or gb > best[0]:
            best = (gb, source)

    for blob in _blobs(card):
        where = "" if blob is card else "manifest "
        for key in DOWNLOAD_GB_KEYS:
            n = _number(blob.get(key))
            if n is not None and n >= 0:
                keep(n, f"{where}{key} {n:g}")
        for key in DOWNLOAD_GIB_KEYS:
            n = _number(blob.get(key))
            if n is not None and n >= 0:
                keep(n * (1024 ** 3) / GB, f"{where}{key} {n:g}")
        for key in DOWNLOAD_BYTES_KEYS:
            n = _number(blob.get(key))
            if n is not None and n >= 0:
                keep(n / GB, f"{where}{key} {int(n)}")
        for key in ARTIFACT_PATH_KEYS:
            rel = blob.get(key)
            if root is None or not isinstance(rel, str) or not rel.strip():
                continue
            rel = rel.strip()
            if rel.startswith("/") or ".." in Path(rel).parts:
                continue
            path = Path(root) / rel
            if path.is_file():
                size = path.stat().st_size
                keep(size / GB, f"{where}{key} {rel} {size} bytes")
    return best


def _truthy(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes"))


def structured_gpu(card: dict) -> str:
    """Source text when the card explicitly requests the GPU, else empty."""
    for blob in _blobs(card):
        for key in GPU_KEYS:
            if _truthy(blob.get(key)):
                return f"{key} true"
    if "gpu" in structured_actions(card):
        return "planned action gpu"
    return ""


def structured_actions(card: dict) -> dict[str, str]:
    """category -> source field for declared or observed actions."""
    found: dict[str, str] = {}
    sources: list[tuple[str, object]] = [(key, card.get(key)) for key in ACTION_KEYS]
    for key in MANIFEST_KEYS:
        value = card.get(key)
        if isinstance(value, dict):
            sources.append((f"{key}.actions", value.get("actions")))
    for key, value in sources:
        items: list[str] = []
        if isinstance(value, str):
            items = [value]
        elif isinstance(value, list):
            items = [item for item in value if isinstance(item, str)]
        elif isinstance(value, dict):
            items = [k for k, v in value.items() if isinstance(k, str) and _truthy(v)]
        for item in items:
            cat = ACTION_ALIASES.get(item.strip().lower())
            if cat and cat not in found:
                found[cat] = key
    return found


def card_blocks(card: dict, root: Path | None = None) -> list[str]:
    """Structured resource blocks on the card (pull-over-25gb, gpu), in check order."""
    blocks: list[str] = []
    size = structured_download_gb(card, root)
    if size is not None and size[0] > PULL_LIMIT_GB:
        blocks.append("pull-over-25gb")
    if structured_gpu(card):
        blocks.append("gpu")
    return blocks


def block_reason(card: dict, approved: frozenset[str] = frozenset(), root: Path | None = None) -> str:
    """gpu, pull-over-25gb, or empty when no structured block is unapproved."""
    for block in card_blocks(card, root):
        if not _allows(approved, block, "I3"):
            return block
    return ""


def _allows(approved: frozenset[str], block: str, stage: str | None) -> bool:
    allows = getattr(approved, "allows", None)
    if callable(allows):
        return bool(allows(block, stage))
    return block in approved


def needs_gpu_driver(card: dict, approved: frozenset[str]) -> bool:
    """True when the operator approved a GPU or over-25 GB run for this slug.

    The loop must not start those lanes; scripts/gpu_lane_driver.sh runs them
    one at a time.
    """
    return "gpu" in approved or "pull-over-25gb" in approved


HARD_CLASSES = {
    "live-money": "HS-live-money",
    "runtime-takeover": "HS-runtime-takeover",
    "secrets": "HS-secrets",
}


def risk_track(card: dict) -> str:
    """security, none, or unknown. Hard-stop classes are separate (hard_stops)."""
    raw = card.get("risk_class")
    if isinstance(raw, str) and raw.strip():
        key = raw.strip().lower()
        if key not in RISK_ENUM:
            return "unknown"
        return "security" if key == "security" else "none"
    if raw not in (None, ""):
        return "unknown"
    tokens = tokens_of(card)
    if not tokens:
        return "unknown"
    return "security" if tokens & SECURITY_TOKENS else "none"


def prose_hints(card: dict) -> list[str]:
    """Prose keyword and size hits. Reporting only; the host-promotion fallback
    reads the same hits through prose_fallback_stops."""
    hints: list[str] = []
    tokens = tokens_of(card)
    for name, words in (("live-money", LIVE_MONEY_TOKENS), ("runtime-takeover", RUNTIME_TOKENS),
                        ("secrets", SECRETS_TOKENS)):
        hit = sorted(tokens & words)
        if hit:
            hints.append(f"{name}: card text names {', '.join(hit)}")
    if tokens & RELEASE_TOKENS or any(part in RELEASE_TOKENS for token in tokens for part in token.split("-")):
        hints.append("release-deploy: card text names a release or deploy")
    if has_gpu(tokens):
        hints.append("gpu: card text names a GPU run")
    if size_over_25(card):
        hints.append("pull-over-25gb: card text names a size over 25 GB")
    return hints


def host_only_scope(card: dict) -> bool:
    """hard_stop_scope limits the stop to a real (host) install."""
    scope = card.get("hard_stop_scope")
    if not isinstance(scope, str):
        return False
    low = scope.lower()
    return "real install" in low or "host install" in low or "install only" in low or "host promotion" in low


def _integrate_launch(card: dict, root: Path | None) -> bool:
    """True when launching this card starts an integrate lane (I2, ceiling I3
    or I4, no receipt yet): the host-install path."""
    if card.get("integration_stage") != "I2" or card.get("tier_ceiling") not in ("I3", "I4"):
        return False
    evidence = card.get("evidence") or []
    if isinstance(evidence, list) and any(
        isinstance(item, str) and item.strip().lower().startswith("receipt:") for item in evidence
    ):
        return False
    slug = card.get("slug")
    if root is not None and isinstance(slug, str) and slug:
        if (Path(root) / "eval" / "integrate" / slug / "receipt.json").is_file():
            return False
    return True


def is_sandboxed(card: dict, target: str | None, mode: str | None, root: Path | None = None) -> bool:
    """Sandboxed eval: a launch of an I0/I1 card, or a move to I1 or I2.

    A launch of an I2 card whose hard_stop_scope limits the stop to a real
    install is sandboxed too, unless that launch is an integrate lane.
    """
    if mode == "launch":
        stage = card.get("integration_stage")
        if stage in (None, "", "I0", "I1"):
            return True
        return stage == "I2" and host_only_scope(card) and not _integrate_launch(card, root)
    return target in ("I1", "I2")


def _risk_class_declared(card: dict) -> bool:
    """True when risk_class is one of the enum values (structured risk)."""
    raw = card.get("risk_class")
    return isinstance(raw, str) and raw.strip().lower() in RISK_ENUM


def _action_fields_present(card: dict) -> bool:
    """True when the card declares any planned or observed action field."""
    for key in ACTION_KEYS:
        if key in card and card.get(key) not in (None, "", [], {}):
            return True
    for key in MANIFEST_KEYS:
        value = card.get(key)
        if isinstance(value, dict) and value.get("actions") not in (None, "", [], {}):
            return True
    return False


def _gpu_field_present(card: dict) -> bool:
    """True when a structured GPU field exists, even when it says false."""
    for blob in _blobs(card):
        for key in GPU_KEYS:
            if key in blob and blob.get(key) not in (None, ""):
                return True
    return "gpu" in structured_actions(card)


def prose_fallback_stops(card: dict, approved: frozenset[str] = frozenset(),
                         stage: str | None = "I3", root: Path | None = None) -> dict[str, str]:
    """category -> detail for the prose hard stops the base rules raised.

    Host-promotion fallback while cards carry no structured risk or resource
    fields: a category falls back to card prose only when the structured
    field for that category is absent. A declared risk_class (any enum value)
    ends the prose scan for live-money, runtime-takeover, and secrets, as on
    the base rules. Declared action fields end the release-deploy prose scan,
    a structured GPU field (even false) ends the GPU prose scan, and a
    structured or measured size ends the size prose scan.
    """
    found: dict[str, str] = {}
    tokens = tokens_of(card)
    actions = structured_actions(card)
    if not _risk_class_declared(card):
        for name, words in (("live-money", LIVE_MONEY_TOKENS), ("runtime-takeover", RUNTIME_TOKENS),
                            ("secrets", SECRETS_TOKENS)):
            hit = sorted(tokens & words)
            if hit and name not in actions:
                found[name] = f"card text names {', '.join(hit)} (prose fallback; no structured risk field)"
    if not _action_fields_present(card) and (
        tokens & RELEASE_TOKENS or any(part in RELEASE_TOKENS for token in tokens for part in token.split("-"))
    ):
        found["release-deploy"] = "card text names a release or deploy (prose fallback; no structured action field)"
    if not _gpu_field_present(card) and has_gpu(tokens) and not _allows(approved, "gpu", stage):
        found["gpu"] = f"card text names a GPU run (prose fallback; no structured GPU field); no gpu row in approvals.tsv for {stage}"
    if structured_download_gb(card, root) is None and size_over_25(card) and not _allows(approved, "pull-over-25gb", stage):
        found["pull-over-25gb"] = ("card text is over 25 GB (prose fallback; no structured size); "
                                   f"no pull-over-25gb row in approvals.tsv for {stage}")
    return found


def _approval_stage(card: dict, target: str | None, mode: str | None) -> str:
    """Stage a stage-scoped approval is checked against.

    Apply and ceiling use their target. A host-promotion launch (an integrate
    launch of an I2 card, or a launch of an I3 or I4 card) is checked against
    the stage that launch installs: I3 for an I2 card, else the card stage.
    """
    if mode == "launch":
        if card.get("integration_stage") == "I4":
            return "I4"
        return "I3"
    return target if target in RANK else "I3"


def hard_stops(card: dict, approved: frozenset[str] = frozenset(), *, target: str | None = "I3",
               mode: str | None = None, root: Path | None = None) -> list[tuple[str, str]]:
    """(rule ID, detail) for every hard stop that applies. Empty when none.

    Hard stops read structured fields: risk_class, planned or observed
    actions, explicit GPU requests, and measured or declared download sizes.
    At host promotion, a category whose structured field is absent falls back
    to the card prose hints (prose_fallback_stops).
    They apply to host promotion (target I3 or I4, or an integrate launch of
    an I2+ card). Sandboxed eval launches and moves to I1 or I2 are contained
    by the lane cage and are never blocked by a hard stop.
    """
    if is_sandboxed(card, target, mode, root):
        return []
    stage = _approval_stage(card, target, mode)
    found: dict[str, str] = {}
    raw = card.get("risk_class")
    key = raw.strip().lower() if isinstance(raw, str) else ""
    if key in HARD_CLASSES:
        found[key] = f"risk_class {key}"
    for cat, source in structured_actions(card).items():
        if cat in HARD_CLASSES or cat == "release-deploy":
            found.setdefault(cat, f"{source} names {cat}")
    gpu = structured_gpu(card)
    if gpu and not _allows(approved, "gpu", stage):
        found["gpu"] = f"{gpu}; no gpu row in approvals.tsv for {stage}"
    size = structured_download_gb(card, root)
    if size is not None and size[0] > PULL_LIMIT_GB and not _allows(approved, "pull-over-25gb", stage):
        found["pull-over-25gb"] = f"measured download {size[0]:.2f} GB ({size[1]}) is over 25 GB; no pull-over-25gb row in approvals.tsv for {stage}"
    # Host promotion only (sandboxed calls returned above): prose hints still
    # gate a category whose structured field the card does not carry.
    for cat, detail in prose_fallback_stops(card, approved, stage, root).items():
        found.setdefault(cat, detail)
    out: list[tuple[str, str]] = []
    for cat, detail in found.items():
        if cat in approved and _allows(approved, cat, stage) and cat not in ("gpu", "pull-over-25gb"):
            continue
        out.append((CATEGORY_RULE[cat], detail))
    out.sort(key=lambda item: STOP_ORDER.index(item[0]))
    return out


def disk_need_gb(root: Path, slug: str, default: int = 40) -> int:
    """Disk GB a pull needs: structured or measured artifact size, else default."""
    import math
    path = Path(root) / "data" / "stages" / f"{slug}.json"
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default
    if not isinstance(card, dict):
        return default
    size = structured_download_gb(card, Path(root))
    if size is None:
        return default
    return int(math.ceil(size[0]))


def latest_verdict(root: Path, slug: str) -> tuple[Path | None, dict | None]:
    """Last sorted eval/<dir>/<slug>/VERDICT.json. Missing file yields (None, None)."""
    base = root / "eval"
    if not base.is_dir():
        return None, None
    found = sorted(path for path in base.glob(f"**/{slug}/VERDICT.json") if path.is_file())
    if not found:
        return None, None
    path = found[-1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return path, None
    if not isinstance(data, dict):
        return path, None
    return path, data


def gates_pass(verdict: dict | None) -> bool:
    if not isinstance(verdict, dict):
        return False
    return verdict.get("value_gate") == "pass" and verdict.get("modularity_gate") == "pass"


def _ceiling(card: dict) -> str | None:
    value = card.get("tier_ceiling")
    if isinstance(value, str) and value.strip() in RANK:
        return value.strip()
    return None


def _rules():
    from scripts import promotion_rules
    return promotion_rules


def plan(card: dict, verdict: dict | None, approved: frozenset[str] = frozenset(),
         root: Path | None = None, slug: str = "") -> dict:
    """Decide a ceiling raise by the rules. Keys: action, reason, target, results, hard."""
    pr = _rules()
    rules = pr.load_rules(root)
    current = _ceiling(card)
    if current is not None and RANK[current] > RANK["I3"]:
        return {"action": "skip", "reason": "ceiling above I3", "target": current, "results": [], "hard": False}
    if current == "I3":
        return {"action": "skip", "reason": "ceiling already I3", "target": current, "results": [], "hard": False}
    ctx = pr.Ctx(card=card, slug=slug or str(card.get("slug") or ""), root=Path(root) if root else ROOT,
                 name=str(card.get("name") or slug), verdict=verdict, approved=approved, mode="ceiling")
    allowed, passed, failing = pr.stage_allowed(rules, ctx, kind="ceiling", top="I3")
    if allowed != "I0" and (current is None or RANK[allowed] > RANK[current]):
        ids = ", ".join(rid for rid, _ok, _d in passed)
        return {"action": "raise", "reason": f"rules passed for {allowed}: {ids}", "target": allowed,
                "results": passed, "hard": False}
    failed = [(rid, detail) for rid, ok, detail in failing if not ok]
    if not failed:
        return {"action": "skip", "reason": f"ceiling {current} already meets the rules", "target": current or "",
                "results": [], "hard": False}
    hard = [item for item in failed if pr.is_hard_stop(rules, item[0])]
    excluded = [item for item in failed if item[0] == "R-not-excluded"]
    rid, detail = (hard or excluded or failed)[0]
    action = "refuse" if hard or any(rid == "R-not-excluded" for rid, _d in failed) else "skip"
    steps = rules["ceiling"][pr.track_of(card)]
    next_stage = next((st for st in sorted(steps, key=RANK.get) if RANK[st] > RANK[allowed]), "I3")
    return {"action": action, "reason": f"{rid}: {detail}", "target": next_stage, "results": failing, "hard": bool(hard)}


def plan_card(card: dict, verdict: dict | None, approved: frozenset[str] = frozenset(),
              root: Path | None = None, slug: str = "") -> tuple[str, str]:
    """Return (raise|refuse|skip, reason). raise is the only ceiling write."""
    result = plan(card, verdict, approved, root, slug)
    return result["action"], result["reason"]


def raise_target(card: dict, verdict: dict | None = None, approved: frozenset[str] = frozenset(),
                 root: Path | None = None, slug: str = "") -> str:
    """The ceiling the rules allow now."""
    return plan(card, verdict, approved, root, slug)["target"]


def _dumps(card: dict) -> str:
    return json.dumps(card, indent=2, ensure_ascii=False) + "\n"


def _only_missing_verdict(results: list) -> bool:
    failed = [(rid, detail) for rid, ok, detail in results if not ok]
    return bool(failed) and all(detail == "no verdict" for _rid, detail in failed)


def raise_card(path: Path, root: Path, today: str, dry_run: bool) -> tuple[str, str]:
    try:
        raw = path.read_text(encoding="utf-8")
        card = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RaiseError(f"malformed-card: {path.name}: {exc}") from exc
    if not isinstance(card, dict):
        raise RaiseError(f"malformed-card: {path.name}: top level is not an object")
    slug = path.stem
    pr = _rules()
    try:
        rules = pr.load_rules(root)
        verdict_path, verdict = latest_verdict(root, slug)
        result = plan(card, verdict, load_approvals(root).get(slug, frozenset()), root, slug)
    except pr.RuleError as exc:
        raise RaiseError(f"rules: {exc}") from exc
    action, reason = result["action"], result["reason"]
    verdict_rel = ""
    if verdict_path is not None:
        try:
            verdict_rel = verdict_path.relative_to(root).as_posix()
        except ValueError:
            verdict_rel = verdict_path.as_posix()
    updated = dict(card)
    current = card.get("tier_ceiling")
    current_text = current.strip() if isinstance(current, str) else ""
    if action == "raise":
        target = result["target"]
        entry = {
            "from": current_text,
            "to": target,
            "by": "catalog_loop",
            "date": today,
            "reason": reason,
            "evidence": [verdict_rel] if verdict_rel and target == "I3" else [],
            "rules": [rid for rid, _ok, _d in result["results"]],
        }
        updated["tier_ceiling"] = target
        history = updated.get("ceiling_history")
        history = list(history) if isinstance(history, list) else []
        if not history or history[-1] != entry:
            history.append(entry)
        updated["ceiling_history"] = history
        pr.append_ledger(updated, pr.ledger_entry(rules, "ceiling", current_text, target, "raise",
                                                  result["results"], today, verdict_rel))
    elif result["results"] and (result["hard"] or not _only_missing_verdict(result["results"])):
        pr.append_ledger(updated, pr.ledger_entry(rules, "ceiling", current_text, result["target"], "refuse",
                                                  result["results"], today, verdict_rel))
    text = _dumps(updated)
    if text != raw and not dry_run:
        _atomic(path, text)
    return action, reason


def _atomic(path: Path, text: str) -> None:
    import tempfile
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def iter_cards(stages: Path) -> list[Path]:
    if not stages.is_dir():
        raise RaiseError(f"missing-stages: {stages}")
    return sorted(path for path in stages.glob("*.json") if path.is_file() and not path.name.startswith("_"))


def lane_kind(card: dict, receipt_exists: bool) -> str:
    """I2 with an I3 or I4 ceiling and no receipt is an integrate lane."""
    stage = card.get("integration_stage")
    ceiling = card.get("tier_ceiling")
    evidence = card.get("evidence") or []
    if not isinstance(evidence, list):
        evidence = []
    has_receipt = receipt_exists or any(
        isinstance(item, str) and item.strip().lower().startswith("receipt:")
        for item in evidence
    )
    if stage == "I2" and ceiling in ("I3", "I4") and not has_receipt:
        return "integrate"
    return "eval"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Auto-raise tier_ceiling to I3 when the gates and risk class allow it.")
    parser.add_argument("--root", default=str(ROOT), help="Repo root. Verdicts are read under eval/.")
    parser.add_argument("--stages", default="", help="Stage card directory. Default: <root>/data/stages.")
    parser.add_argument("--date", default="", help="YYYY-MM-DD stored on ceiling_history. Default: PT today or DOLIOS_LOOP_TODAY.")
    parser.add_argument("--slug", default="", help="Only this card.")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan. Write nothing.")
    parser.add_argument("--launch-check", default="", help="Print launch or skip for this slug and do not write.")
    parser.add_argument("--kind", default="", help="Print integrate or eval for this slug and do not write.")
    parser.add_argument("--disk-need", default="", help="Print the disk GB a pull for this slug needs (structured size, else 40).")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    stages = Path(args.stages).expanduser() if args.stages else root / "data" / "stages"
    if not stages.is_absolute():
        stages = root / stages
    today = args.date.strip() or pt_today()
    try:
        if args.disk_need:
            print(disk_need_gb(root, args.disk_need))
            return 0
        if args.kind:
            path = stages / f"{args.kind}.json"
            if not path.is_file():
                print("eval")
                return 0
            card = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(card, dict):
                print("eval")
                return 0
            receipt = root / "eval" / "integrate" / args.kind / "receipt.json"
            print(lane_kind(card, receipt.is_file()))
            return 0
        if args.launch_check:
            path = stages / f"{args.launch_check}.json"
            if not path.is_file():
                print(f"skip\t{args.launch_check}\tmissing-card")
                return 0
            card = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(card, dict):
                print(f"skip\t{args.launch_check}\tmalformed-card")
                return 0
            slug = args.launch_check
            approved = load_approvals(root).get(slug, frozenset())
            pr = _rules()
            try:
                rules = pr.load_rules(root)
            except pr.RuleError as exc:
                raise RaiseError(f"rules: {exc}") from exc
            ctx = pr.Ctx(card=card, slug=slug, root=root, name=str(card.get("name") or slug), approved=approved)
            failed = [(rid, detail) for rid, ok, detail in pr.launch_results(rules, ctx) if not ok]
            unscored = pr.needs_scored_eval(latest_verdict(root, slug)[1])
            if failed:
                rid = failed[0][0]
                # An unscored verdict is not a scored fail. Say the card still
                # needs a scored eval, so the skip is not read as a verdict.
                tail = "; needs-scored-eval" if unscored else ""
                print(f"skip\t{slug}\t{'excluded' if rid == 'R-not-excluded' else rid}{tail}")
                return 0
            if needs_gpu_driver(card, approved):
                print(f"skip\t{slug}\tgpu-driver")
                return 0
            # A card already above its rule-allowed stage is re-checked by the
            # scan each tick; an eval lane would only re-propose that stage.
            stage = card.get("integration_stage")
            if isinstance(stage, str) and stage in RANK and RANK[stage] >= RANK["I2"]:
                ctx.mode = "scan"
                allowed, _passed, failing = pr.stage_allowed(rules, ctx)
                if RANK[stage] > RANK[allowed]:
                    first = next((rid for rid, ok, _d in failing if not ok), "rules")
                    print(f"skip\t{slug}\t{first}: {stage} above allowed {allowed}")
                    return 0
            if risk_track(card) == "security":
                ceiling = _ceiling(card)
                stage = card.get("integration_stage")
                if ceiling is not None and RANK[ceiling] >= RANK["I2"] and stage in ("I0", "I1"):
                    print(f"launch\t{slug}\tsecurity-sandbox")
                    return 0
                if ceiling in ("I3", "I4") and stage == "I2":
                    print(f"launch\t{slug}\tsecurity")
                    return 0
                print(f"skip\t{slug}\tsecurity: ceiling rules not met")
                return 0
            print(f"launch\t{slug}\t{'needs-scored-eval' if unscored else 'none'}")
            return 0
        paths = iter_cards(stages)
        if args.slug:
            paths = [path for path in paths if path.stem == args.slug]
        for path in paths:
            action, reason = raise_card(path, root, today, args.dry_run)
            print(f"{action}\t{path.stem}\t{reason}")
    except RaiseError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
