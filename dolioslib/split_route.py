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
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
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
    "disable_mcp": True,
}
REVIEW_HOME_PREFIX = "dolios-review-home-"
REVIEW_HOME_MARKER = ".dolios-review-home"
# Default temp homes older than this are leftovers from a caller that never
# ran review-cleanup; review-cmd sweeps them on its next default run.
STALE_REVIEW_HOME_S = 6 * 3600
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
    flag = raw.get("disable_mcp", True) if isinstance(raw, dict) else True
    if isinstance(flag, str):
        flag = flag.strip().lower() not in ("false", "0", "no", "off")
    out["disable_mcp"] = True if flag is None else bool(flag)
    return out


class ReviewHomeError(ValueError):
    pass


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

def _toml_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError("unsupported TOML value %r" % type(value).__name__)


def _toml_value(value) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join("%s = %s" % (json.dumps(str(k)), _toml_value(v)) for k, v in value.items()) + " }"
    return _toml_scalar(value)


def _emit_table(lines: list[str], path: list[str], table: dict) -> None:
    scalars = {k: v for k, v in table.items() if not isinstance(v, dict)}
    subs = {k: v for k, v in table.items() if isinstance(v, dict)}
    if path and (scalars or not subs):
        lines.append("[" + ".".join(json.dumps(p) for p in path) + "]")
    for k, v in scalars.items():
        lines.append("%s = %s" % (json.dumps(str(k)), _toml_value(v)))
    if path and (scalars or not subs):
        lines.append("")
    for k, v in subs.items():
        _emit_table(lines, path + [str(k)], v)


def _load_source(text: str) -> dict | None:
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def model_tables_only(text: str, *, keep_mcp: bool = False) -> str:
    """Keep the model definitions from a grok config, parsed as TOML.

    Parsing (not line scanning) means a line like "[mcp_servers.x]" inside a
    multi-line string stays string content. Models defined inline under
    [model] are kept as well as [model.<id>] tables. With keep_mcp the whole
    source config is kept (local_review_guard.disable_mcp = false). A source
    that does not parse yields nothing (fail closed: no MCP copied).
    """
    data = _load_source(text)
    if data is None:
        return ""
    if keep_mcp:
        kept = data
    else:
        models = data.get("model")
        kept = {"model": models} if isinstance(models, dict) and models else {}
    lines: list[str] = []
    _emit_table(lines, [], kept)
    body = "\n".join(lines).strip()
    return body + "\n" if body else ""


def _cap_model(text: str, model_id: str, cap: int) -> str:
    data = _load_source(text) or {}
    models = data.get("model")
    if not isinstance(models, dict):
        models = {}
        data["model"] = models
    entry = models.get(model_id)
    if not isinstance(entry, dict):
        entry = {}
        models[model_id] = entry
    entry["max_completion_tokens"] = int(cap)
    lines: list[str] = []
    _emit_table(lines, [], data)
    return "\n".join(lines).strip() + "\n"


def _resolve(path: Path | str) -> Path:
    return Path(os.path.realpath(os.path.abspath(os.path.expanduser(str(path)))))


def refuse_source_home(dest: Path | str, source: Path | str | None = None) -> None:
    """Fail closed when dest is the source/operator grok home (symlinks resolved)."""
    target = _resolve(dest)
    protected = {_resolve(Path.home() / ".grok"), _resolve(source_grok_home())}
    if source is not None:
        protected.add(_resolve(source))
    if target in protected:
        raise ReviewHomeError("refusing --home %s: it resolves to the source grok home; nothing written" % dest)
    for home in protected:
        cfg = home / "config.toml"
        dest_cfg = target / "config.toml"
        if dest_cfg.exists() and cfg.exists():
            try:
                if os.path.samefile(dest_cfg, cfg):
                    raise ReviewHomeError("refusing --home %s: its config.toml is the source config; nothing written" % dest)
            except OSError:
                pass


def source_grok_home() -> Path:
    raw = (os.environ.get("GROK_HOME") or "").strip()
    return Path(raw).expanduser() if raw else Path.home() / ".grok"


def prepare_review_home(dest: Path, *, source: Path | None = None, root: Path | None = None, review_model: str | None = None) -> Path:
    """Write a throwaway GROK_HOME for one local review call. Reads, never writes, the source.

    Raises ReviewHomeError (before any write) when dest resolves to the source
    grok home or the operator home grok directory.
    """
    guard = review_guard(root)
    src = Path(source) if source is not None else source_grok_home()
    refuse_source_home(dest, src)
    try:
        text = (src / "config.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        text = ""
    disable_mcp = bool(guard["disable_mcp"])
    body = model_tables_only(text, keep_mcp=not disable_mcp)
    for mid in sorted({str(guard["review_model"]), str(review_model or guard["review_model"])}):
        body = _cap_model(body, mid, int(guard["max_output_tokens"]))
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)
    (dest / "config.toml").write_text(
        "# Throwaway GROK_HOME for one single-turn local review call.\n"
        + ("# Only model definitions are copied; no MCP servers.\n" if disable_mcp
           else "# local_review_guard.disable_mcp is false; source config copied.\n")
        + "[memory]\nenabled = false\n\n" + body,
        encoding="utf-8",
    )
    return dest


def review_argv(prompt_file: str, *, grok: str = "grok", model: str | None = None, root: Path | None = None) -> list[str]:
    guard = review_guard(root)
    argv = [
        grok,
        "--prompt-file", str(prompt_file),
        "--output-format", "json",
        "-m", model or str(guard["review_model"]),
        "--no-memory",
        "--no-subagents",
        "--no-plan",
        "--disable-web-search",
    ]
    if guard["disable_mcp"]:
        argv += ["--disallowed-tools", "search_tool,use_tool"]
    argv += ["--max-turns", "1"]
    return argv


def review_env(home: Path, base: dict | None = None, *, disable_mcp: bool | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    env["GROK_HOME"] = str(home)
    if disable_mcp is None:
        disable_mcp = bool(review_guard()["disable_mcp"])
    if disable_mcp:
        env.pop("GROK_CONFIG", None)
        env.pop("GROK_CONFIG_PATH", None)
        env.update(MCP_OFF_ENV)
    return env


# --- default temp review home lifecycle --------------------------------------

def new_review_home() -> Path:
    sweep_stale_review_homes()
    home = Path(tempfile.mkdtemp(prefix=REVIEW_HOME_PREFIX))
    (home / REVIEW_HOME_MARKER).write_text("dolios review-cmd default home\n", encoding="utf-8")
    return home


def _is_default_review_home(path: Path) -> bool:
    path = Path(path)
    tmp_root = _resolve(tempfile.gettempdir())
    return (
        path.name.startswith(REVIEW_HOME_PREFIX)
        and _resolve(path.parent) == tmp_root
        and not path.is_symlink()
        and (path / REVIEW_HOME_MARKER).is_file()
    )


def cleanup_review_home(path: Path | str) -> bool:
    """Remove a default temp home made by review-cmd. Never touches other dirs."""
    path = Path(path)
    if not _is_default_review_home(path):
        return False
    try:
        refuse_source_home(path)
    except ReviewHomeError:
        return False
    shutil.rmtree(path)
    return True


def sweep_stale_review_homes(max_age_s: float = STALE_REVIEW_HOME_S) -> list[str]:
    removed: list[str] = []
    root = Path(tempfile.gettempdir())
    now = time.time()
    try:
        candidates = list(root.glob(REVIEW_HOME_PREFIX + "*"))
    except OSError:
        return removed
    for cand in candidates:
        try:
            if _is_default_review_home(cand) and now - cand.stat().st_mtime > max_age_s:
                if cleanup_review_home(cand):
                    removed.append(str(cand))
        except OSError:
            continue
    return removed


def run_guarded_review(prompt_file: str, *, grok: str = "grok", model: str | None = None,
                       timeout: float | None = None, root: Path | None = None) -> subprocess.CompletedProcess:
    """Run one guarded single-turn local review; the temp home is removed on exit."""
    home = new_review_home()
    try:
        prepare_review_home(home, review_model=model, root=root)
        argv = review_argv(prompt_file, grok=grok, model=model, root=root)
        env = review_env(home, disable_mcp=bool(review_guard(root)["disable_mcp"]))
        return subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout)
    finally:
        cleanup_review_home(home)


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
    c.add_argument("--exec", dest="run", action="store_true",
                   help="run the guarded review and remove the default temp home afterwards")
    c.add_argument("--timeout", type=float, default=None)
    k = sub.add_parser("review-cleanup", help="remove a default temp home printed by review-cmd")
    k.add_argument("home")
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
    if args.cmd == "review-cleanup":
        if cleanup_review_home(args.home):
            print("removed %s" % args.home)
            return 0
        print("split-route: not a default review-cmd temp home: %s" % args.home, file=sys.stderr)
        return 2
    guard = review_guard()
    disable_mcp = bool(guard["disable_mcp"])
    if args.home:
        try:
            refuse_source_home(args.home)
        except ReviewHomeError as exc:
            print("split-route: %s" % exc, file=sys.stderr)
            return 2
    if args.run:
        if args.home:
            print("split-route: --exec manages its own temp home; drop --home", file=sys.stderr)
            return 2
        try:
            proc = run_guarded_review(args.prompt_file, grok=args.grok, model=args.model, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            print("split-route: review timed out", file=sys.stderr)
            return 3
        except OSError as exc:
            print("split-route: cannot run review: %s" % exc, file=sys.stderr)
            return 2
        sys.stdout.write(proc.stdout or "")
        sys.stderr.write(proc.stderr or "")
        return proc.returncode
    default_home = not args.home
    home = Path(args.home) if args.home else new_review_home()
    try:
        prepare_review_home(home, review_model=args.model)
    except ReviewHomeError as exc:
        print("split-route: %s" % exc, file=sys.stderr)
        return 2
    out = {
        "argv": review_argv(args.prompt_file, grok=args.grok, model=args.model),
        "env": {"GROK_HOME": str(home), **(MCP_OFF_ENV if disable_mcp else {})},
        "unset_env": ["GROK_CONFIG", "GROK_CONFIG_PATH"] if disable_mcp else [],
        "max_output_tokens": guard["max_output_tokens"],
        "disable_mcp": disable_mcp,
    }
    if default_home:
        out["cleanup"] = [sys.executable, "-m", "dolioslib.split_route", "review-cleanup", str(home)]
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
