"""Optional free-tier hosted providers for Dolios.

Local inference stays primary. Hosted calls are explicit or opt-in fallbacks.
Send only public catalog data: free providers may retain prompts.
"""
from __future__ import annotations

import fcntl
import http.client
import ipaddress
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from dolioslib import key_store
from dolioslib.untrusted_text import PREAMBLE, fence, neutralize

PROVIDERS = ("openrouter", "cohere", "tavily")
ENDPOINTS = {
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "cohere-chat": "https://api.cohere.com/v2/chat",
    "cohere-rerank": "https://api.cohere.com/v2/rerank",
    "tavily": "https://api.tavily.com/search",
}
OPENROUTER_MODEL = "openrouter/free"
COHERE_CHAT_MODEL = "command-a-03-2025"
COHERE_RERANK_MODEL = "rerank-v3.5"
TIMEOUT = 60.0
MAX_RESPONSE = 2 * 1024 * 1024
# provider -> (period, requests per period, requests per minute)
LIMITS = {
    "openrouter": ("day", 50, 20),
    "cohere": ("month", 1000, 10),
    "tavily": ("month", 1000, 100),
}


class ProviderError(Exception):
    """A sanitized provider or configuration failure."""


def _env_name(provider: str) -> str:
    if provider not in PROVIDERS:
        raise ProviderError("unknown free-tier provider")
    return provider.upper() + "_API_KEY"


def _validate_key(value: str, provider: str) -> str:
    try:
        return key_store.normalize_key(value, provider)
    except key_store.KeyStoreError as exc:
        raise ProviderError(str(exc)) from None


def _read_key_file(path: Path, provider: str) -> str:
    """Read an explicit key file through the secure key store checks."""
    _env_name(provider)
    try:
        return key_store.read_key_file(Path(path), provider, check_parent_dir=False)
    except key_store.KeyStoreError as exc:
        raise ProviderError(str(exc)) from None


def load_key(provider: str) -> str:
    """Load from env, explicit file, the key store, then legacy locations.

    An explicit but broken source fails closed instead of selecting another key.
    See dolioslib/key_store.py for precedence and security checks.
    """
    _env_name(provider)
    try:
        return key_store.load_key(provider)
    except key_store.KeyStoreError as exc:
        raise ProviderError(str(exc)) from None


def _known_keys(extra: tuple[str, ...] = ()) -> list[str]:
    keys = set(k for k in extra if k)
    for provider in PROVIDERS:
        try:
            keys.add(load_key(provider))
        except ProviderError:
            pass
    return sorted(keys, key=len, reverse=True)


def scrub(value, keys: list[str]):
    """Remove known credentials recursively, including from object keys."""
    if isinstance(value, str):
        for key in keys:
            value = value.replace(key, "[REDACTED]")
        return value
    if isinstance(value, list):
        return [scrub(v, keys) for v in value]
    if isinstance(value, dict):
        return {scrub(k, keys): scrub(v, keys) for k, v in value.items()}
    return value


def fallback_enabled() -> bool:
    return os.environ.get("DOLIOS_FREE_TIER_FALLBACK", "").strip() == "1"


def check_hosted_allowed() -> None:
    if os.environ.get("DEPLOY_PROFILE", "").strip().lower() == "local-only":
        raise ProviderError("hosted providers are disabled by DEPLOY_PROFILE=local-only")


def openrouter_model(model: str | None = None) -> str:
    chosen = model if model is not None else (os.environ.get("DOLIOS_OPENROUTER_MODEL", "").strip() or OPENROUTER_MODEL)
    if chosen == OPENROUTER_MODEL:
        return chosen
    if isinstance(chosen, str) and chosen.endswith(":free"):
        base = chosen[:-5]
        parts = base.split("/")
        allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
        if len(parts) == 2 and all(parts) and all(c in allowed for c in base.replace("/", "")):
            return chosen
    raise ProviderError("openrouter: only openrouter/free or a :free model is allowed")


def _period(provider: str, now: float) -> str:
    dt = datetime.fromtimestamp(now, timezone.utc)
    return dt.strftime("%Y-%m-%d" if LIMITS[provider][0] == "day" else "%Y-%m")


def usage_path() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".local" / "state"
    return base / "dolios" / "free-tier-usage.json"


def reserve_request(provider: str) -> None:
    """Reserve one request in a local, per-machine free-tier usage ledger."""
    _env_name(provider)
    path = usage_path()
    problem = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(lock_fd, "a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            now = time.time()
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if not isinstance(data, dict):
                raise ValueError("bad ledger")
            period = _period(provider, now)
            row = data.get(provider, {"period": period, "count": 0, "recent": []})
            if not isinstance(row, dict):
                raise ValueError("bad ledger")
            count = row["count"]
            recent = row["recent"]
            if type(count) is not int or count < 0 or not isinstance(recent, list):
                raise ValueError("bad ledger")
            if any(type(t) not in (int, float) or not math.isfinite(t) for t in recent):
                raise ValueError("bad ledger")
            if row["period"] != period:
                count = 0
            recent = [t for t in recent if now - t < 60]
            _, limit, per_minute = LIMITS[provider]
            if count >= limit:
                problem = f"{provider}: local free-tier {LIMITS[provider][0]} quota exhausted"
            elif len(recent) >= per_minute:
                problem = f"{provider}: local free-tier rate limit reached; retry later"
            else:
                data[provider] = {"period": period, "count": count + 1, "recent": recent + [now]}
                tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
                os.replace(tmp, path)
    except (OSError, ValueError, KeyError, TypeError):
        problem = f"{provider}: cannot read or update free-tier usage ledger"
    if problem:
        raise ProviderError(problem)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _transport(req: urllib.request.Request, timeout: float, label: str) -> tuple[int, dict]:
    problem = None
    result = None
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(req, timeout=timeout) as resp:
            status = resp.status
            raw = resp.read(MAX_RESPONSE + 1)
        if not 200 <= status < 300:
            problem = f"{label}: HTTP {status}"
        elif len(raw) > MAX_RESPONSE:
            problem = f"{label}: response too large"
        else:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                problem = f"{label}: response is not a JSON object"
            else:
                result = (status, data)
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception:
            pass
        suffix = " (rate limited)" if code == 429 else ""
        problem = f"{label}: HTTP {code}{suffix}"
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
        problem = f"{label}: network error or timeout"
    except (ValueError, UnicodeError):
        problem = f"{label}: invalid request or response"
    if problem:
        raise ProviderError(problem)
    if result is None:
        raise ProviderError(f"{label}: no response")
    return result


def _post(provider: str, endpoint: str, body: dict, timeout: float = TIMEOUT) -> dict:
    check_hosted_allowed()
    key = load_key(provider)
    keys = _known_keys((key,))
    clean = scrub(body, keys)
    encoded = None
    try:
        encoded = json.dumps(clean, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        pass
    if encoded is None:
        raise ProviderError(f"{provider}: invalid request")
    reserve_request(provider)
    req = urllib.request.Request(
        ENDPOINTS[endpoint],
        data=encoded,
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Dolios",
        },
        method="POST",
    )
    start = time.monotonic()
    status, data = _transport(req, timeout, provider)
    latency = round((time.monotonic() - start) * 1000)
    if data.get("error"):
        code = _embedded_error_code(data.get("error"))
        if code is not None:
            # Only the numeric code is kept; upstream error text is never echoed.
            raise ProviderError(f"{provider}: provider returned an error (code {code}, HTTP {status})")
        raise ProviderError(f"{provider}: provider returned an error (HTTP {status})")
    return {"http_status": status, "latency_ms": latency, "data": scrub(data, keys)}


def _text(value: str, label: str, limit: int = 60000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProviderError(f"{label} must be non-empty text")
    if len(value) > limit:
        raise ProviderError(f"{label} is too long")
    return value


def _tokens(max_tokens: int) -> int:
    if type(max_tokens) is not int or not 1 <= max_tokens <= 4096:
        raise ProviderError("max_tokens must be between 1 and 4096")
    return max_tokens


def _meta(provider: str, response: dict) -> dict:
    return {
        "provider": provider,
        "http_status": response["http_status"],
        "latency_ms": response["latency_ms"],
    }


OPENROUTER_ATTEMPTS = 2
OPENROUTER_MIN_TOKENS = 512
# Ask the free route not to spend the output budget on hidden reasoning.
# effort "none" turns reasoning off where the routed model allows it; exclude
# keeps reasoning text out of the response. Models that ignore both can still
# return empty content, which the bounded retry and Cohere fallback cover.
OPENROUTER_REASONING = {"effort": "none", "exclude": True}
_RETRYABLE_OPENROUTER = (
    "openrouter: response has no text",
    "openrouter: network error or timeout",
    "openrouter: response too large",
    "openrouter: response is not a JSON object",
    "openrouter: invalid request or response",
)


_NON_RETRYABLE_CODES = (400, 401, 402, 403, 404, 429)


def _embedded_error_code(error: object) -> int | None:
    """Numeric code from a top-level error object or string, else None."""
    code = error.get("code") if isinstance(error, dict) else error
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        return code if 100 <= code <= 599 else None
    if isinstance(code, str):
        raw = code.strip()
        # isdigit() is also true for Unicode digits such as "²" or "①",
        # which int() rejects, and int() refuses strings over 4300 digits.
        if 0 < len(raw) <= 6 and raw.isascii() and raw.isdigit():
            try:
                value = int(raw)
            except ValueError:
                return None
            return value if 100 <= value <= 599 else None
    return None


def _openrouter_retryable(problem: str) -> bool:
    """Retry only transient or empty free-route answers, never auth, quota, or policy errors."""
    if problem in _RETRYABLE_OPENROUTER:
        return True
    embedded = re.fullmatch(
        r"openrouter: provider returned an error \((?:code (\d+), )?HTTP \d{3}\)", problem)
    if embedded:
        return embedded.group(1) is None or int(embedded.group(1)) not in _NON_RETRYABLE_CODES
    match = re.fullmatch(r"openrouter: HTTP (\d{3})(?: \(rate limited\))?", problem)
    return bool(match) and 500 <= int(match.group(1)) <= 599


def _openrouter_once(prompt: str, chosen: str, max_tokens: int) -> dict:
    response = _post("openrouter", "openrouter", {
        "model": chosen,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": False,
        "reasoning": dict(OPENROUTER_REASONING),
    })
    data = response["data"]
    text = None
    choice_problem = ""
    try:
        choice = data["choices"][0]
        choice_error = choice.get("error")
        if choice_error:
            code = choice_error.get("code") if isinstance(choice_error, dict) else None
            try:
                code = int(code)
            except (TypeError, ValueError):
                code = None
            if code in (400, 401, 402, 403, 404, 429):
                # Auth, payment, policy, and rate-limit failures are not transient.
                choice_problem = f"openrouter: HTTP {code}"
            raise ValueError("choice error")
        text = choice["message"]["content"]
        if isinstance(text, list):
            # Some routes return content parts instead of one string.
            text = "".join(
                part["text"] for part in text
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        text = None
    if choice_problem:
        raise ProviderError(choice_problem)
    if not isinstance(text, str) or not text.strip():
        raise ProviderError("openrouter: response has no text")
    routed = data.get("model")
    return {
        **_meta("openrouter", response),
        "model": routed if isinstance(routed, str) and routed else chosen,
        "requested_model": chosen,
        "text": text,
    }


def openrouter_chat(prompt: str, *, model: str | None = None, max_tokens: int = 1500) -> dict:
    """Free OpenRouter chat with one bounded retry on an empty or transient answer.

    Every attempt reserves one request in the local daily ledger.
    """
    chosen = openrouter_model(model)
    prompt = _text(prompt, "prompt")
    tokens = max(_tokens(max_tokens), OPENROUTER_MIN_TOKENS)
    for attempt in range(OPENROUTER_ATTEMPTS):
        try:
            result = _openrouter_once(prompt, chosen, tokens)
        except ProviderError as exc:
            if attempt + 1 < OPENROUTER_ATTEMPTS and _openrouter_retryable(str(exc)):
                continue
            raise
        result["attempts"] = attempt + 1
        return result
    raise ProviderError("openrouter: response has no text")


def cohere_configured() -> bool:
    try:
        load_key("cohere")
        return True
    except ProviderError:
        return False


def free_chat_fallback(prompt: str) -> dict:
    """Opt-in hosted chat: free OpenRouter (with its bounded retry), then Cohere.

    Cohere is tried only when a Cohere key is configured. When every configured
    free-tier provider fails, the combined sanitized errors are raised.
    """
    try:
        return openrouter_chat(prompt)
    except ProviderError as exc:
        problem = str(exc)
    if problem.startswith("hosted providers are disabled") or not cohere_configured():
        raise ProviderError(problem)
    try:
        result = cohere_chat(prompt)
    except ProviderError as exc:
        raise ProviderError(f"{problem}; {exc}") from None
    result["fallback_from"] = [problem]
    return result


def cohere_chat(prompt: str, *, model: str = COHERE_CHAT_MODEL, max_tokens: int = 1000) -> dict:
    response = _post("cohere", "cohere-chat", {
        "model": _text(model, "model", 200),
        "messages": [{"role": "user", "content": _text(prompt, "prompt")}],
        "max_tokens": _tokens(max_tokens),
        "temperature": 0,
        "stream": False,
    })
    text = ""
    try:
        parts = response["data"]["message"]["content"]
        text = "".join(
            p["text"] for p in parts
            if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
        )
    except (KeyError, TypeError):
        pass
    if not text.strip():
        raise ProviderError("cohere: response has no text")
    return {**_meta("cohere", response), "model": model, "text": text}


def cohere_rerank(query: str, documents: list[str], *, top_n: int | None = None,
                  model: str = COHERE_RERANK_MODEL) -> dict:
    _text(query, "query", 2000)
    if not isinstance(documents, list) or not 1 <= len(documents) <= 100:
        raise ProviderError("cohere: rerank needs between 1 and 100 documents")
    docs = [_text(d, "document", 8000) for d in documents]
    count = len(docs) if top_n is None else top_n
    if type(count) is not int or not 1 <= count <= len(docs):
        raise ProviderError("cohere: top_n is out of range")
    keys = _known_keys()
    response = _post("cohere", "cohere-rerank", {
        "model": _text(model, "model", 200),
        "query": query,
        "documents": docs,
        "top_n": count,
    })
    rows = response["data"].get("results")
    if not isinstance(rows, list):
        raise ProviderError("cohere: rerank response has no results")
    results = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ProviderError("cohere: invalid rerank result")
        index, score = row.get("index"), row.get("relevance_score")
        if (type(index) is not int or not 0 <= index < len(docs) or index in seen
                or type(score) not in (int, float) or not math.isfinite(score)):
            raise ProviderError("cohere: invalid rerank result")
        seen.add(index)
        results.append({"index": index, "relevance_score": score,
                        "document": neutralize(scrub(docs[index], keys), max_len=2000)})
    results.sort(key=lambda r: -r["relevance_score"])
    return {**_meta("cohere", response), "model": model, "results": results}


def tavily_search(query: str, *, max_results: int = 5) -> dict:
    """One basic search (one credit). Results are untrusted discovery context."""
    _text(query, "query", 400)
    if type(max_results) is not int or not 1 <= max_results <= 10:
        raise ProviderError("tavily: max_results must be between 1 and 10")
    response = _post("tavily", "tavily", {
        "query": query,
        "search_depth": "basic",
        "max_results": max_results,
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
        "auto_parameters": False,
        "include_usage": True,
    }, timeout=30.0)
    rows = response["data"].get("results")
    if not isinstance(rows, list):
        raise ProviderError("tavily: search response has no results")
    results = []
    for row in rows[:max_results]:
        if not isinstance(row, dict):
            raise ProviderError("tavily: invalid search result")
        url = row.get("url")
        if not isinstance(url, str):
            continue
        parsed_ok = False
        try:
            parsed = urllib.parse.urlsplit(url)
            parsed_ok = parsed.scheme in ("http", "https") and bool(parsed.hostname)
        except ValueError:
            pass
        if not parsed_ok:
            continue
        results.append({
            "title": neutralize(row.get("title") or "", max_len=300),
            "url": neutralize(url, max_len=2000),
            "content": neutralize(row.get("content") or "", max_len=2000),
        })
    out = {**_meta("tavily", response), "untrusted": True, "results": results}
    usage = response["data"].get("usage")
    if isinstance(usage, dict) and type(usage.get("credits")) in (int, float):
        out["credits"] = usage["credits"]
    return out


def data_prompt(instruction: str, data: object, source: str) -> str:
    clean = scrub(data, _known_keys())
    text = clean if isinstance(clean, str) else json.dumps(clean, ensure_ascii=False, sort_keys=True)
    return PREAMBLE + "\n\n" + instruction + "\n\n" + fence(text, source, max_len=12000)


def _local_url(base: str) -> str:
    """Accept only loopback or private local inference endpoints."""
    try:
        parsed = urllib.parse.urlsplit(base)
        host = parsed.hostname or ""
        local = host == "localhost"
        if not local:
            try:
                ip = ipaddress.ip_address(host)
                local = ip.is_loopback or ip.is_private
            except ValueError:
                local = False
        if (parsed.scheme in ("http", "https") and local and not parsed.username
                and not parsed.password and not parsed.query and not parsed.fragment):
            return base.rstrip("/")
    except ValueError:
        pass
    raise ProviderError("local inference endpoint must be a loopback or private address")


def _local_request(url: str, body: dict, label: str, timeout: float) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    _, data = _transport(req, timeout, label)
    return data


def strata_chat(prompt: str, *, max_tokens: int = 1500) -> dict:
    base = os.environ.get("DOLIOS_STRATA_URL", "").strip()
    model = os.environ.get("DOLIOS_STRATA_MODEL", "").strip()
    if not base or not model:
        raise ProviderError("strata: DOLIOS_STRATA_URL and DOLIOS_STRATA_MODEL are required")
    url = _local_url(base)
    if not url.endswith("/v1"):
        url += "/v1"
    start = time.monotonic()
    data = _local_request(url + "/chat/completions", {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": _tokens(max_tokens),
        "temperature": 0,
        "stream": False,
    }, "strata", TIMEOUT)
    text = None
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        pass
    if not isinstance(text, str) or not text.strip():
        raise ProviderError("strata: response has no text")
    return {"provider": "strata", "model": model, "text": text,
            "latency_ms": round((time.monotonic() - start) * 1000)}


def strata_configured() -> bool:
    return bool(os.environ.get("DOLIOS_STRATA_URL", "").strip()
                and os.environ.get("DOLIOS_STRATA_MODEL", "").strip())


def local_first(prompt: str, *, allow_free_fallback: bool = False,
                model: str | None = None) -> dict:
    """Try Ollama, then configured Strata, then opt-in free OpenRouter."""
    _text(prompt, "prompt")
    host = (os.environ.get("DOLIOS_CATFIT_HOST") or os.environ.get("OLLAMA_HOST")
            or "http://127.0.0.1:11434").strip()
    if "://" not in host:
        host = "http://" + host
    local_model = model or os.environ.get("DOLIOS_FREE_TIER_LOCAL_MODEL", "").strip() or "qwen3.6:35b"
    failures = []
    start = time.monotonic()
    try:
        data = _local_request(_local_url(host) + "/api/generate", {
            "model": local_model, "prompt": prompt, "stream": False,
            "think": False, "options": {"temperature": 0},
        }, "ollama", TIMEOUT)
        text = data.get("response")
        if isinstance(text, str) and text.strip() and not data.get("error"):
            return {"provider": "ollama", "model": local_model, "text": text,
                    "latency_ms": round((time.monotonic() - start) * 1000)}
        failures.append("ollama: response has no text")
    except ProviderError as exc:
        failures.append(str(exc))
    if strata_configured():
        try:
            return strata_chat(prompt)
        except ProviderError as exc:
            failures.append(str(exc))
    if allow_free_fallback or fallback_enabled():
        try:
            result = free_chat_fallback(prompt)
        except ProviderError as exc:
            failures.extend(part for part in str(exc).split("; ") if part)
            raise ProviderError("; ".join(failures)) from None
        hosted = result.pop("fallback_from", [])
        result["fallback_from"] = failures + list(hosted)
        return result
    raise ProviderError("local inference unavailable; free-tier fallback is not enabled")


def status() -> dict:
    """Offline credential check. Never returns credentials or file paths."""
    out = {}
    for provider in PROVIDERS:
        try:
            load_key(provider)
            out[provider] = {"configured": True}
        except ProviderError as exc:
            out[provider] = {"configured": False, "error": str(exc)}
    return out


# No leading \b: a URL glued to a word ("Toolhttps://...") is still a URL.
_URL_IN_TEXT = re.compile(r"(?i)https?://[^\s<>\"'\x60]+")
# Scheme-relative "//user:pass@host". Not the "//" inside "scheme://", and not
# a "//" that follows a word character, ":", "/", "." or "-".
_SCHEME_RELATIVE_URL = re.compile(r"(?<![\w:/.-])//[^\s<>\"'\x60]+")


def _strip_authority_userinfo(rest: str) -> str:
    authority_end = len(rest)
    for sep in "/?#":
        index = rest.find(sep)
        if index != -1:
            authority_end = min(authority_end, index)
    authority, tail = rest[:authority_end], rest[authority_end:]
    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    return authority + tail


def strip_url_userinfo(text: object) -> str:
    """Remove username[:password]@ from every http(s) URL embedded in text.

    Hosted search queries and their echoed output must never carry URL
    credentials. Also handles URLs glued to a preceding word and
    scheme-relative "//user:pass@host" URLs. Plain emails and prose are
    left alone. Non-string input returns "".
    """
    if not isinstance(text, str):
        return ""
    if "@" not in text:
        return text

    def clean(match: re.Match) -> str:
        url = match.group(0)
        scheme, _, rest = url.partition("://")
        return scheme + "://" + _strip_authority_userinfo(rest)

    def clean_relative(match: re.Match) -> str:
        return "//" + _strip_authority_userinfo(match.group(0)[2:])

    text = _URL_IN_TEXT.sub(clean, text)
    return _SCHEME_RELATIVE_URL.sub(clean_relative, text)


def normalize_http_url(value: object) -> str:
    """Canonical key for an http(s) URL, or "" when the value is not one.

    Lowercases scheme and host, drops a leading "www.", default ports :80/:443,
    the fragment, and trailing slashes. http and https forms of the same
    address compare equal. Paths and queries are otherwise kept as-is.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not re.match(r"(?i)^https?://", text):
        return ""
    try:
        parts = urllib.parse.urlsplit(text)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return ""
    if not host or parts.username or parts.password:
        return ""
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    scheme = parts.scheme.lower()
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = parts.path or ""
    path = path.rstrip("/")
    key = host + path
    if parts.query:
        key += "?" + parts.query
    return key


def source_anchor(source: object) -> str:
    """Search anchor for a source URL: host, plus owner/repo for GitHub.

    URL credentials are stripped first, so a credentialed URL still anchors
    on its host without exposing the credentials.
    """
    if isinstance(source, str):
        source = strip_url_userinfo(source).strip()
    key = normalize_http_url(source)
    if not key:
        return ""
    host, _, rest = key.partition("/")
    rest = rest.split("?", 1)[0]
    if host == "github.com":
        bits = [b for b in rest.split("/") if b]
        if len(bits) >= 2:
            repo = bits[1][:-4] if bits[1].lower().endswith(".git") else bits[1]
            return f"github.com/{bits[0]}/{repo}"
    return host


def _redact_url_credentials(text: str) -> str:
    """Strip URL userinfo, and drop any leftover credential-like user@host token."""
    text = strip_url_userinfo(text)
    # A slug or bare token such as "user:pw@example.com" is not a URL but still
    # carries credentials; drop such tokens rather than send them.
    return " ".join(tok for tok in text.split() if not re.search(r"[^\s/@]+@[^\s/@]+", tok)
                    and not re.search(r"(?i)https?-[^\s]*-[^\s]*@", tok))


def anchored_search_query(name: object = "", source: object = None, *,
                          suffix: str = "documentation") -> str:
    """Build a web-search query anchored on the source host or GitHub repo.

    A bare name is used only when no usable source URL exists. When the name
    itself is a URL, its anchor is used instead of a mangled slug. URL
    credentials in name or source are removed before anything is built, and
    the anchor is kept even when the name is very long.
    """
    source = strip_url_userinfo(source) if isinstance(source, str) else source
    anchor = source_anchor(source)
    label = " ".join(strip_url_userinfo(name).split()) if isinstance(name, str) else ""
    if not anchor and label:
        anchor = source_anchor(label)
        if anchor:
            label = ""
    if anchor and label and (label.lower() == anchor.lower()
                             or normalize_http_url(label)):
        label = ""
    label = _redact_url_credentials(label)
    anchor = _redact_url_credentials(anchor)
    if not label and not anchor:
        return ""
    tail = " ".join(b for b in (anchor, suffix if (label or anchor) else "") if b)
    if not label:
        return tail[:400]
    if not tail:
        return label[:400]
    room = 400 - len(tail) - 1
    if room <= 0:
        return tail[:400]
    return (label[:room].rstrip() + " " + tail).strip()
