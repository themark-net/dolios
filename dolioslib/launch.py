"""Plan `dolios launch <harness> --model ollama:<tag>|llamacpp:<alias>`.

Delegates to `ollama launch` when that subcommand exists. llamacpp sources
use the ADR-0014 spine and, for Claude Code, the local LiteLLM gateway.
Grok and Cursor are subscription execs with no model rewiring (Cursor is
`cursor-agent`; dolios never enables on-demand or `--api-key`). A TTY picker
offers a local default of qwen3.6:35b and shows cloud estimates or a
subscription label before a choice is accepted. Child-process env only:
this never writes model or base-URL into harness config and never prompts
for a paid vendor key. Claude Code and Codex only accept a local source. `--yes` execs the planned argv locally (exit-code passthrough, inherited stdio, no shell, no auto-pull). `--dry-run --json` still only plans.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlparse

LOCAL_DEFAULT = "ollama:qwen3.6:35b"
HARNESS_BIN = {"claude-code": "claude", "codex": "codex", "opencode": "opencode", "grok": "grok", "cursor": "cursor-agent", "hermes": "hermes", "gemini": "gemini"}
SUBSCRIPTION_HARNESSES = frozenset({"grok", "cursor"})
# Official Cursor CLI billing / on-demand surfaces we never pass through.
# https://cursor.com/docs/cli/reference/parameters
CURSOR_BILLING_FLAGS = frozenset({
    "--api-key",
    "--auth-token",
    "--on-demand",
    "--ondemand",
    "--use-on-demand",
})
CURSOR_BILLING_COMMANDS = frozenset({"worker"})
# Official Hermes paid / cloud providers we never pass through.
# https://hermes-agent.nousresearch.com/docs/integrations/providers
HERMES_PAID_PROVIDERS = frozenset({
    "openrouter", "nous", "anthropic", "openai-codex", "chatgpt", "chatgpt-codex",
    "gemini", "ollama-cloud", "openai-api", "xai", "xai-oauth", "novita",
    "fireworks", "zai", "kimi-coding", "minimax", "alibaba", "kilocode",
    "bedrock", "huggingface", "openai",
})
HERMES_BILLING_FLAGS = frozenset({"--api-key"})
GEMINI_BILLING_FLAGS = frozenset({"--api-key"})
DEFAULT_LITELLM = "http://127.0.0.1:4000"
# Shown-before-choose estimate only; local price table, no live fetch.
ESTIMATE_PROMPT_TOKENS = 2000
ESTIMATE_COMPLETION_TOKENS = 500
SPINE_NEXT = "start llama-swap or llama-server"
LITELLM_NEXT = "start the local LiteLLM gateway (config/litellm/local-only.yaml)"


@dataclass
class LaunchPlan:
    harness: str
    model: str
    argv: list[str]
    env: dict[str, str]
    dry_run: bool
    delegate: str = ""
    next_step: str = ""
    reason: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "harness": self.harness,
            "model": self.model,
            "argv": list(self.argv),
            "env": dict(self.env),
            "dry_run": self.dry_run,
            "delegate": self.delegate,
            "next_step": self.next_step,
            "reason": self.reason,
        }


@dataclass
class MenuOption:
    key: str
    kind: str  # local | cloud | subscription
    harness: str = ""
    model: str = ""
    label: str = ""
    cost_label: str = ""
    selectable: bool = True
    reason: str = ""

    def line(self) -> str:
        mark = "" if self.selectable else "  [not selectable] "
        extra = self.cost_label or self.reason
        tail = ("  " + extra) if extra else ""
        return f"{mark}{self.key}) {self.label}{tail}"


class LaunchError(Exception):
    def __init__(self, reason: str, next_step: str = "", code: int = 1, extra: dict | None = None):
        super().__init__(reason)
        self.reason = reason
        self.next_step = next_step
        self.code = code
        self.extra = extra or {}

    def to_json(self) -> dict[str, Any]:
        rec = {"ok": False, "reason": self.reason, "next_step": self.next_step}
        rec.update(self.extra)
        return rec


def _http_ok(url: str, timeout: float = 0.4) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 300
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError):
        return False


def _normalize_host(raw: str, default: str) -> str:
    text = (raw or default).strip() or default
    if "://" not in text:
        text = "http://" + text
    return text.rstrip("/")


def ollama_host() -> str:
    return _normalize_host(os.environ.get("OLLAMA_HOST") or "", "127.0.0.1:11434")


def ollama_is_up(timeout: float = 0.4) -> bool:
    base = ollama_host()
    return _http_ok(base + "/api/tags", timeout=timeout) or _http_ok(base + "/v1/models", timeout=timeout)


def ollama_launch_available() -> bool:
    binary = shutil.which("ollama")
    if not binary:
        return False
    import subprocess

    try:
        proc = subprocess.run(
            [binary, "launch", "--help"],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


# Official `ollama launch` integration names (ollama 0.30.8: `ollama launch --help`).
# Gemini, grok, and cursor are not in that list, so they never take this path.
# Extra args must follow `--`, or ollama parses them as its own flags
# (the #53 live-smoke failure: `-p` was treated as an unknown shorthand flag).
OLLAMA_LAUNCH_INTEGRATION = {
    "claude-code": "claude",
    "hermes": "hermes",
}


def ollama_launch_argv(harness: str, tag: str, extra: list[str] | None = None) -> list[str]:
    name = OLLAMA_LAUNCH_INTEGRATION[harness]
    argv = ["ollama", "launch", name, "--model", tag]
    if extra:
        argv.append("--")
        argv.extend(extra)
    return argv


def litellm_host() -> str:
    for key in ("LITELLM_BASE_URL", "LITELLM_PROXY_API_BASE"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            return _normalize_host(raw, DEFAULT_LITELLM)
    return DEFAULT_LITELLM


def _strip_v1(url: str) -> str:
    text = url.rstrip("/")
    if text.endswith("/v1"):
        return text[: -len("/v1")]
    return text


def litellm_is_up(timeout: float = 0.4) -> bool:
    base = litellm_host()
    root = _strip_v1(base)
    return any(
        _http_ok(u, timeout=timeout)
        for u in (base + "/models", root + "/v1/models", root + "/models", root + "/health")
    )


def llamacpp_spine() -> dict[str, str]:
    """Ready llama-swap / llama-server (or a test pin). Does not probe a public host."""
    test = (os.environ.get("DOLIOS_TEST_OPENAI_BASE") or "").strip()
    if test:
        base = _normalize_host(test, test)
        engine = (os.environ.get("DOLIOS_LOCAL_RUNTIME") or "llama-server").strip() or "llama-server"
        if _http_ok(base + "/v1/models") or _http_ok(base + "/health") or _http_ok(base + "/api/tags"):
            return {"engine": engine, "base_url": base, "status": "ready"}
        return {"engine": engine, "base_url": base, "status": "partial"}
    from . import hedge

    data = hedge.detect_local()
    engine = str(data.get("engine") or "none")
    status = str(data.get("status") or "missing")
    base = str(data.get("base_url") or "")
    if status == "ready" and engine in ("llama-swap", "llama-server", "llama.cpp", "llamacpp", "openai-compat"):
        return {"engine": engine, "base_url": base, "status": "ready"}
    return {"engine": engine, "base_url": base, "status": status or "missing"}


def parse_model(spec: str) -> tuple[str, str]:
    text = (spec or "").strip()
    if not text:
        raise LaunchError("missing --model", next_step="pass --model ollama:<tag> or llamacpp:<alias>")
    if ":" not in text:
        raise LaunchError(
            "paid source refused: Claude Code, Codex, Hermes, and Gemini only take a local ollama:<tag> or llamacpp:<alias> model",
            next_step="use --model ollama:<tag> or llamacpp:<alias>",
        )
    kind, rest = text.split(":", 1)
    return kind, rest


def refuse_paid(harness: str, spec: str) -> None:
    if harness in SUBSCRIPTION_HARNESSES:
        return
    kind, rest = parse_model(spec)
    if kind == "ollama":
        if not rest.strip():
            raise LaunchError("missing ollama tag", next_step="pass --model ollama:<tag>")
        return
    if kind == "llamacpp":
        if not rest.strip():
            raise LaunchError("missing llamacpp alias", next_step="pass --model llamacpp:<alias>")
        return
    raise LaunchError(
        "paid source refused: Claude Code, Codex, Hermes, and Gemini only take a local ollama:<tag> or llamacpp:<alias> model",
        next_step="use --model ollama:<tag> or llamacpp:<alias>",
    )


def _anthropic_base_from_ollama() -> str:
    host = ollama_host()
    parsed = urlparse(host)
    if parsed.path in ("", "/"):
        return host
    return f"{parsed.scheme}://{parsed.netloc}"


def _flag_name(tok: str) -> str:
    text = (tok or "").strip()
    if text.startswith("--") and "=" in text:
        return text.split("=", 1)[0]
    return text


def refuse_cursor_billing(passthrough: list[str] | None) -> None:
    """Adopt Cursor's official flags; refuse the ones that enable billing."""
    extra = list(passthrough or [])
    for tok in extra:
        name = _flag_name(tok)
        if name in CURSOR_BILLING_FLAGS:
            raise LaunchError(
                "Cursor on-demand / API-key billing is refused; dolios launch cursor uses the subscription only",
                next_step="use cursor-agent login, then dolios launch cursor --yes --dry-run --json (no --api-key, no worker)",
                code=1,
            )
        if tok in CURSOR_BILLING_COMMANDS:
            raise LaunchError(
                "Cursor cloud worker is refused; dolios launch cursor uses the local subscription CLI only",
                next_step="use cursor-agent login, then dolios launch cursor --yes --dry-run --json (no worker)",
                code=1,
            )


def _with_v1(url: str) -> str:
    base = _normalize_host(url, url)
    if base.endswith("/v1"):
        return base
    return base + "/v1"


def _provider_value(args: list[str], index: int) -> str:
    tok = args[index]
    if "=" in tok:
        return tok.split("=", 1)[1].strip()
    if index + 1 < len(args):
        return (args[index + 1] or "").strip()
    return ""


def refuse_hermes_billing(passthrough: list[str] | None) -> None:
    extra = list(passthrough or [])
    i = 0
    while i < len(extra):
        name = _flag_name(extra[i])
        if name in HERMES_BILLING_FLAGS:
            raise LaunchError(
                "Hermes API-key billing is refused; dolios launch hermes uses a local custom endpoint only",
                next_step="use --model ollama:<tag> or llamacpp:<alias> (no --api-key, no cloud --provider)",
                code=1,
            )
        if name == "--provider":
            value = _provider_value(extra, i).lower()
            if value in HERMES_PAID_PROVIDERS:
                raise LaunchError(
                    "Hermes billed provider is refused; dolios launch hermes uses a local source only",
                    next_step="use --model ollama:<tag> or llamacpp:<alias> with the official --provider custom path",
                    code=1,
                )
        i += 1


def refuse_gemini_billing(passthrough: list[str] | None) -> None:
    extra = list(passthrough or [])
    for tok in extra:
        name = _flag_name(tok)
        if name in GEMINI_BILLING_FLAGS or name in ("--vertexai", "--vertex"):
            raise LaunchError(
                "Gemini API-key / Vertex billing is refused; dolios launch gemini uses a local source only",
                next_step="use --model ollama:<tag> or llamacpp:<alias> (no GEMINI_API_KEY, no --api-key)",
                code=1,
            )


def plan_launch(harness: str, model: str, *, dry_run: bool, passthrough: list[str] | None = None) -> LaunchPlan:
    hid = (harness or "").strip()
    extra = list(passthrough or [])
    if hid in SUBSCRIPTION_HARNESSES:
        if hid == "cursor":
            refuse_cursor_billing(extra)
        return LaunchPlan(
            harness=hid,
            model="subscription",
            argv=[HARNESS_BIN[hid], *extra],
            env={},
            dry_run=dry_run,
            delegate="",
        )
    if hid not in HARNESS_BIN:
        raise LaunchError(
            f"unknown harness {hid!r}",
            next_step="use claude-code, hermes, gemini, grok, or cursor, or a reserved ./dolios launch wizard subcommand",
            code=2,
        )
    refuse_paid(hid, model)
    kind, tag = parse_model(model)
    if hid == "hermes":
        refuse_hermes_billing(extra)
        if kind == "ollama":
            if not ollama_is_up():
                raise LaunchError(
                    "Ollama is down; dolios launch needs a running local daemon",
                    next_step="ollama serve",
                )
            if ollama_launch_available() and hid in OLLAMA_LAUNCH_INTEGRATION:
                return LaunchPlan(
                    harness=hid,
                    model=model,
                    argv=ollama_launch_argv(hid, tag, extra),
                    env={},
                    dry_run=dry_run,
                    delegate="ollama launch",
                )
            return LaunchPlan(
                harness=hid,
                model=model,
                argv=["hermes", "--provider", "custom", "--base-url", _with_v1(ollama_host()), "--model", tag, *extra],
                env={},
                dry_run=dry_run,
                delegate="",
            )
        spine = llamacpp_spine()
        if spine.get("status") != "ready":
            raise LaunchError(
                "llama-swap / llama-server is down; llamacpp sources need the local spine",
                next_step=SPINE_NEXT,
            )
        return LaunchPlan(
            harness=hid,
            model=model,
            argv=["hermes", "--provider", "custom", "--base-url", _with_v1(spine.get("base_url") or ""), "--model", tag, *extra],
            env={},
            dry_run=dry_run,
            delegate="",
        )
    if hid == "gemini":
        refuse_gemini_billing(extra)
        if kind == "ollama":
            if not ollama_is_up():
                raise LaunchError(
                    "Ollama is down; dolios launch needs a running local daemon",
                    next_step="ollama serve",
                )
            # Gemini is not an official `ollama launch` integration, so
            # always go through the local LiteLLM gateway below.
        else:
            spine = llamacpp_spine()
            if spine.get("status") != "ready":
                raise LaunchError(
                    "llama-swap / llama-server is down; llamacpp sources need the local spine",
                    next_step=SPINE_NEXT,
                )
        if not litellm_is_up():
            raise LaunchError(
                "LiteLLM is down; Gemini CLI has no official OpenAI-compatible flag and needs the local gateway",
                next_step=LITELLM_NEXT,
            )
        return LaunchPlan(
            harness=hid,
            model=model,
            argv=["gemini", "--model", tag, *extra],
            env={
                "GOOGLE_GEMINI_BASE_URL": _strip_v1(litellm_host()),
                "GEMINI_MODEL": tag,
            },
            dry_run=dry_run,
            delegate="litellm",
        )
    if hid != "claude-code":
        raise LaunchError(
            f"{hid} launch beyond paid-source refusal is not in this Phase 3 slice",
            next_step="use: dolios launch claude-code|hermes|gemini --model ollama:<tag>|llamacpp:<alias> --yes --dry-run --json, or dolios launch grok|cursor --yes --dry-run --json",
            code=3,
        )
    if kind == "ollama":
        if not ollama_is_up():
            raise LaunchError(
                "Ollama is down; dolios launch needs a running local daemon",
                next_step="ollama serve",
            )
        if ollama_launch_available() and hid in OLLAMA_LAUNCH_INTEGRATION:
            return LaunchPlan(
                harness=hid,
                model=model,
                argv=ollama_launch_argv(hid, tag, extra),
                env={},
                dry_run=dry_run,
                delegate="ollama launch",
            )
        return LaunchPlan(
            harness=hid,
            model=model,
            argv=[HARNESS_BIN[hid], *extra],
            env={
                "ANTHROPIC_BASE_URL": _anthropic_base_from_ollama(),
                "ANTHROPIC_AUTH_TOKEN": "ollama",
            },
            dry_run=dry_run,
            delegate="",
        )
    # llamacpp:<alias>
    spine = llamacpp_spine()
    if spine.get("status") != "ready":
        raise LaunchError(
            "llama-swap / llama-server is down; llamacpp sources need the local spine",
            next_step=SPINE_NEXT,
        )
    if not litellm_is_up():
        raise LaunchError(
            "LiteLLM is down; Claude Code needs the local Anthropic gateway",
            next_step=LITELLM_NEXT,
        )
    return LaunchPlan(
        harness=hid,
        model=model,
        argv=[HARNESS_BIN[hid], *extra],
        env={
            "ANTHROPIC_BASE_URL": _strip_v1(litellm_host()),
            "ANTHROPIC_AUTH_TOKEN": "litellm",
        },
        dry_run=dry_run,
        delegate="litellm",
    )


def estimate_label(model: str, root: Path | None = None) -> str:
    """Local price table only. Never opens a network socket."""
    from . import model_choice

    try:
        priced = model_choice.quote(
            model,
            ESTIMATE_PROMPT_TOKENS,
            ESTIMATE_COMPLETION_TOKENS,
            root=root,
        )
    except (model_choice.UnknownModelPrice, model_choice.PriceCoverageError, ValueError, KeyError, TypeError):
        return "estimate unavailable"
    return "estimate $%s" % priced["cost_text"]


def harness_options() -> list[MenuOption]:
    return [
        MenuOption(key="1", kind="local", harness="claude-code", label="claude-code  (local models only)"),
        MenuOption(key="2", kind="subscription", harness="grok", model="subscription", label="grok  (subscription)", cost_label="subscription"),
        MenuOption(key="3", kind="subscription", harness="cursor", model="subscription", label="cursor  (subscription)", cost_label="subscription"),
        MenuOption(key="4", kind="local", harness="hermes", label="hermes  (local models only)"),
        MenuOption(key="5", kind="local", harness="gemini", label="gemini  (local models only)"),
    ]


def model_options(harness: str, *, root: Path | None = None, aliases: list[str] | None = None) -> list[MenuOption]:
    hid = (harness or "").strip()
    rows: list[MenuOption] = []
    n = 1
    ollama_up = ollama_is_up()
    local_reason = "" if ollama_up else "Ollama is down; next: ollama serve"
    rows.append(MenuOption(
        key=str(n),
        kind="local",
        harness=hid,
        model=LOCAL_DEFAULT,
        label=LOCAL_DEFAULT + "  [local default]",
        cost_label=estimate_label(LOCAL_DEFAULT, root=root),
        selectable=bool(ollama_up) and hid not in SUBSCRIPTION_HARNESSES,
        reason=local_reason if hid not in SUBSCRIPTION_HARNESSES else "grok uses a subscription, not a local model",
    ))
    n += 1
    spine = llamacpp_spine()
    names = list(aliases or [])
    if not names:
        names = ["default"]
    for alias in names:
        spec = "llamacpp:" + alias
        ok = spine.get("status") == "ready" and hid not in SUBSCRIPTION_HARNESSES
        reason = ""
        if hid in SUBSCRIPTION_HARNESSES:
            reason = "%s uses a subscription, not a local model" % hid
        elif not ok:
            reason = SPINE_NEXT
        rows.append(MenuOption(
            key=str(n),
            kind="local",
            harness=hid,
            model=spec,
            label=spec + "  [local]",
            cost_label=estimate_label(spec, root=root),
            selectable=ok,
            reason=reason,
        ))
        n += 1
    for sub in ("grok", "cursor"):
        rows.append(MenuOption(
            key=str(n),
            kind="subscription",
            harness=sub if hid == sub else hid,
            model="subscription",
            label="%s  [subscription]" % sub,
            cost_label="subscription",
            selectable=hid == sub,
            reason="" if hid == sub else "subscription is the %s harness; Claude Code and Codex stay local-only" % sub,
        ))
        n += 1
    from . import model_choice

    for name in model_choice.priced_cloud_models(root):
        rows.append(MenuOption(
            key=str(n),
            kind="cloud",
            harness=hid,
            model=name if ":" in name else "cloud:" + name,
            label=name + "  [cloud]",
            cost_label=estimate_label(name, root=root),
            selectable=False,
            reason="paid source refused: Claude Code, Codex, Hermes, and Gemini only take a local model",
        ))
        n += 1
    return rows


def _pick(
    options: list[MenuOption],
    raw: str,
    default: MenuOption | None = None,
) -> MenuOption:
    text = (raw or "").strip()
    if not text:
        if default is not None and default.selectable:
            return default
        raise LaunchError("no selection", next_step="pick a listed number or name", code=2)
    for opt in options:
        if text == opt.key or text == opt.harness or text == opt.model or text == opt.label.split()[0]:
            return opt
    raise LaunchError("unknown selection %r" % text, next_step="pick a listed number or name", code=2)


def _print_menu(title: str, options: list[MenuOption], out: TextIO) -> None:
    out.write(title + "\n")
    for opt in options:
        out.write(opt.line() + "\n")
    out.flush()



def require_cloud_cap(*, yes: bool, max_usd: float | None, estimate: str = "") -> None:
    """11/11: --yes without a covering --max-usd does not run a cloud source."""
    if max_usd is None:
        raise LaunchError(
            "cloud source needs --max-usd; estimate was shown before the choice"
            + ((" (" + estimate + ")") if estimate else ""),
            next_step="re-run with --max-usd covering the printed estimate (a bare --yes does not run)",
            code=1,
        )
    if yes and max_usd is None:  # pragma: no cover — guarded above
        raise LaunchError("--yes requires --max-usd", code=1)


def run_selector(
    *,
    stdin: TextIO,
    stdout: TextIO,
    isatty: bool,
    harness: str = "",
    max_usd: float | None = None,
    yes: bool = False,
    root: Path | None = None,
    aliases: list[str] | None = None,
) -> tuple[str, str]:
    """Interactive harness x model picker. Non-TTY must use flags instead."""
    if not isatty:
        raise LaunchError(
            "non-TTY falls back to flags",
            next_step="pass --harness and --model (dolios launch grok|cursor needs no --model)",
            code=2,
        )
    hid = (harness or "").strip()
    if not hid:
        hopts = harness_options()
        _print_menu("Harness:", hopts, stdout)
        stdout.write("choose harness: ")
        stdout.flush()
        chosen_h = _pick(hopts, stdin.readline())
        if not chosen_h.selectable:
            raise LaunchError(chosen_h.reason or "harness is not selectable", code=1)
        hid = chosen_h.harness
        if hid in SUBSCRIPTION_HARNESSES:
            return hid, "subscription"
    if hid in SUBSCRIPTION_HARNESSES:
        return hid, "subscription"
    mopts = model_options(hid, root=root, aliases=aliases)
    _print_menu("Model / source:", mopts, stdout)
    stdout.write(
        "choose model (Enter keeps the local default; estimates and subscription labels are shown above): "
    )
    stdout.flush()
    local_default = next(
        (opt for opt in mopts if opt.model == LOCAL_DEFAULT and opt.selectable),
        None,
    )
    chosen = _pick(mopts, stdin.readline(), default=local_default)
    if chosen.kind == "cloud":
        require_cloud_cap(yes=yes, max_usd=max_usd, estimate=chosen.cost_label)
        if not chosen.selectable:
            raise LaunchError(
                chosen.reason or "paid source refused",
                next_step="pick a local ollama:<tag> or llamacpp:<alias> source",
                code=1,
            )
    if not chosen.selectable:
        raise LaunchError(
            chosen.reason or "option is not selectable",
            next_step="pick a selectable local source, or grok or cursor for a subscription",
            code=1,
        )
    return hid, chosen.model


def stdin_is_tty() -> bool:
    hook = (os.environ.get("DOLIOS_LAUNCH_ISTTY") or "").strip()
    if hook == "1":
        return True
    if hook == "0":
        return False
    try:
        return bool(sys.stdin.isatty())
    except Exception:
        return False


def emit(obj: dict, as_json: bool, stream=None) -> None:
    out = stream or sys.stdout
    if as_json:
        print(json.dumps(obj, sort_keys=False), file=out)
        return
    if obj.get("reason"):
        print(obj["reason"], file=out)
    if obj.get("next_step"):
        print("next: " + str(obj["next_step"]), file=out)
    if obj.get("argv"):
        print("argv: " + " ".join(str(a) for a in obj["argv"]), file=out)


def _fail(exc: LaunchError, as_json: bool) -> int:
    emit(exc.to_json(), as_json)
    if not as_json:
        print(exc.reason, file=sys.stderr)
        if exc.next_step:
            print("next: " + exc.next_step, file=sys.stderr)
    return int(exc.code)



def _ollama_name_matches(pulled: str, want: str) -> bool:
    have = (pulled or "").strip()
    tag = (want or "").strip()
    if not tag or not have:
        return False
    if have == tag or have == tag + ":latest":
        return True
    if tag.endswith(":latest") and have == tag[: -len(":latest")]:
        return True
    return False


def ollama_pulled_names(timeout: float = 0.4) -> list[str] | None:
    """List local tags via GET /api/tags or /v1/models. None if unread. Never pulls."""
    base = ollama_host()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(base + "/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        names = []
        for row in data.get("models") or []:
            if isinstance(row, dict) and row.get("name"):
                names.append(str(row["name"]))
        return names
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        pass
    try:
        with opener.open(base + "/v1/models", timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        names = []
        for row in data.get("data") or []:
            if isinstance(row, dict):
                ident = row.get("id") or row.get("name")
                if ident:
                    names.append(str(ident))
        return names
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return None


def ollama_model_is_pulled(tag: str) -> bool | None:
    """True/False when the list is readable; None when it is not. Never pulls."""
    names = ollama_pulled_names()
    if names is None:
        return None
    return any(_ollama_name_matches(name, tag) for name in names)


def preflight_live(plan: LaunchPlan) -> None:
    """Live-path only checks. Dry-run planning is unchanged."""
    model = plan.model or ""
    if model.startswith("ollama:"):
        tag = model.split(":", 1)[1].strip()
        pulled = ollama_model_is_pulled(tag)
        if pulled is None:
            raise LaunchError(
                f"could not list pulled Ollama models; dolios launch will not pull {tag!r}",
                next_step="confirm Ollama is up (ollama serve) and the model is already pulled",
                code=1,
            )
        if not pulled:
            raise LaunchError(
                f"local model {tag!r} is not pulled; dolios launch will not pull it",
                next_step="ollama pull %s  (operator-run; this command does not pull)" % tag,
                code=1,
            )


def resolve_argv(plan: LaunchPlan) -> list[str]:
    argv = list(plan.argv)
    if not argv:
        raise LaunchError(
            "launch plan has no argv",
            next_step="re-run with --dry-run --json to inspect the plan",
            code=1,
        )
    bin_name = argv[0]
    if os.path.sep in bin_name or (os.path.altsep and os.path.altsep in bin_name):
        if not (os.path.isfile(bin_name) and os.access(bin_name, os.X_OK)):
            raise LaunchError(
                f"launch binary not found: {bin_name}",
                next_step="install the harness binary or fix the path",
                code=1,
            )
        return argv
    found = shutil.which(bin_name)
    if not found:
        raise LaunchError(
            f"launch binary {bin_name!r} is not on PATH",
            next_step=f"install {bin_name} and add it to PATH",
            code=1,
        )
    return [found, *argv[1:]]


def exec_launch(plan: LaunchPlan) -> int:
    """Run the planned argv. stdin/stdout/stderr are inherited. No shell."""
    argv = resolve_argv(plan)
    env = os.environ.copy()
    env.update({str(k): str(v) for k, v in (plan.env or {}).items()})
    try:
        proc = subprocess.run(argv, env=env, shell=False)
    except OSError as exc:
        raise LaunchError(
            f"failed to exec {argv[0]}: {exc}",
            next_step="install the harness binary or fix the path",
            code=1,
        ) from exc
    rc = proc.returncode
    if rc is None:
        return 1
    if rc < 0:
        return 128 + (-rc)
    return int(rc)


def cmd_launch(args: Any) -> int:
    as_json = bool(getattr(args, "json", False))
    hid = (getattr(args, "harness", None) or "").strip()
    model = (getattr(args, "model", None) or "").strip()
    dry_run = bool(getattr(args, "dry_run", False))
    yes = bool(getattr(args, "yes", False))
    max_usd = getattr(args, "max_usd", None)
    extra = list(getattr(args, "passthrough", None) or [])
    if extra and extra[0] == "--":
        extra = extra[1:]
    needs_pick = (not hid) or (hid not in SUBSCRIPTION_HARNESSES and not model)
    if needs_pick and hid and hid not in SUBSCRIPTION_HARNESSES and not model and not stdin_is_tty():
        # 11/11: non-interactive with a harness and no --model stays local.
        model = LOCAL_DEFAULT
        needs_pick = False
    if needs_pick:
        try:
            hid, model = run_selector(
                stdin=sys.stdin,
                stdout=sys.stderr if as_json else sys.stdout,
                isatty=stdin_is_tty(),
                harness=hid,
                max_usd=max_usd,
                yes=yes,
            )
        except LaunchError as exc:
            return _fail(exc, as_json)
    try:
        plan = plan_launch(hid, model, dry_run=dry_run, passthrough=extra)
    except LaunchError as exc:
        return _fail(exc, as_json)
    if plan.dry_run:
        emit(plan.to_json(), as_json)
        return 0
    if not yes:
        emit(plan.to_json(), as_json)
        emit(
            {"ok": False, "reason": "refusing to exec without --yes", "next_step": "re-run with --yes or --dry-run"},
            as_json,
        )
        return 1
    try:
        preflight_live(plan)
        return exec_launch(plan)
    except LaunchError as exc:
        return _fail(exc, as_json)
