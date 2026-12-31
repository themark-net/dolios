"""Model-first screen for `dolios launch` with no tool name.

Lists local models that are actually present, with scores from Dolios
records, then the installed tools that can open one. The automatic
default is the best score among models that are fast and reliable on
this machine. Does not pull weights and does not start a server.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ESTABLISHED = "qwen3.6:35b"
_CONTEXT_SUFFIX = re.compile(r"[-:]\d+[km]$", re.I)
_HARDER_WORD = "harder"
_FRACTION = re.compile(r"(\d+)\s*/\s*(\d+)")
_VS_MODEL = re.compile(r"\bvs\s+([A-Za-z][A-Za-z0-9_.:/+-]*)\s+(\d+)\s*/\s*(\d+)", re.I)
_SKIP_PARTS = frozenset({"draft", "lora", "mmproj", "dflash", "projector"})
_STAGE_OK = frozenset({"I3", "I4"})

# About 40 GB, in the decimal bytes the size line already prints.
_MAX_PRACTICAL_BYTES = 40 * 1_000_000_000
# About 40 tok/s. A model with no decode figure is not excluded for speed.
_MIN_DECODE_TPS = 40.0
_COMPACT_LIMIT = 5
# Reserved so "a = show all" never collides with a tool letter.
_SHOW_LETTER = "a"
_FAIL_VERDICTS = frozenset({"DROP", "FAIL", "FAILED", "TIMEOUT"})
_SKIP_VERDICTS = frozenset({"SKIP", "SKIPPED"})
_FAIL_PHRASES = ("timed out", "cold load hung", "cold-load", "cold load failed")
# "timeout" as its own word. Ignores OLLAMA_LOAD_TIMEOUT and similar setting names.
_TIMEOUT_WORD = re.compile(r"(?<![a-z_])timeout")
_SKIP_DESCENT = frozenset({
    "cases",
    "samples",
    "trace",
    "timings",
    "peak",
    "inventory",
    "inventory_loaded",
    "inventory_after",
    "ollama_ps_loaded",
    "ollama_ps_rows",
    "api_ps",
    "recommendation",
    "meminfo",
    "drm",
    "wrong_but_confident_ids",
})

# Fixed rows, in screen order. A missing binary is left off the screen.
# "a" is reserved for the compact list. Cursor uses its own subscription model.
_FIXED_TOOLS = (
    ("opencode", "o", "OpenCode", "opencode", True, False),
    ("hermes", "h", "Hermes Agent", "hermes", False, False),
    ("grok", "g", "Grok Build", "grok", False, True),
    ("cursor", "c", "Cursor", "cursor-agent", False, True),
)
# Catalog tools we can launch with a local model, and only at I3 or I4.
# Claude Code is not in this table.
_CATALOG_LOCAL = {
    "gemini": ("m", "Gemini", "gemini"),
}


@dataclass
class LocalModel:
    name: str
    spec: str
    kind: str
    percent: float | None
    score_label: str
    can_run: bool
    note: str = ""
    selected: bool = False
    size_bytes: int | None = None
    practical: bool = False

    def to_json(self) -> dict:
        score = None if self.percent is None else int(round(self.percent))
        return {
            "name": self.name,
            "score": score,
            "score_label": self.score_label,
            "can_run": self.can_run,
            "note": self.note,
            "kind": self.kind,
            "spec": self.spec,
            "selected": self.selected,
        }


@dataclass
class ToolRow:
    id: str
    letter: str
    label: str
    binary: str
    recommended: bool
    subscription: bool
    selected: bool = False

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "letter": self.letter,
            "label": self.label,
            "recommended": self.recommended,
            "subscription": self.subscription,
            "selected": self.selected,
        }


@dataclass
class Choice:
    action: str
    reason: str = ""
    next_step: str = ""


@dataclass
class Score:
    percent: float
    fraction: tuple[int, int] | None = None
    compare: tuple[int, int] | None = None
    from_accuracy: bool = False

    def label(self) -> str:
        if self.from_accuracy:
            return "score %d" % int(round(self.percent))
        if self.fraction:
            text = "%d/%d harder tasks" % self.fraction
            if self.compare:
                text += " vs %d/%d" % self.compare
            return text
        return "score %d" % int(round(self.percent))


@dataclass
class FirstScreen:
    models: list[LocalModel] = field(default_factory=list)
    tools: list[ToolRow] = field(default_factory=list)
    preface: str = ""
    why: str = ""
    next_step: str = ""
    ollama_up: bool = False
    default_name: str = ""
    show_all: bool = False

    @property
    def model(self) -> LocalModel | None:
        for row in self.models:
            if row.selected:
                return row
        return None

    @property
    def tool(self) -> ToolRow | None:
        for row in self.tools:
            if row.selected:
                return row
        return None

    def can_launch(self) -> bool:
        tool = self.tool
        if tool is None:
            return False
        if tool.subscription:
            return True
        model = self.model
        return model is not None and model.can_run

    def command(self) -> str:
        tool = self.tool
        if tool is None or not self.can_launch():
            return ""
        if tool.subscription:
            return "dolios launch %s --yes" % tool.id
        model = self.model
        if model is None:
            return ""
        import shlex
        return "dolios launch %s --model %s --yes" % (tool.id, shlex.quote(_command_model(model)))

    def to_json(self) -> dict:
        model = self.model
        runnable = model is not None and model.can_run
        return {
            "default_model": model.name if runnable else None,
            "default_tool": self.tool.id if self.tool else None,
            "models": [row.to_json() for row in self.models],
            "tools": [row.to_json() for row in self.tools],
            "command": self.command(),
            "why": self.why,
            "next_step": self.next_step,
            "ollama_up": self.ollama_up,
        }


def _command_model(model: LocalModel) -> str:
    if model.spec.startswith("ollama:"):
        return model.spec.split(":", 1)[1]
    return model.spec


def records_root() -> Path:
    raw = (os.environ.get("DOLIOS_LAUNCH_RECORDS") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parents[1]


def _base_name(tag: str) -> str:
    text = (tag or "").strip()
    if text.lower().endswith(":latest"):
        text = text[: -len(":latest")]
    return _CONTEXT_SUFFIX.sub("", text)


def _aliases(tag: str) -> list[str]:
    out: list[str] = []
    for item in (tag.strip(), _base_name(tag)):
        if item and item not in out:
            out.append(item)
        low = item.lower()
        if low and low not in out:
            out.append(low)
    return out


def _alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _percent(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if number < 0:
        return None
    if number <= 1:
        return number * 100.0
    if number <= 100:
        return number
    return None


def _clone(score: Score) -> Score:
    return Score(score.percent, score.fraction, score.compare, score.from_accuracy)


def _put_score(table: dict[str, Score], key: str, score: Score, *, replace: bool) -> None:
    if not key:
        return
    prev = table.get(key)
    if prev is None:
        table[key] = _clone(score)
        return
    if prev.from_accuracy and not score.from_accuracy:
        if prev.fraction is None and score.fraction is not None:
            prev.fraction = score.fraction
            prev.compare = score.compare or prev.compare
        return
    if replace and (not prev.from_accuracy or score.percent >= prev.percent):
        nxt = _clone(score)
        if nxt.fraction is None and prev.fraction is not None:
            nxt.fraction = prev.fraction
            nxt.compare = nxt.compare or prev.compare
        table[key] = nxt


def _add_accuracy(table: dict[str, Score], name: object, accuracy: object) -> None:
    percent = _percent(accuracy)
    if percent is None or not isinstance(name, str) or not name.strip():
        return
    score = Score(percent=percent, from_accuracy=True)
    for key in _aliases(name):
        _put_score(table, key, score, replace=True)


def _add_fraction(
    table: dict[str, Score],
    keys: list[str],
    num: int,
    den: int,
    compare: tuple[int, int] | None = None,
) -> None:
    if den <= 0 or num < 0:
        return
    score = Score(percent=100.0 * num / den, fraction=(num, den), compare=compare, from_accuracy=False)
    for key in keys:
        _put_score(table, key, score, replace=True)


def _card_keys(name: str, stem: str) -> list[str]:
    keys = _aliases(name)
    for item in (stem, _alnum(stem), _alnum(name)):
        if item and item not in keys:
            keys.append(item)
    return keys


def load_scores(root: Path | None = None) -> dict[str, Score]:
    """Best decision accuracy and harder-set fractions from Dolios records."""
    base = root or records_root()
    table: dict[str, Score] = {}
    dogfood = base / "pipelines" / "dogfood"
    if dogfood.is_dir():
        for path in sorted(dogfood.glob("local-bench*/receipt*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            for row in data.get("models") or []:
                if not isinstance(row, dict):
                    continue
                decision = row.get("decision")
                accuracy = decision.get("accuracy") if isinstance(decision, dict) else None
                _add_accuracy(table, row.get("name"), accuracy)
            for row in data.get("nommap_results") or []:
                if isinstance(row, dict):
                    _add_accuracy(table, row.get("name"), row.get("accuracy"))
    stages = base / "data" / "stages"
    if stages.is_dir():
        for path in sorted(stages.glob("*.json")):
            if path.name.startswith("_"):
                continue
            try:
                card = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if not isinstance(card, dict):
                continue
            _scores_from_card(table, card, path.stem)
    return table


def _scores_from_card(table: dict[str, Score], card: dict, stem: str) -> None:
    name = card.get("name") if isinstance(card.get("name"), str) else stem
    evidence = card.get("evidence")
    if isinstance(evidence, str):
        lines = [evidence]
    elif isinstance(evidence, list):
        lines = [item for item in evidence if isinstance(item, str)]
    else:
        lines = []
    owner = _card_keys(name, stem)
    for line in lines:
        pos = line.lower().find(_HARDER_WORD)
        if pos < 0:
            continue
        tail = line[pos:]
        versus = _VS_MODEL.search(tail)
        owner_src = tail[: versus.start()] if versus else tail
        found = _FRACTION.search(owner_src)
        compare = None
        if versus:
            compare = (int(versus.group(2)), int(versus.group(3)))
            _add_fraction(table, _aliases(versus.group(1)), compare[0], compare[1])
        if found:
            _add_fraction(table, owner, int(found.group(1)), int(found.group(2)), compare)


def lookup_score(table: dict[str, Score], name: str, *, fuzzy: bool) -> Score | None:
    for key in _aliases(name):
        found = table.get(key)
        if found is not None:
            return found
    if not fuzzy:
        return None
    needle = _alnum(_base_name(name))
    if len(needle) < 8:
        return None
    best: tuple[int, Score] | None = None
    for key, score in table.items():
        folded = _alnum(key)
        if len(folded) < 8:
            continue
        if folded in needle or needle in folded:
            if best is None or len(folded) > best[0]:
                best = (len(folded), score)
    return None if best is None else best[1]


def _established_rank(name: str) -> int:
    if name.lower() == ESTABLISHED:
        return 0
    if _base_name(name).lower() == ESTABLISHED:
        return 1
    return 2


def _display_tag(name: str) -> str:
    if name.lower().endswith(":latest"):
        return name[: -len(":latest")]
    return name


def _size_note(size: object) -> str:
    if isinstance(size, bool) or not isinstance(size, (int, float)):
        return ""
    if size <= 0:
        return ""
    gb = float(size) / 1_000_000_000
    if gb >= 1:
        return "%d GB" % int(round(gb))
    return "%d MB" % int(round(float(size) / 1_000_000))


def _byte_size(size: object) -> int | None:
    if isinstance(size, bool) or not isinstance(size, (int, float)):
        return None
    if size <= 0:
        return None
    return int(size)


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number <= 0 or number != number:
        return None
    return number


@dataclass
class _Attempt:
    order: int
    failed: bool
    speed: float | None
    skipped: bool


@dataclass
class _RuntimeRecord:
    attempts: list[_Attempt] = field(default_factory=list)

    def failed_recent(self) -> bool:
        """The latest real try on this runtime failed to load.

        A later successful run clears an older cold-load timeout. A skip
        or a deferred attempt is not a success, so it does not clear one.
        """
        real = [item for item in self.attempts if not item.skipped]
        if not real:
            return False
        latest = max(real, key=lambda item: item.order)
        return latest.failed

    def median_decode(self) -> float | None:
        """Median of one decode figure per bench run, for this runtime.

        Per-case samples inside a run are not separate speeds. One slow
        run under load therefore cannot hide a model that is usually fast:
        the median stays with the typical runs.
        """
        speeds = sorted(item.speed for item in self.attempts if item.speed is not None)
        if not speeds:
            return None
        mid = len(speeds) // 2
        if len(speeds) % 2:
            return speeds[mid]
        return (speeds[mid - 1] + speeds[mid]) / 2.0


def _bench_rank(path: Path) -> int:
    match = re.fullmatch(r"local-bench(?:-(\d+))?", path.parent.name)
    if match is None or match.group(1) is None:
        return 0
    return int(match.group(1))


def _summary_decode(obj: dict) -> float | None:
    """One run-level decode speed. Prompt speed and per-case samples are ignored."""
    speed = obj.get("speed")
    if isinstance(speed, dict):
        found = _finite(speed.get("eval_tok_s"))
        if found is not None:
            return found
    for key in ("decode_p50", "decode_tok_s_p50", "decode_tok_s_mean"):
        found = _finite(obj.get(key))
        if found is not None:
            return found
    tok = obj.get("tok_s")
    if isinstance(tok, dict):
        decode = tok.get("decode")
        if isinstance(decode, dict):
            found = _finite(decode.get("p50"))
            if found is not None:
                return found
        else:
            found = _finite(decode)
            if found is not None:
                return found
    return _finite(obj.get("decode"))


def _blob(obj: dict, keys: tuple[str, ...]) -> str:
    return " ".join(str(obj.get(key) or "") for key in keys).lower()


def _mentions_failure(text: str) -> bool:
    if any(phrase in text for phrase in _FAIL_PHRASES):
        return True
    return _TIMEOUT_WORD.search(text) is not None


def _is_skip(obj: dict) -> bool:
    verdict = str(obj.get("verdict") or "").strip().upper()
    if verdict in _SKIP_VERDICTS:
        return True
    status = str(obj.get("status") or "").strip().lower()
    if status.startswith("skip"):
        return True
    text = _blob(obj, ("outcome", "status", "reason"))
    if "not attempted" in text:
        return True
    if "deferred" in text and not _mentions_failure(text):
        return True
    return False


def _is_failure(obj: dict) -> bool:
    if _is_skip(obj):
        return False
    verdict = str(obj.get("verdict") or "").strip().upper()
    if verdict in _FAIL_VERDICTS:
        return True
    if verdict == "RAN":
        return False
    outcome = str(obj.get("outcome") or "").strip().lower()
    if outcome == "timeout" or outcome.startswith("timeout"):
        return True
    return _mentions_failure(_blob(obj, ("outcome", "cold_error", "status", "reason")))


def _is_attempt(obj: dict) -> bool:
    if any(key in obj for key in ("verdict", "outcome", "cold_error", "status")):
        return True
    if _summary_decode(obj) is not None:
        return True
    decision = obj.get("decision")
    return isinstance(decision, dict) and bool(decision)


def _object_runtime(obj: dict, inherited: str) -> str:
    backend = obj.get("backend")
    if isinstance(backend, str) and backend.strip():
        low = backend.lower()
        if "ollama" in low:
            return "ollama"
        if any(word in low for word in ("llama", "nommap", "rocm", "vulkan")):
            return "llamacpp"
    return inherited


def _runtime_from_key(key: str, inherited: str) -> str:
    # "ollama" contains the letters "llama", so the Ollama check has to win.
    low = key.lower()
    if "ollama" in low:
        return "ollama"
    if "nommap" in low or any(word in low for word in ("vulkan", "rocm", "llama")):
        return "llamacpp"
    return inherited


def _add_attempt(table: dict[str, dict[str, _RuntimeRecord]], name: str, runtime: str, attempt: _Attempt) -> None:
    key = _base_name(name).lower()
    if not key or not runtime:
        return
    bucket = table.setdefault(key, {})
    bucket.setdefault(runtime, _RuntimeRecord()).attempts.append(attempt)


def _consider(obj: dict, runtime: str, order: int, table: dict[str, dict[str, _RuntimeRecord]]) -> None:
    name = obj.get("name")
    if not isinstance(name, str) or not name.strip() or not _is_attempt(obj):
        return
    skipped = _is_skip(obj)
    _add_attempt(
        table,
        name,
        _object_runtime(obj, runtime),
        _Attempt(order, False if skipped else _is_failure(obj), _summary_decode(obj), skipped),
    )


def _walk(obj: object, runtime: str, base: int, counter: list[int], table: dict[str, dict[str, _RuntimeRecord]]) -> None:
    if isinstance(obj, dict):
        _consider(obj, runtime, base + counter[0], table)
        for key, value in obj.items():
            if not isinstance(key, str) or key in _SKIP_DESCENT or key.startswith("baselines"):
                continue
            child = _runtime_from_key(key, runtime)
            if isinstance(value, list):
                for item in value:
                    counter[0] += 1
                    _walk(item, child, base, counter, table)
            else:
                _walk(value, child, base, counter, table)
    elif isinstance(obj, list):
        for item in obj:
            counter[0] += 1
            _walk(item, runtime, base, counter, table)


def load_practicality(root: Path | None = None) -> dict[str, dict[str, _RuntimeRecord]]:
    """Cold-load outcomes and decode speeds from local-bench receipts.

    Keyed by the base model name, then by runtime (ollama or llamacpp).
    A context tag such as ``-32k`` uses the base model's record.
    """
    base = root or records_root()
    table: dict[str, dict[str, _RuntimeRecord]] = {}
    dogfood = base / "pipelines" / "dogfood"
    if not dogfood.is_dir():
        return table
    paths = sorted(path for path in dogfood.glob("local-bench*/receipt*.json") if path.is_file())
    for index, path in enumerate(paths):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        runtime = "llamacpp" if "nommap" in path.name else "ollama"
        _walk(data, runtime, _bench_rank(path) * 1_000_000 + index * 1_000, [0], table)
    return table


def _record_for(table: dict[str, dict[str, _RuntimeRecord]], name: str, runtime: str) -> _RuntimeRecord | None:
    bucket = table.get(_base_name(name).lower())
    if not bucket:
        return None
    return bucket.get(runtime)


def _model_runtime(model: LocalModel) -> str:
    return "ollama" if model.kind == "ollama" else "llamacpp"


def _is_practical(model: LocalModel, table: dict[str, dict[str, _RuntimeRecord]]) -> bool:
    """Runnable, not too large, not failed recently, and not usually slow.

    Size comes from the installed weights. Speed and failures come from
    that model's runtime only, so a llama.cpp run does not excuse an
    Ollama cold-load timeout.
    """
    if not model.can_run:
        return False
    if model.size_bytes is not None and model.size_bytes > _MAX_PRACTICAL_BYTES:
        return False
    record = _record_for(table, model.name, _model_runtime(model))
    if record is None:
        return True
    if record.failed_recent():
        return False
    median = record.median_decode()
    if median is not None and median < _MIN_DECODE_TPS:
        return False
    return True


def _skip_weight(name: str) -> bool:
    parts = set(re.split(r"[^a-z0-9]+", name.lower()))
    return bool(parts & _SKIP_PARTS)


def _cache_files() -> list[Path]:
    raw = (os.environ.get("DOLIOS_LAUNCH_CACHE") or "").strip()
    found: list[Path] = []
    if raw:
        for piece in raw.split(os.pathsep):
            root = Path(piece).expanduser()
            if root.is_dir():
                found.extend(path for path in root.rglob("*.gguf") if path.is_file())
        return found
    homes: list[Path] = [Path.home() / ".cache"]
    xdg = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    if xdg:
        homes.append(Path(xdg))
    seen: set[Path] = set()
    for cache in homes:
        dolios = cache / "dolios"
        if dolios.is_dir():
            for child in dolios.iterdir():
                models = child / "models"
                if models.is_dir():
                    for path in models.glob("*.gguf"):
                        if path.is_file():
                            resolved = path.resolve()
                            if resolved not in seen:
                                seen.add(resolved)
                                found.append(path)
        llama = cache / "llama.cpp"
        if llama.is_dir():
            for path in llama.rglob("*.gguf"):
                if path.is_file():
                    resolved = path.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append(path)
    return found


def _fetch_json(url: str, timeout: float = 0.4) -> dict | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if not 200 <= int(getattr(resp, "status", 200)) < 300:
                return None
            data = json.loads(resp.read().decode())
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def ollama_present(timeout: float = 0.4) -> tuple[list[dict], bool]:
    """Tags from GET /api/tags. The bool is false when Ollama cannot be read."""
    from .launch import ollama_host

    data = _fetch_json(ollama_host() + "/api/tags", timeout=timeout)
    if data is None:
        return [], False
    rows: list[dict] = []
    for row in data.get("models") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name.lower().endswith(":cloud"):
            continue
        rows.append({"name": name, "size": row.get("size")})
    return rows, True


def _served_ids() -> set[str]:
    from .launch import _with_v1, llamacpp_spine

    spine = llamacpp_spine()
    if spine.get("status") != "ready":
        return set()
    base = _with_v1(str(spine.get("base_url") or ""))
    data = _fetch_json(base + "/models")
    if data is None:
        return set()
    found: set[str] = set()
    for row in data.get("data") or data.get("models") or []:
        if not isinstance(row, dict):
            continue
        ident = row.get("id") or row.get("name")
        if isinstance(ident, str) and ident.strip():
            found.add(ident.strip().lower())
    return found


def _gguf_running(path: Path, served: set[str]) -> bool:
    stem = path.stem.lower()
    if stem in served:
        return True
    for ident in served:
        if ident == stem or ident.endswith("/" + stem):
            return True
    return False


def _model_row(
    name: str,
    spec: str,
    kind: str,
    score: Score | None,
    *,
    can_run: bool,
    note: str,
    size_bytes: int | None = None,
) -> LocalModel:
    return LocalModel(
        name=name,
        spec=spec,
        kind=kind,
        percent=None if score is None else score.percent,
        score_label="" if score is None else score.label(),
        can_run=can_run,
        note=note,
        size_bytes=size_bytes,
    )


def _choose(models: list[LocalModel]) -> LocalModel | None:
    runnable = [row for row in models if row.can_run]
    if not runnable:
        return None
    practical = [row for row in runnable if row.practical]
    # Every runnable model is too big, too slow, or failed recently.
    # Still pick one so launch has a model, and say so in plain words.
    pool_source = practical if practical else runnable
    scored = [row for row in pool_source if row.percent is not None]
    pool = scored or pool_source

    def rank(row: LocalModel) -> tuple:
        score = round(row.percent) if row.percent is not None else -1
        return (-score, _established_rank(row.name), row.name.lower())

    return sorted(pool, key=rank)[0]


def _why(chosen: LocalModel, models: list[LocalModel]) -> str:
    if not chosen.practical:
        return "no fast, reliable model is installed, so Dolios kept the best score it can run"
    if chosen.percent is None:
        practical = [row for row in models if row.practical]
        if len(practical) == 1:
            return "only fast, reliable model that can run here"
        return "no scored fast model is installed, so Dolios kept this one"
    return "best score among fast, reliable models here"


def _context_family(row: LocalModel) -> tuple[str, str]:
    if row.kind != "ollama":
        return (row.kind, row.name)
    return (row.kind, _base_name(row.name).lower())


def _visible_models(screen: FirstScreen) -> list[LocalModel]:
    models = screen.models
    if screen.show_all or len(models) <= _COMPACT_LIMIT:
        return list(models)
    # A context-size variant shares one slot with its base model.
    # The full list ("a") still shows every variant.
    distinct: dict[tuple[str, str], LocalModel] = {}
    for row in models:
        if not row.practical:
            continue
        key = _context_family(row)
        prev = distinct.get(key)
        if prev is None or (
            _CONTEXT_SUFFIX.search(prev.name) and not _CONTEXT_SUFFIX.search(row.name)
        ):
            distinct[key] = row
    head = list(distinct.values())[:_COMPACT_LIMIT]
    if not head:
        head = list(models[:_COMPACT_LIMIT])
    chosen = screen.model
    if chosen is not None and all(chosen is not row for row in head):
        # If the user picked a context variant whose base is shown,
        # show that variant in the same slot.
        for index, row in enumerate(head):
            if _context_family(row) == _context_family(chosen) and row.practical:
                head[index] = chosen
                return head
        keep = {id(row) for row in head}
        keep.add(id(chosen))
        return [row for row in models if id(row) in keep]
    return head


def _installed(binary: str) -> bool:
    return shutil.which(binary) is not None


def _catalog_tools(root: Path, used_letters: set[str]) -> list[ToolRow]:
    stages = root / "data" / "stages"
    if not stages.is_dir():
        return []
    rows: list[ToolRow] = []
    seen: set[str] = set()
    for path in sorted(stages.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(card, dict):
            continue
        if str(card.get("integration_stage") or "") not in _STAGE_OK:
            continue
        name = card.get("name") if isinstance(card.get("name"), str) else path.stem
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        spec = _CATALOG_LOCAL.get(slug) or _CATALOG_LOCAL.get(path.stem)
        if spec is None or slug in seen:
            continue
        letter, label, binary = spec
        if letter in used_letters or not _installed(binary):
            continue
        seen.add(slug)
        used_letters.add(letter)
        rows.append(ToolRow(slug, letter, label, binary, False, False))
    return rows


def _tools(root: Path) -> list[ToolRow]:
    rows: list[ToolRow] = []
    used: set[str] = {_SHOW_LETTER}
    for ident, letter, label, binary, recommended, subscription in _FIXED_TOOLS:
        if not _installed(binary):
            continue
        used.add(letter)
        rows.append(ToolRow(ident, letter, label, binary, recommended, subscription))
    rows.extend(_catalog_tools(root, used))
    if rows:
        rows[0].selected = True
    return rows


def _sort_models(models: list[LocalModel]) -> list[LocalModel]:
    def rank(row: LocalModel) -> tuple:
        score = round(row.percent) if row.percent is not None else -1
        return (0 if row.can_run else 1, -score, _established_rank(row.name), row.name.lower())

    return sorted(models, key=rank)


def build_first_screen() -> FirstScreen:
    root = records_root()
    scores = load_scores(root)
    practicality = load_practicality(root)
    tags, ollama_up = ollama_present()
    files = [path for path in _cache_files() if not _skip_weight(path.name)]
    served = _served_ids() if files else set()
    models: list[LocalModel] = []
    for row in tags:
        name = _display_tag(str(row["name"]))
        score = lookup_score(scores, name, fuzzy=False)
        size_bytes = _byte_size(row.get("size"))
        note = _size_note(row.get("size"))
        models.append(
            _model_row(name, "ollama:" + name, "ollama", score, can_run=True, note=note, size_bytes=size_bytes)
        )
    for path in files:
        score = lookup_score(scores, path.stem, fuzzy=True)
        running = _gguf_running(path, served)
        size_bytes = _byte_size(path.stat().st_size)
        note = _size_note(size_bytes) if running else "downloaded, not running"
        models.append(
            _model_row(
                path.stem,
                "llamacpp:" + path.stem,
                "gguf",
                score,
                can_run=running,
                note=note,
                size_bytes=size_bytes,
            )
        )
    models = _sort_models(models)
    for row in models:
        row.practical = _is_practical(row, practicality)
    chosen = _choose(models)
    if chosen is not None:
        for row in models:
            row.selected = row is chosen
    screen = FirstScreen(models=models, tools=_tools(root), ollama_up=ollama_up)
    if chosen is not None and chosen.can_run:
        screen.why = _why(chosen, models)
        screen.default_name = chosen.name
    if not ollama_up and chosen is not None:
        screen.preface = "Ollama is not running. This model is already being served."
    elif not ollama_up and not any(row.can_run for row in models):
        screen.preface = "Ollama is not running, so Dolios cannot list models there."
        screen.next_step = "start it with: ollama serve"
    elif ollama_up and not models:
        screen.preface = "Ollama is running, but no local model is installed."
        screen.next_step = "install a model in Ollama, then run dolios launch again. Dolios will not download one."
    elif not any(row.can_run for row in models):
        screen.preface = "A model file is downloaded, but nothing is serving it. Dolios will not start it."
        screen.next_step = "start Ollama with: ollama serve"
    if screen.tools and not screen.can_launch() and not screen.next_step:
        screen.next_step = "install OpenCode, then run dolios launch again"
    if not screen.tools:
        screen.next_step = screen.next_step or "install OpenCode, then run dolios launch again"
    return screen


def render_screen(screen: FirstScreen) -> str:
    lines = ["Dolios", ""]
    if screen.preface:
        lines.append(screen.preface)
        lines.append("")
    chosen = screen.model
    if chosen is not None and chosen.can_run:
        label = ("  (%s)" % chosen.score_label) if chosen.score_label else ""
        why = screen.why if chosen.name == screen.default_name else "selected from the list"
        lines.append("Model: %s%s  - %s" % (chosen.name, label, why))
        lines.append("")
    lines.append("Local models on this machine")
    shown = _visible_models(screen)
    if not screen.models:
        lines.append("   (none)")
    else:
        for index, row in enumerate(shown, 1):
            score = row.score_label or "no score yet"
            note = ("   (%s)" % row.note) if row.note else ""
            mark = "   <- selected" if row.selected else ""
            lines.append("   %-2d %s  %s%s%s" % (index, row.name, score, note, mark))
        if len(screen.models) > _COMPACT_LIMIT and not screen.show_all:
            lines.append("   %s = show all %d models" % (_SHOW_LETTER, len(screen.models)))
    lines.append("")
    lines.append("Open it with")
    if not screen.tools:
        lines.append("   (none installed)")
    else:
        for tool in screen.tools:
            if tool.subscription:
                extra = "   uses its own subscription model"
            elif tool.recommended:
                extra = "   recommended"
            else:
                extra = ""
            lines.append("   %s  %s%s" % (tool.letter, tool.label, extra))
    lines.append("")
    tool = screen.tool
    if screen.can_launch() and tool is not None and chosen is not None and chosen.can_run and not tool.subscription:
        lines.append(
            "Enter = open %s with %s.  Type a number to change the model, a letter to change the tool, q to quit."
            % (tool.label, chosen.name)
        )
    elif screen.can_launch() and tool is not None and tool.subscription:
        lines.append(
            "Enter = open %s. It uses its own subscription model.  Type a number to change the model, a letter to change the tool, q to quit."
            % tool.label
        )
    elif chosen is not None and not chosen.can_run:
        lines.append("That model is downloaded, but its server is not running. Dolios will not start it.")
    elif screen.next_step:
        lines.append("Next: " + screen.next_step)
    else:
        lines.append("Type q to quit.")
    return "\n".join(lines) + "\n"


def apply_choice(screen: FirstScreen, text: str) -> Choice:
    raw = (text or "").strip()
    if raw == "":
        if screen.can_launch():
            return Choice("launch")
        model = screen.model
        if model is not None and not model.can_run:
            return Choice(
                "invalid",
                "That model is downloaded, but its server is not running. Dolios will not start it.",
            )
        return Choice("invalid", screen.next_step or "Nothing is ready to open.")
    if raw.lower() == "q":
        return Choice("quit")
    shown = _visible_models(screen)
    if raw.isdigit():
        number = int(raw)
        if 1 <= number <= len(shown):
            for row in screen.models:
                row.selected = False
            shown[number - 1].selected = True
            screen.show_all = False
            return Choice("again")
        return Choice("invalid", "No model %d. Type a number from the list." % number)
    lowered = raw.lower()
    if lowered in {_SHOW_LETTER, "all"} and len(screen.models) > _COMPACT_LIMIT:
        screen.show_all = True
        return Choice("again")
    for tool in screen.tools:
        if lowered == tool.letter or lowered == tool.id:
            for row in screen.tools:
                row.selected = False
            tool.selected = True
            return Choice("again")
    if ":" in raw:
        from .launch import LaunchError, parse_model

        try:
            parse_model(raw)
        except LaunchError as exc:
            return Choice("refuse", exc.reason, exc.next_step)
    return Choice("invalid", "Type a number from the list, a letter for a tool, Enter to open, or q to quit.")
