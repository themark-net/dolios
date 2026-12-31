"""Model-first screen for `dolios launch` with no tool name.

Lists local models that are actually present, with scores from Dolios
records, then the installed tools that can open one. Does not pull weights
and does not start a server.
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

# Fixed rows, in screen order. A missing binary is left off the screen.
_FIXED_TOOLS = (
    ("opencode", "o", "OpenCode", "opencode", True, False),
    ("hermes", "h", "Hermes Agent", "hermes", False, False),
    ("grok", "g", "Grok Build", "grok", False, True),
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
            return "dolios launch %s" % tool.id
        model = self.model
        if model is None:
            return ""
        return "dolios launch %s --model %s" % (tool.id, _command_model(model))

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


def _model_row(name: str, spec: str, kind: str, score: Score | None, *, can_run: bool, note: str) -> LocalModel:
    return LocalModel(
        name=name,
        spec=spec,
        kind=kind,
        percent=None if score is None else score.percent,
        score_label="" if score is None else score.label(),
        can_run=can_run,
        note=note,
    )


def _choose(models: list[LocalModel]) -> LocalModel | None:
    runnable = [row for row in models if row.can_run]
    if not runnable:
        return None
    scored = [row for row in runnable if row.percent is not None]
    pool = scored or runnable

    def rank(row: LocalModel) -> tuple:
        score = round(row.percent) if row.percent is not None else -1
        return (-score, _established_rank(row.name), row.name.lower())

    return sorted(pool, key=rank)[0]


def _why(chosen: LocalModel, models: list[LocalModel]) -> str:
    runnable = [row for row in models if row.can_run]
    if chosen.percent is None:
        if len(runnable) == 1:
            return "only local model that can run here"
        return "no scored model can run, so Dolios kept this one"
    best = round(chosen.percent)
    tied = [row for row in runnable if row.percent is not None and round(row.percent) == best]
    if len(tied) > 1 and _established_rank(chosen.name) < 2:
        return "tied score, so Dolios kept the usual local model"
    return "best-scoring local model installed here"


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
    used: set[str] = set()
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
    tags, ollama_up = ollama_present()
    files = [path for path in _cache_files() if not _skip_weight(path.name)]
    served = _served_ids() if files else set()
    models: list[LocalModel] = []
    for row in tags:
        name = _display_tag(str(row["name"]))
        score = lookup_score(scores, name, fuzzy=False)
        note = _size_note(row.get("size"))
        models.append(_model_row(name, "ollama:" + name, "ollama", score, can_run=True, note=note))
    for path in files:
        score = lookup_score(scores, path.stem, fuzzy=True)
        running = _gguf_running(path, served)
        note = "" if running else "downloaded, not running"
        if running:
            size = _size_note(path.stat().st_size)
            note = size
        models.append(
            _model_row(path.stem, "llamacpp:" + path.stem, "gguf", score, can_run=running, note=note)
        )
    models = _sort_models(models)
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
    if not screen.models:
        lines.append("   (none)")
    else:
        for index, row in enumerate(screen.models, 1):
            score = row.score_label or "no score yet"
            note = ("   (%s)" % row.note) if row.note else ""
            mark = "   <- selected" if row.selected else ""
            lines.append("   %-2d %s  %s%s%s" % (index, row.name, score, note, mark))
    lines.append("")
    lines.append("Open it with")
    if not screen.tools:
        lines.append("   (none installed)")
    else:
        for tool in screen.tools:
            extra = "   recommended" if tool.recommended else ""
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
            "Enter = open %s.  Type a number to change the model, a letter to change the tool, q to quit."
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
    if raw.isdigit():
        number = int(raw)
        if 1 <= number <= len(screen.models):
            for row in screen.models:
                row.selected = False
            screen.models[number - 1].selected = True
            return Choice("again")
        return Choice("invalid", "No model %d. Type a number from the list." % number)
    lowered = raw.lower()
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
