"""Plan `dolios launch [tool] --model ollama:<tag>|llamacpp:<alias>`.

With no tool name, a model-first screen lists the local models that are
present and the installed tools that can open one. Enter opens the selected
tool. Off a terminal, that screen and the command are printed and nothing
starts.

OpenCode receives the model through OPENCODE_CONFIG_CONTENT for that process
only. Hermes delegates to `ollama launch` when that subcommand exists, or
uses a local custom endpoint. Grok and Cursor are subscription execs with
no model rewiring (Cursor is `cursor-agent`; dolios never enables on-demand
or `--api-key`). Child-process env only: this never writes model or base-URL
into a tool config and never prompts for a paid vendor key. An explicit
claude-code launch still accepts only a local source. `--yes` execs an
explicit tool launch (exit-code passthrough, inherited stdio, no shell, no
auto-pull). `--dry-run --json` only plans.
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
from typing import Any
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


_PAID_PREFIXES = (
    "anthropic:",
    "openai:",
    "openrouter:",
    "grok:",
    "cloud:",
    "xai:",
    "gemini:",
    "cursor:",
    "pb:",
)


def _paid_model_error() -> LaunchError:
    return LaunchError(
        "paid source refused: Claude Code, Codex, Hermes, and Gemini only take a local ollama:<tag> or llamacpp:<alias> model",
        next_step="use --model ollama:<tag> or llamacpp:<alias>",
    )


def parse_model(spec: str) -> tuple[str, str]:
    """Return (ollama|llamacpp, tag). A bare tag such as qwen3.6:35b is Ollama."""
    text = (spec or "").strip()
    if not text:
        raise LaunchError("missing --model", next_step="pass --model ollama:<tag> or llamacpp:<alias>")
    low = text.lower()
    if low.startswith("llamacpp:"):
        alias = text.split(":", 1)[1].strip()
        if not alias:
            raise LaunchError("missing llamacpp alias", next_step="pass --model llamacpp:<alias>")
        if alias.lower().endswith(":cloud"):
            raise _paid_model_error()
        return "llamacpp", alias
    if low.startswith("ollama:"):
        tag = text.split(":", 1)[1].strip()
        if not tag:
            raise LaunchError("missing ollama tag", next_step="pass --model ollama:<tag>")
        if tag.lower().endswith(":cloud"):
            raise _paid_model_error()
        return "ollama", tag
    if ":" not in text or low.endswith(":cloud") or any(low.startswith(prefix) for prefix in _PAID_PREFIXES):
        raise _paid_model_error()
    return "ollama", text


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


def opencode_config_content(
    tag: str,
    base_url: str,
    *,
    provider_id: str = "ollama",
    provider_name: str = "Ollama",
) -> str:
    """Process-only OpenCode config. The caller does not write a config file."""
    payload = {
        "model": "%s/%s" % (provider_id, tag),
        "provider": {
            provider_id: {
                "npm": "@ai-sdk/openai-compatible",
                "name": provider_name,
                "options": {"baseURL": base_url},
                "models": {tag: {"name": tag}},
            }
        },
    }
    return json.dumps(payload, separators=(",", ":"))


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
            next_step="use opencode, hermes, gemini, grok, or cursor, or a reserved ./dolios launch wizard subcommand",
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
    if hid == "opencode":
        if kind == "ollama":
            if not ollama_is_up():
                raise LaunchError(
                    "Ollama is down; dolios launch needs a running local daemon",
                    next_step="ollama serve",
                )
            content = opencode_config_content(tag, _with_v1(ollama_host()))
        else:
            spine = llamacpp_spine()
            if spine.get("status") != "ready":
                raise LaunchError(
                    "llama-swap / llama-server is down; llamacpp sources need the local spine",
                    next_step=SPINE_NEXT,
                )
            content = opencode_config_content(
                tag,
                _with_v1(spine.get("base_url") or ""),
                provider_id="llama",
                provider_name="llama.cpp",
            )
        argv = ["opencode", *extra]
        binary = shutil.which("opencode")
        explicit_server = any(
            tok == "--standalone" or tok == "--server" or tok.startswith("--server=")
            for tok in extra
        )
        if binary and not explicit_server:
            try:
                probe = subprocess.run(
                    [binary, "--help"], capture_output=True, text=True,
                    timeout=5, stdin=subprocess.DEVNULL,
                )
                help_text = (probe.stdout or "") + (probe.stderr or "")
            except (OSError, subprocess.SubprocessError, UnicodeError):
                help_text = ""
            # OpenCode 2 otherwise connects to a background server, which
            # ignores this process's model setting.
            if "--standalone" in help_text:
                argv.insert(1, "--standalone")
        return LaunchPlan(
            harness=hid,
            model=model,
            argv=argv,
            env={"OPENCODE_CONFIG_CONTENT": content},
            dry_run=dry_run,
            delegate="",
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


def _normalize_model(spec: str) -> str:
    kind, rest = parse_model(spec)
    return "%s:%s" % (kind, rest)


def _automatic_model() -> str:
    """Best runnable local model, or the established default when none can run."""
    from .launch_screen import build_first_screen

    screen = build_first_screen()
    chosen = screen.model
    if chosen is not None and chosen.can_run and chosen.spec:
        return chosen.spec
    return LOCAL_DEFAULT


def _finish_plan(plan: LaunchPlan, *, as_json: bool, yes: bool) -> int:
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


def _first_screen(*, as_json: bool, dry_run: bool, extra: list[str], model: str = "") -> int:
    from .launch_screen import apply_choice, build_first_screen, render_screen

    screen = build_first_screen()
    if model:
        try:
            wanted = _normalize_model(model)
        except LaunchError as exc:
            return _fail(exc, as_json)
        choices = [
            row for row in screen.models
            if row.spec == wanted
            or (row.spec == wanted + ":latest")
            or (row.spec + ":latest" == wanted)
        ]
        if not choices:
            return _fail(LaunchError(
                "That model is not installed here.",
                next_step="run dolios launch to see the installed models",
                code=2,
            ), as_json)
        for row in screen.models:
            row.selected = row is choices[0]
    if not stdin_is_tty():
        if as_json:
            emit(screen.to_json(), True)
            return 0
        sys.stdout.write(render_screen(screen))
        command = screen.command()
        if command:
            sys.stdout.write(command + "\n")
        return 0
    out = sys.stderr if as_json else sys.stdout
    while True:
        out.write(render_screen(screen))
        out.flush()
        line = sys.stdin.readline()
        if line == "":
            return 0
        choice = apply_choice(screen, line)
        if choice.action == "quit":
            return 0
        if choice.action == "refuse":
            return _fail(LaunchError(choice.reason, next_step=choice.next_step), as_json)
        if choice.action == "invalid":
            out.write((choice.reason or "Nothing is ready to open.") + "\n")
            out.flush()
            continue
        if choice.action == "again":
            continue
        if choice.action != "launch":
            return 0
        break
    tool = screen.tool
    chosen = screen.model
    if tool is None:
        return _fail(
            LaunchError("no tool selected", next_step="install OpenCode, then run dolios launch again"),
            as_json,
        )
    if tool.subscription:
        hid, model = tool.id, "subscription"
    elif chosen is None or not chosen.can_run:
        return _fail(
            LaunchError("That model is downloaded, but its server is not running. Dolios will not start it."),
            as_json,
        )
    else:
        hid, model = tool.id, chosen.spec
    try:
        plan = plan_launch(hid, model, dry_run=dry_run, passthrough=extra)
    except LaunchError as exc:
        return _fail(exc, as_json)
    return _finish_plan(plan, as_json=as_json, yes=True)


def cmd_launch(args: Any) -> int:
    as_json = bool(getattr(args, "json", False))
    hid = (getattr(args, "harness", None) or "").strip()
    model = (getattr(args, "model", None) or "").strip()
    dry_run = bool(getattr(args, "dry_run", False))
    yes = bool(getattr(args, "yes", False))
    extra = list(getattr(args, "passthrough", None) or [])
    if extra and extra[0] == "--":
        extra = extra[1:]
    if not hid:
        return _first_screen(as_json=as_json, dry_run=dry_run, extra=extra, model=model)
    if hid not in SUBSCRIPTION_HARNESSES and not model:
        model = _automatic_model()
    if hid not in SUBSCRIPTION_HARNESSES:
        try:
            model = _normalize_model(model)
        except LaunchError as exc:
            return _fail(exc, as_json)
    try:
        plan = plan_launch(hid, model, dry_run=dry_run, passthrough=extra)
    except LaunchError as exc:
        return _fail(exc, as_json)
    return _finish_plan(plan, as_json=as_json, yes=yes)
