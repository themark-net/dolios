"""Difficulty-aware frontier/local coding split, and guards for single-turn local review calls.

Routing policy (config/model-choice.json "build_routing", themark-net/dolios#2):

  cloud enabled (the operator chose a cloud backend for build-lane):
    easy         -> local (arm C) first; frontier (arm A) once 2 local tries
                    failed, or a local review reject is still open after the
                    local fixup.
    medium, hard -> frontier (arm A) directly.
  cloud not enabled:
    every difficulty -> local. Committed defaults stay local.

  The hybrid arm B (frontier plan, local coder, frontier final review) is never
  selected as a default.

Local review guard: a single-turn local review through the grok CLI runs with a
throwaway GROK_HOME that carries only the operator's [model.*] tables (no MCP
servers), MCP compat scans and managed MCP configs switched off, and
max_completion_tokens capped on the local review model (the grok CLI's
per-response cap, the equivalent of Ollama num_predict). The operator's own
grok config is only read, never written.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from . import model_choice

DIFFICULTIES = ("easy", "medium", "hard")
DEFAULT_POLICY = {
    "easy": "local-first",
    "medium": "frontier",
    "hard": "frontier",
    "local_tries_before_escalate": 2,
    "local_plan_model": "qwen36",
    "local_code_model": "qwen3coder",
    "frontier_model": "grok-4.7",
}
DEFAULT_REVIEW_GUARD = {
    "max_output_tokens": 1500,
    "review_model": "qwen36",
}
MCP_OFF_ENV = {
    "GROK_CLAUDE_MCPS_ENABLED": "0",
    "GROK_CURSOR_MCPS_ENABLED": "0",
    "GROK_MANAGED_MCPS_ENABLED": "0",
}


class RoutingError(ValueError):
    pass


def _committed(root: Path | None = None) -> dict:
    path = model_choice.repo_root(root) / "config" / "model-choice.json"
    return model_choice._load_json(path)


def policy(root: Path | None = None) -> dict:
    raw = _committed(root).get("build_routing")
    out = dict(DEFAULT_POLICY)
    if isinstance(raw, dict):
        for key in DEFAULT_POLICY:
            if key in raw:
                out[key] = raw[key]
    try:
        tries = int(out["local_tries_before_escalate"])
    except (TypeError, ValueError):
        tries = 2
    out["local_tries_before_escalate"] = tries if tries >= 1 else 2
    for level in DIFFICULTIES:
        if out[level] not in ("local-first", "frontier"):
            # "hybrid" / arm B and unknown values fall back to the built-in default.
            out[level] = DEFAULT_POLICY[level]
    return out


def review_guard(root: Path | None = None) -> dict:
    raw = _committed(root).get("local_review_guard")
    out = dict(DEFAULT_REVIEW_GUARD)
    if isinstance(raw, dict):
        for key in DEFAULT_REVIEW_GUARD:
            if key in raw:
                out[key] = raw[key]
    try:
        cap = int(out["max_output_tokens"])
    except (TypeError, ValueError):
        cap = 1500
    out["max_output_tokens"] = cap if 1 <= cap <= 1500 else 1500
    if not str(out["review_model"] or "").strip():
        out["review_model"] = "qwen36"
    return out


def cloud_enabled(root: Path | None = None) -> tuple[bool, str, str]:
    """Cloud is enabled only when the operator chose it for build-lane."""
    backend, model, source = model_choice.resolve("build-lane", root=root)
    if backend == "cloud" and source != "default":
        if (os.environ.get("DEPLOY_PROFILE") or "").strip() == "local-only":
            return False, model, "deploy-profile-local-only"
        return True, model, source
    return False, model, source


def route(
    difficulty: str,
    *,
    local_failures: int = 0,
    review_uncleared: bool = False,
    cloud: bool | None = None,
    root: Path | None = None,
) -> dict:
    level = (difficulty or "").strip().lower()
    if level not in DIFFICULTIES:
        raise RoutingError("difficulty must be one of %s" % ", ".join(DIFFICULTIES))
    if local_failures < 0:
        raise RoutingError("local failures must be >= 0")
    pol = policy(root)
    if cloud is None:
        cloud, cloud_model, cloud_source = cloud_enabled(root)
    else:
        cloud_model, cloud_source = "", "caller"
    local_code = str(pol["local_code_model"])
    frontier_model = cloud_model or str(pol["frontier_model"])

    def decide(backend: str, model: str, reason: str) -> dict:
        return {
            "backend": backend,
            "arm": "A" if backend == "frontier" else "C",
            "difficulty": level,
            "model": model,
            "reason": reason,
            "cloud_enabled": bool(cloud),
            "cloud_source": cloud_source,
            "hybrid_b_default": False,
        }

    if not cloud:
        return decide("local", local_code, "cloud not enabled; committed defaults stay local")
    if pol[level] == "frontier":
        return decide("frontier", frontier_model, "%s goes straight to frontier" % level)
    limit = pol["local_tries_before_escalate"]
    if local_failures >= limit:
        return decide("frontier", frontier_model, "%s: %d local tries failed (limit %d)" % (level, local_failures, limit))
    if review_uncleared:
        return decide("frontier", frontier_model, "%s: local review reject not cleared by fixup" % level)
    return decide("local", local_code, "%s: local-first, try %d of %d" % (level, local_failures + 1, limit))


# --- local review guard -----------------------------------------------------

_TABLE = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$")


def model_tables_only(text: str) -> str:
    """Keep only [model.<id>] tables from a grok config. Drops MCP servers etc."""
    out: list[str] = []
    keep = False
    for line in text.splitlines():
        m = _TABLE.match(line)
        if m:
            name = m.group(1).replace('"', "").replace("'", "").strip()
            keep = name.startswith("model.") and not line.lstrip().startswith("[[")
        if keep and not line.lstrip().startswith("#"):
            out.append(line)
    return "\n".join(out).rstrip() + "\n" if out else ""


def _cap_model(text: str, model_id: str, cap: int) -> str:
    lines = text.splitlines()
    header = None
    for i, line in enumerate(lines):
        m = _TABLE.match(line)
        if m and m.group(1).replace('"', "").replace("'", "").strip() == "model.%s" % model_id:
            header = i
            break
    cap_line = "max_completion_tokens = %d" % cap
    if header is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines += ["[model.%s]" % model_id, cap_line]
        return "\n".join(lines) + "\n"
    end = len(lines)
    for j in range(header + 1, len(lines)):
        if _TABLE.match(lines[j]):
            end = j
            break
    for j in range(header + 1, end):
        if re.match(r"^\s*max_completion_tokens\s*=", lines[j]):
            lines[j] = cap_line
            break
    else:
        lines.insert(header + 1, cap_line)
    return "\n".join(lines) + "\n"


def source_grok_home() -> Path:
    raw = (os.environ.get("GROK_HOME") or "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".grok"


def prepare_review_home(dest: Path, *, source: Path | None = None, root: Path | None = None, review_model: str | None = None) -> Path:
    """Write a throwaway GROK_HOME for one local review call. Reads, never writes, the source."""
    guard = review_guard(root)
    src = Path(source) if source is not None else source_grok_home()
    try:
        text = (src / "config.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        text = ""
    body = model_tables_only(text)
    for mid in sorted({str(guard["review_model"]), str(review_model or guard["review_model"])}):
        body = _cap_model(body, mid, int(guard["max_output_tokens"]))
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)
    (dest / "config.toml").write_text(
        "# Throwaway GROK_HOME for one single-turn local review call.\n"
        "# Only [model.*] tables are copied; no MCP servers.\n"
        "[memory]\nenabled = false\n\n" + body,
        encoding="utf-8",
    )
    return dest


def review_argv(prompt_file: str, *, grok: str = "grok", model: str | None = None, root: Path | None = None) -> list[str]:
    guard = review_guard(root)
    return [
        grok,
        "--prompt-file", str(prompt_file),
        "--output-format", "json",
        "-m", model or str(guard["review_model"]),
        "--no-memory",
        "--no-subagents",
        "--no-plan",
        "--disable-web-search",
        "--disallowed-tools", "search_tool,use_tool",
        "--max-turns", "1",
    ]


def review_env(home: Path, base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    env["GROK_HOME"] = str(home)
    env.pop("GROK_CONFIG", None)
    env.pop("GROK_CONFIG_PATH", None)
    env.update(MCP_OFF_ENV)
    return env


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m dolioslib.split_route")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("route", help="pick local or frontier for one coding task")
    r.add_argument("--difficulty", required=True)
    r.add_argument("--local-failures", type=int, default=0)
    r.add_argument("--review-uncleared", action="store_true")
    r.add_argument("--json", action="store_true")
    c = sub.add_parser("review-cmd", help="print the guarded single-turn local review command")
    c.add_argument("--prompt-file", required=True)
    c.add_argument("--home", help="throwaway GROK_HOME to create (default: a new temp dir)")
    c.add_argument("--model")
    c.add_argument("--grok", default="grok")
    args = parser.parse_args(argv)
    if args.cmd == "route":
        try:
            d = route(args.difficulty, local_failures=args.local_failures, review_uncleared=args.review_uncleared)
        except RoutingError as exc:
            print("split-route: %s" % exc, file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(d, sort_keys=True))
        else:
            print("route %s arm=%s model=%s difficulty=%s cloud=%s: %s" % (
                d["backend"], d["arm"], d["model"], d["difficulty"],
                "on" if d["cloud_enabled"] else "off", d["reason"]))
        return 0
    home = Path(args.home) if args.home else Path(tempfile.mkdtemp(prefix="dolios-review-home-"))
    prepare_review_home(home, review_model=args.model)
    print(json.dumps({
        "argv": review_argv(args.prompt_file, grok=args.grok, model=args.model),
        "env": {"GROK_HOME": str(home), **MCP_OFF_ENV},
        "unset_env": ["GROK_CONFIG", "GROK_CONFIG_PATH"],
        "max_output_tokens": review_guard()["max_output_tokens"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
