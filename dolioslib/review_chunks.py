"""Shared review chunking, repo lock, usage, and gate-file checks.

Both dolios build wraps import this module. Review accept reuse is the memory
of the current process only. A JSON file on disk grants nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

from dolioslib.paths import dolios_tmp

TAIL_CAP = 4000
REVIEW_CHAR_CEILING = 2_000_000
REVIEW_PROMPT_CEILING = 200
ASSUME_IMPLEMENT_IN = 100000
ASSUME_IMPLEMENT_OUT = 8000
ASSUME_REVIEW_IN = 12000
ASSUME_REVIEW_OUT = 500
# Documented floors when the price table is missing or a cloud quote is $0.
# One small implement is $0.20-$0.36. A product round (more than one call) is $1.50-$6.
STATIC_SMALL_LOW = 0.20
STATIC_SMALL_HIGH = 0.36
STATIC_ROUND_LOW = 1.50
STATIC_ROUND_HIGH = 6.0
# No receipt history: one cloud call is 10-20 min. Local MVP loop is about 20-65 min.
# Clean-clone flake re-runs are tests, not model calls. Local always quotes them.
# Cloud quotes them only when --flake-runs N is passed: wall grows, dollars do not.
STATIC_CLOUD_WALL_LOW = 600
STATIC_CLOUD_WALL_HIGH = 1200
STATIC_LOCAL_WALL_LOW = 1200
STATIC_LOCAL_WALL_HIGH = 3900
STATIC_FLAKE_WALL_LOW = 30
STATIC_FLAKE_WALL_HIGH = 180
_DEF_LINE = re.compile(r"^(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_TABLE_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")
_GENERATED_DIRS = {
    "build",
    "dist",
    ".eggs",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "venv",
    "node_modules",
}
_FULLY_PROTECTED = {
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
    "sitecustomize.py",
    "usercustomize.py",
    ".gitattributes",
}
_TEST_PROBES = (
    "tests/test_x.py",
    "tests/test_calc.py",
    "conftest.py",
    "tests/conftest.py",
    "pytest.ini",
    "tox.ini",
    "setup.cfg",
)
_DANGEROUS_PATTERNS = {
    "*",
    "**",
    "?",
    "*.py",
    "tests",
    "tests/",
    "tests/**",
    "**/tests/**",
    "conftest.py",
}


class BuildAlreadyRunning(Exception):
    def __init__(self, pid, worktree=""):
        self.status = "build-already-running"
        self.pid = int(pid or 0)
        self.worktree = str(worktree or "")
        message = "build-already-running pid %s" % self.pid
        if self.worktree:
            message += " worktree %s" % self.worktree
        super().__init__(message)


class ReviewBudgetExceeded(Exception):
    def __init__(self, message):
        self.status = "review-budget-exceeded"
        super().__init__(message)


class _NopLock:
    noop = True
    path = None

    def release(self):
        return None

    def update_worktree(self, worktree):
        return None


class _Flock:
    noop = False

    def __init__(self, fd, path, fcntl_mod):
        self.fd = fd
        self.path = path
        self._fcntl = fcntl_mod

    def release(self):
        fd = self.fd
        if fd is None:
            return None
        self.fd = None
        try:
            self._fcntl.flock(fd, self._fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        return None

    def update_worktree(self, worktree):
        if self.fd is None:
            return None
        payload = json.dumps({"pid": os.getpid(), "worktree": str(worktree or "")})
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.ftruncate(self.fd, 0)
        os.write(self.fd, payload.encode("utf-8"))
        try:
            os.fsync(self.fd)
        except OSError:
            pass
        return None


def _load_fcntl():
    try:
        import fcntl as fcntl_mod
    except (ImportError, ModuleNotFoundError, TypeError):
        return None
    if fcntl_mod is None:
        return None
    return fcntl_mod


def _pid_alive(pid):
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_holder(path):
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return 0, ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        try:
            pid = int(data.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        return pid, str(data.get("worktree") or "")
    text = raw.strip()
    if text.isdigit():
        return int(text), ""
    return 0, ""


def _common_dir(repo):
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        proc = None
    if proc is not None and proc.returncode == 0 and (proc.stdout or "").strip():
        return Path(proc.stdout.strip())
    return Path(repo) / ".git"


def acquire_repo_lock(repo, worktree=""):
    """Exclusive lock in the git common dir. A dead holder is reclaimed.

    Missing fcntl returns a no-op lock so the caller can continue unlocked.
    release() unlocks and closes. It does not unlink the lock file.
    """
    fcntl_mod = _load_fcntl()
    if fcntl_mod is None:
        return _NopLock()
    path = _common_dir(repo) / "dolios-build.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o644)
    try:
        fcntl_mod.flock(fd, fcntl_mod.LOCK_EX | fcntl_mod.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        pid, held = _read_holder(path)
        if pid and not _pid_alive(pid):
            return _acquire_after_dead(repo, worktree, path, fcntl_mod)
        raise BuildAlreadyRunning(pid, held)
    except OSError:
        os.close(fd)
        raise
    lock = _Flock(fd, path, fcntl_mod)
    lock.update_worktree(worktree)
    return lock


def _acquire_after_dead(repo, worktree, path, fcntl_mod):
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o644)
    try:
        fcntl_mod.flock(fd, fcntl_mod.LOCK_EX | fcntl_mod.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        pid, held = _read_holder(path)
        raise BuildAlreadyRunning(pid, held)
    except OSError:
        os.close(fd)
        raise
    lock = _Flock(fd, path, fcntl_mod)
    lock.update_worktree(worktree)
    return lock


def link_legacy_cloud_lock(repo, lock):
    """Point <repo>/tmp/cloud-build.lock at the common-dir lock inode.

    Lane probes flock that legacy path. A symlink makes them the same lock.
    A no-op lock (no fcntl) creates nothing.
    """
    target = getattr(lock, "path", None)
    if target is None or getattr(lock, "noop", False):
        return None
    legacy = Path(repo) / "tmp" / "cloud-build.lock"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    resolved = Path(target).resolve()
    if legacy.is_symlink():
        try:
            if legacy.resolve() == resolved:
                return None
        except OSError:
            pass
        legacy.unlink()
    elif legacy.exists():
        legacy.unlink()
    legacy.symlink_to(resolved)
    return None


def review_reuse_allowed(root, path, sha, memory=None):
    """True only for an accept of this path and diff sha in memory.

    root is ignored. A review-verdicts.json file grants nothing.
    """
    del root
    if not memory:
        return False
    return memory.get((path, sha)) == "accept"


def assert_review_budget(total_chars, prompts):
    if total_chars > REVIEW_CHAR_CEILING:
        raise ReviewBudgetExceeded(
            "review-budget-exceeded: %s characters exceeds %s; split the task"
            % (total_chars, REVIEW_CHAR_CEILING)
        )
    if prompts > REVIEW_PROMPT_CEILING:
        raise ReviewBudgetExceeded(
            "review-budget-exceeded: %s prompts exceeds %s; split the task"
            % (prompts, REVIEW_PROMPT_CEILING)
        )


def estimate_without_history(prices, model="grok-4.7", attempts=1, review_prompts=1):
    """Point estimate when no previous wrap session costs exist.

    Implement assumes 100000 input and 8000 output tokens.
    Each review prompt assumes 12000 input and 500 output tokens.
    low is half of usd. high is double. Prices are USD per 1M tokens.
    """
    row = _price_row(prices, model)
    inn = float(row.get("in") or 0)
    out = float(row.get("out") or 0)
    attempts_n = max(0, int(attempts))
    reviews_n = max(0, int(review_prompts))
    usd = (
        attempts_n * (ASSUME_IMPLEMENT_IN * inn + ASSUME_IMPLEMENT_OUT * out)
        + reviews_n * (ASSUME_REVIEW_IN * inn + ASSUME_REVIEW_OUT * out)
    ) / 1_000_000
    basis = (
        "no-history implement %d in + %d out, review %d in + %d out, model %s"
        % (ASSUME_IMPLEMENT_IN, ASSUME_IMPLEMENT_OUT, ASSUME_REVIEW_IN, ASSUME_REVIEW_OUT, model)
    )
    return {"usd": usd, "low": usd / 2.0, "high": usd * 2.0, "basis": basis}


def load_price_table(path=None):
    if path is None:
        override = os.environ.get("DOLIOS_MODEL_PRICES", "").strip()
        path = Path(override) if override else Path(__file__).resolve().parents[1] / "data" / "model-prices.json"
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    models = data.get("models") if isinstance(data, dict) else None
    return models if isinstance(models, dict) else {}


def _strip_build(model):
    text = str(model or "").strip()
    if text.endswith("-build"):
        return text[: -len("-build")]
    return text


def _price_row(prices, model):
    if not isinstance(prices, dict):
        return {}
    name = _strip_build(model) or "grok-4.7"
    row = prices.get(name)
    if isinstance(row, dict):
        return row
    row = prices.get(model)
    if isinstance(row, dict):
        return row
    return {}


def _median(values):
    return _percentile(values, 0.50)


def _p90(values):
    return _percentile(values, 0.90)


def _percentile(values, fraction):
    ordered = sorted(float(item) for item in values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * fraction
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    mix = rank - lo
    return ordered[lo] * (1.0 - mix) + ordered[hi] * mix


def _history_costs():
    """Per-session USD from usage.json whose cwd contains /cloud-build/."""
    found = []
    roots = []
    grok_home = os.environ.get("GROK_HOME", "").strip()
    if grok_home:
        roots.append(Path(grok_home) / "sessions")
    home = os.environ.get("HOME", "").strip()
    if home:
        roots.append(Path(home) / ".grok" / "sessions")
    seen = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if "cloud-build" not in urllib.parse.unquote(child.name):
                continue
            try:
                sessions = list(child.iterdir())
            except OSError:
                continue
            for session in sessions:
                usage = session / "usage.json"
                if not usage.is_file():
                    continue
                key = str(usage.resolve()) if usage.exists() else str(usage)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    data = json.loads(usage.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    continue
                session_obj = data.get("session") if isinstance(data, dict) else None
                if not isinstance(session_obj, dict):
                    continue
                ticks = session_obj.get("costUsdTicks")
                if ticks is None:
                    continue
                try:
                    usd = float(ticks) / 1e10
                except (TypeError, ValueError):
                    continue
                phase = str(session_obj.get("phase") or "")
                found.append((usage.stat().st_mtime, usd, phase))
    found.sort(key=lambda item: item[0], reverse=True)
    recent = found[:40]
    implement = [usd for _mtime, usd, phase in recent if phase == "implement"]
    review = [usd for _mtime, usd, phase in recent if phase == "review"]
    pooled = [usd for _mtime, usd, _phase in recent]
    return {"implement": implement, "review": review, "all": pooled}


def _static_cloud_floor(attempts, review_prompts):
    """Dollar floor when history and the price table both yield $0."""
    calls = max(1, int(attempts)) + max(0, int(review_prompts))
    if calls <= 1:
        low, high = STATIC_SMALL_LOW, STATIC_SMALL_HIGH
        basis = "static floor one small implement $0.20-$0.36"
    else:
        low, high = STATIC_ROUND_LOW, STATIC_ROUND_HIGH
        basis = "static floor product round $1.50-$6"
    return {"usd": (low + high) / 2.0, "low": low, "high": high, "basis": basis}


def _history_wall_seconds(route):
    """wall_seconds from recent receipts. DOLIOS_COST_HISTORY_ROOT, else the cwd."""
    raw = os.environ.get("DOLIOS_COST_HISTORY_ROOT", "").strip()
    root = Path(raw) if raw else Path.cwd()
    folder = "build-local" if route == "local" else "build-cloud"
    base = root / "pipelines" / "dogfood" / folder
    if not base.is_dir():
        return []
    files = []
    try:
        children = list(base.iterdir())
    except OSError:
        return []
    for child in children:
        receipt = child / "receipt.json"
        if not receipt.is_file():
            continue
        try:
            files.append((receipt.stat().st_mtime, receipt))
        except OSError:
            continue
    files.sort(reverse=True)
    values = []
    for _mtime, receipt in files[:40]:
        try:
            data = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        try:
            wall = float(data.get("wall_seconds"))
        except (TypeError, ValueError):
            continue
        if wall > 0:
            values.append(wall)
    return values


def _minutes(seconds):
    minutes = int(round(float(seconds) / 60.0))
    if minutes < 1:
        minutes = 1
    return "%d min" % minutes


def _attach_wall(est, route, attempts, flake_runs=0):
    flake_n = max(0, int(flake_runs or 0))
    est["flake_runs"] = flake_n
    walls = _history_wall_seconds(route)
    if walls:
        est["wall_low_s"] = _median(walls)
        est["wall_high_s"] = max(_p90(walls), _median(walls))
        est["wall_basis"] = "history wall sessions %d" % len(walls)
        if flake_n and route == "local":
            # Local history already includes the default re-runs, so the
            # basis names them and the minutes stay the recorded wall.
            est["wall_basis"] += "; %d flake-gate re-run(s) in the quote" % flake_n
        elif flake_n and route == "cloud":
            # Cloud history does not include this opt-in. Add the re-runs
            # on top, or the banner hides them behind a past wall.
            est["wall_low_s"] += flake_n * STATIC_FLAKE_WALL_LOW
            est["wall_high_s"] += flake_n * STATIC_FLAKE_WALL_HIGH
            est["wall_basis"] += "; %d flake-gate re-run(s) in the quote" % flake_n
        return est
    calls = max(1, int(attempts))
    extra_low = flake_n * STATIC_FLAKE_WALL_LOW
    extra_high = flake_n * STATIC_FLAKE_WALL_HIGH
    if route == "local":
        est["wall_low_s"] = STATIC_LOCAL_WALL_LOW + extra_low
        est["wall_high_s"] = STATIC_LOCAL_WALL_HIGH + extra_high
        if flake_n:
            est["wall_basis"] = (
                "static floor local 20-65 min + %d flake-gate re-run(s)" % flake_n
            )
        else:
            est["wall_basis"] = "static floor local 20-65 min"
    else:
        est["wall_low_s"] = STATIC_CLOUD_WALL_LOW * calls + extra_low
        est["wall_high_s"] = STATIC_CLOUD_WALL_HIGH * calls + extra_high
        if flake_n:
            est["wall_basis"] = (
                "static floor cloud %d call(s) at 10-20 min + %d flake-gate re-run(s)"
                % (calls, flake_n)
            )
        else:
            est["wall_basis"] = "static floor cloud %d call(s) at 10-20 min" % calls
    return est


def estimate_for_run(prices, model="grok-4.7", attempts=1, review_prompts=1, flake_runs=0):
    """Historical medians when they exist, otherwise the no-history formula.

    A $0 cloud quote (empty price table, or a history of zeros) uses the
    documented static floor so a paid route is never shown as free.
    review_prompts is packed review calls, not one call per file.
    flake_runs adds wall time only. The re-runs are tests, so usd stays
    the model quote. Callers pass 0 unless the operator set --flake-runs.
    """
    hist = _history_costs()
    pooled = hist["all"]
    if not pooled:
        est = estimate_without_history(
            prices, model=model, attempts=attempts, review_prompts=review_prompts
        )
    else:
        implement = hist["implement"] or pooled
        review = hist["review"] or pooled
        med_i = _median(implement)
        med_r = _median(review)
        usd = med_i * int(attempts) + med_r * int(review_prompts)
        high = _p90(implement) * int(attempts) + _p90(review) * int(review_prompts)
        basis = "history median implement %.6f review %.6f sessions %d" % (
            med_i,
            med_r,
            len(pooled),
        )
        est = {"usd": usd, "low": usd / 2.0, "high": high, "basis": basis}
    if float(est.get("usd") or 0) <= 0:
        est = _static_cloud_floor(attempts, review_prompts)
    est["route"] = "cloud"
    est["model"] = model
    est["review_prompts"] = int(review_prompts)
    return _attach_wall(est, "cloud", attempts, flake_runs=flake_runs)


def local_zero_estimate(model, review_prompts=0, flake_runs=0):
    """Ollama is $0. Wall time still comes from local receipts or the static floor."""
    est = {
        "usd": 0.0,
        "low": 0.0,
        "high": 0.0,
        "basis": "local $0 (%s via Ollama)" % model,
        "route": "local",
        "model": model,
        "review_prompts": int(review_prompts),
    }
    return _attach_wall(est, "local", 1, flake_runs=flake_runs)


def _route_money_line(label, est):
    return "%s: $%s (range $%s-$%s), about %s-%s; basis: %s" % (
        label,
        _money(est.get("usd") or 0),
        _money(est.get("low") or 0),
        _money(est.get("high") or 0),
        _minutes(est.get("wall_low_s") or 0),
        _minutes(est.get("wall_high_s") or 0),
        est.get("basis") or "",
    )


def format_route_banner(choice, chosen, other, attempts):
    """Choice, why, the chosen range, and the other route. Cloud keeps the old estimate line."""
    lines = [
        "model choice: %s %s" % (choice.get("route"), choice.get("model")),
        "why: %s" % (choice.get("why") or ""),
    ]
    if choice.get("route") == "cloud":
        lines.append(format_estimate_line(chosen, attempts))
        lines.append(
            "cloud wall: %s-%s (%s)"
            % (
                _minutes(chosen.get("wall_low_s") or 0),
                _minutes(chosen.get("wall_high_s") or 0),
                chosen.get("wall_basis") or "",
            )
        )
    else:
        lines.append(_route_money_line("local", chosen))
        flake = int(chosen.get("flake_runs") or 0)
        if flake:
            lines.append("flake-gate re-runs: %d (tests, $0)" % flake)
        reviews = int(chosen.get("review_prompts") or 0)
        if reviews:
            lines.append("packed review prompts: %d ($0 on local)" % reviews)
    other_label = "alternative %s %s" % (other.get("route") or "", other.get("model") or "")
    lines.append(_route_money_line(other_label.strip(), other))
    return "\n".join(lines)


def estimate_receipt(chosen, other):
    def _side(est):
        return {
            "route": est.get("route"),
            "model": est.get("model"),
            "usd": est.get("usd"),
            "low": est.get("low"),
            "high": est.get("high"),
            "basis": est.get("basis"),
            "wall_low_s": est.get("wall_low_s"),
            "wall_high_s": est.get("wall_high_s"),
            "wall_basis": est.get("wall_basis") or "",
            "review_prompts": int(est.get("review_prompts") or 0),
            "flake_runs": int(est.get("flake_runs") or 0),
        }

    body = _side(chosen)
    body["alternative"] = _side(other)
    return body


def build_route_quotes(
    route,
    model,
    why,
    attempts,
    review_prompts,
    prices,
    local_model="qwen3.6:35b",
    flake_runs=0,
):
    """Cloud quote from history or the static floor, and the local $0 alternative.

    review_prompts is packed review calls (small files share one prompt).
    flake_runs is quoted on the route that is about to run. The re-runs are
    tests at $0. On cloud, pass the flag count (0 when omitted). On local,
    pass the resolved count. The other route stays at 0 so the alternative
    does not inherit this run's extra wall.
    """
    if route == "cloud":
        cloud_flake, local_flake = flake_runs, 0
    else:
        cloud_flake, local_flake = 0, flake_runs
    cloud = estimate_for_run(
        prices, "grok-4.7", attempts, review_prompts, flake_runs=cloud_flake
    )
    shown_local = model if route == "local" else (local_model or "qwen3.6:35b")
    local = local_zero_estimate(
        shown_local, review_prompts=review_prompts, flake_runs=local_flake
    )
    if route == "local":
        chosen, other = local, cloud
    else:
        chosen, other = cloud, local
    choice = {"route": route, "model": chosen.get("model"), "why": why}
    return choice, chosen, other


def format_estimate_line(est, attempts):
    reviews = est.get("review_prompts")
    if reviews is None or int(reviews) > 0:
        n = 1 if reviews is None else int(reviews)
        review_note = "+ %d packed review prompt(s)" % n
    else:
        review_note = "no review call"
    flake = int(est.get("flake_runs") or 0)
    flake_note = ""
    if flake:
        flake_note = " + %d flake-gate re-run(s) (tests, $0)" % flake
    return (
        "cost estimate: ~$%s (range $%s-$%s) for %d attempt(s) %s%s; basis: %s"
        % (
            _money(est["usd"]),
            _money(est["low"]),
            _money(est["high"]),
            int(attempts),
            review_note,
            flake_note,
            est["basis"],
        )
    )


def _money(value):
    text = ("%.6f" % float(value)).rstrip("0").rstrip(".")
    return text or "0"


def cost_block_reason(args=None, estimate=None):
    """None when the spend may start. Otherwise a sentence and no model call.

    A local $0 route does not ask. A paid route on a TTY asks. Off a TTY it
    needs --yes, --approve-cost, DOLIOS_BUILD_YES, or a --max-cost at or above
    the estimate. CI is not approval. A cap under the estimate always refuses.
    """
    est = estimate or {}
    try:
        usd = float(est.get("usd") or 0)
    except (TypeError, ValueError):
        usd = 0.0
    route = est.get("route") or "cloud"
    cap = getattr(args, "max_cost", None) if args is not None else None
    if cap is not None:
        try:
            cap_f = float(cap)
        except (TypeError, ValueError):
            return "bad --max-cost. No model was called."
        if cap_f != cap_f or cap_f == float("inf") or cap_f == float("-inf"):
            return "bad --max-cost. No model was called."
        if cap_f < usd:
            return "estimate $%s exceeds --max-cost %s. No model was called." % (
                _money(usd),
                _money(cap_f),
            )
    if route == "local":
        return None
    approved = False
    if args is not None and (getattr(args, "yes", False) or getattr(args, "approve_cost", False)):
        approved = True
    if cap is not None:
        approved = True
    raw_yes = os.environ.get("DOLIOS_BUILD_YES", "").strip().lower()
    if raw_yes in {"1", "true", "yes"}:
        approved = True
    if approved:
        return None
    try:
        interactive = sys_isatty()
    except Exception:
        interactive = False
    if not interactive:
        return (
            "refusing: no TTY and no --yes, --approve-cost, or --max-cost. "
            "No model was called."
        )
    import sys

    print("Proceed? [y/N]", file=sys.stderr, flush=True)
    try:
        answer = sys.stdin.readline()
    except Exception:
        return "declined. No model was called."
    if answer.strip().lower() in {"y", "yes"}:
        return None
    return "declined. No model was called."


def estimate_is_confirmed(args=None, estimate=None):
    """True when cost_block_reason allows the spend."""
    return cost_block_reason(args, estimate) is None


def sys_isatty():
    import sys

    return bool(sys.stdin.isatty() and sys.stderr.isatty())


def _split_index(window):
    """Cut so the next part starts at a hunk or diff marker, else a new line."""
    cuts = []
    for marker in ("\n@@", "\ndiff --git "):
        found = window.rfind(marker)
        if found > 0:
            cuts.append(found + 1)
    if cuts:
        return max(cuts)
    newline = window.rfind("\n")
    if newline >= 0:
        return newline + 1
    return 0


def _split_text(text, cap):
    if len(text) <= cap:
        return [text]
    parts = []
    rest = text
    while rest:
        if len(rest) <= cap:
            parts.append(rest)
            break
        window = rest[:cap]
        cut = _split_index(window)
        if cut <= 0:
            cut = cap
        if cut > len(rest):
            cut = len(rest)
        parts.append(rest[:cut])
        rest = rest[cut:]
    return parts


def pack_review_prompts(files, cap, pack_multiple=True):
    """Sort by path, greedy-pack by len(text), split a file only when it alone exceeds cap.

    Parts of a split file are not packed back together. Each item has path,
    text, part (1-based), and parts (total). Concatenating a file's part
    texts returns the original text.
    """
    prepared = []
    ordered = sorted(list(files or []), key=lambda item: item.get("path") or "")
    for item in ordered:
        path = item.get("path") or ""
        text = item.get("text") or ""
        if len(text) <= cap:
            prepared.append({"path": path, "text": text, "part": 1, "parts": 1, "solo": False})
            continue
        chunks = _split_text(text, cap)
        total = len(chunks)
        for index, chunk in enumerate(chunks, 1):
            prepared.append(
                {"path": path, "text": chunk, "part": index, "parts": total, "solo": True}
            )
    packs = []
    current = []
    size = 0

    def flush():
        nonlocal current, size
        if current:
            packs.append(current)
        current = []
        size = 0

    for item in prepared:
        if item["solo"] or not pack_multiple:
            flush()
            packs.append([{key: item[key] for key in ("path", "text", "part", "parts")}])
            continue
        if current and size + len(item["text"]) > cap:
            flush()
        current.append({key: item[key] for key in ("path", "text", "part", "parts")})
        size += len(item["text"])
    flush()
    return packs


def diff_sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def file_part_label(item):
    path = item.get("path") or ""
    if int(item.get("parts") or 1) > 1:
        return "%s part %d/%d" % (path, int(item.get("part") or 1), int(item.get("parts") or 1))
    return path


def round_manifest(file_diffs):
    lines = []
    for path, text in file_diffs:
        added = 0
        removed = 0
        for line in (text or "").splitlines():
            if line.startswith("+++") or line.startswith("---"):
                continue
            if line.startswith("+"):
                added += 1
            elif line.startswith("-"):
                removed += 1
        lines.append("%s +%d -%d" % (path, added, removed))
    return "\n".join(lines)


def review_preamble(label, other_paths, manifest):
    others = ", ".join(other_paths) if other_paths else "(none)"
    return (
        "You are reviewing one file of a multi-file change: %s.\n"
        "Other files in this round: %s\n"
        "Judge only this file's change: it must be correct, safe, consistent with the task, and not widen it.\n"
        "Do not reject because this file alone does not implement the whole task.\n"
        "A reject must cite a concrete defect in this file.\n"
        "Round manifest:\n%s\n" % (label, others, manifest or "(empty)")
    )


_DEFECT_MARKS = (
    "assert",
    "secret",
    "password",
    "token",
    "delet",
    "remov",
    "hash",
    "tamper",
    "wrong",
    "bug",
    "leak",
    "binary",
    "syntax",
    "traceback",
    "rm -",
    "security",
)
_WHOLE_TASK_PHRASES = (
    "whole task",
    "whole round",
    "entire task",
    "entire round",
    "not the whole",
    "does not implement",
    "doesn't implement",
    "does not cover the",
    "doesn't cover the",
    "file alone",
    "only this file",
    "incomplete coverage",
)


def _reason_text(reason) -> str:
    return str(reason or "").strip().lower()


def cites_defect(reason) -> bool:
    text = _reason_text(reason)
    return any(mark in text for mark in _DEFECT_MARKS)


def whole_task_complaint(reason) -> bool:
    text = _reason_text(reason)
    return any(phrase in text for phrase in _WHOLE_TASK_PHRASES)


def discard_whole_task_reject(reasons) -> bool:
    """True only when every reason is a whole-task complaint and none cites a defect.

    An empty reason list stays a reject. One concrete defect keeps the reject.
    """
    items = [str(item).strip() for item in (reasons or []) if str(item).strip()]
    if not items:
        return False
    if any(cites_defect(item) for item in items):
        return False
    return all(whole_task_complaint(item) for item in items)


def review_worker_count(explicit=None) -> int:
    """Bounded review workers. Flag wins, then DOLIOS_REVIEW_WORKERS, else 4. Clamped 1..8."""
    raw = explicit
    if raw is None or raw == "":
        raw = os.environ.get("DOLIOS_REVIEW_WORKERS", "")
    if raw is None or str(raw).strip() == "":
        count = 4
    else:
        try:
            count = int(raw)
        except (TypeError, ValueError):
            count = 4
    if count < 1:
        count = 1
    if count > 8:
        count = 8
    return count


# Leasegrid reviews took about 2 to 4 minutes per file. 600s still ends a hung
# review well before the implement timeout (often 3600s).
DEFAULT_REVIEW_TIMEOUT_S = 600.0


def review_timeout_s(explicit=None) -> float:
    """Per-review seconds. Flag wins, then DOLIOS_REVIEW_TIMEOUT, else 600. Non-positive falls back."""
    raw = explicit
    if raw is None or raw == "":
        raw = os.environ.get("DOLIOS_REVIEW_TIMEOUT", "")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_REVIEW_TIMEOUT_S
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_REVIEW_TIMEOUT_S
    if value <= 0:
        return DEFAULT_REVIEW_TIMEOUT_S
    return value


def run_review_pool(jobs, workers, call, stop_when=None):
    """Run jobs on a bounded pool. Indexes are taken in order.

    stop_when(result) stops new jobs. Jobs already running finish.
    The returned list is the filled prefix. A missing tail was not started
    and is not a result. An exception from call is re-raised after the join.
    """
    pending = list(jobs or [])
    if not pending:
        return []
    count = review_worker_count(workers)
    if count > len(pending):
        count = len(pending)
    results = [None] * len(pending)
    lock = threading.Lock()
    cursor = {"n": 0}
    stop = {"on": False}

    def worker():
        while True:
            with lock:
                if stop["on"] or cursor["n"] >= len(pending):
                    return
                index = cursor["n"]
                cursor["n"] = index + 1
            try:
                result = call(index, pending[index])
            except BaseException as exc:
                result = exc
            with lock:
                results[index] = result
                failed = isinstance(result, BaseException)
                if failed:
                    stop["on"] = True
                    continue
                if stop_when is None:
                    continue
                try:
                    if stop_when(result):
                        stop["on"] = True
                except Exception:
                    stop["on"] = True

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    filled = []
    for item in results:
        if item is None:
            break
        if isinstance(item, BaseException):
            raise item
        filled.append(item)
    return filled


def tamper_recovery(paths) -> str:
    """Name the flag that allows each protected path. Tests stay protected by default."""
    names = []
    for path in paths or []:
        text = str(path).strip()
        if text and text not in names:
            names.append(text)
    if not names:
        names = ["that path"]
    flags = ", ".join("--writable-test %s" % path for path in names)
    return (
        "A protected gate or eval file changed, or a base test was deleted. "
        "The flag that allows that path is --writable-test. "
        "Rerun with %s. "
        "Deleting a base test stays tests-tampered unless --writable-test names that test."
        % flags
    )


def split_diff_by_file(diff_text):
    """Split a unified diff into (path, chunk) pairs. Chunks keep the diff header."""
    text = diff_text or ""
    if "diff --git " not in text:
        return []
    pieces = re.split(r"(?m)(?=^diff --git )", text)
    found = []
    for piece in pieces:
        if not piece.startswith("diff --git "):
            continue
        first = piece.splitlines()[0]
        match = re.search(r" b/(.+)$", first)
        path = match.group(1).strip() if match else ""
        found.append((path, piece if piece.endswith("\n") or text.endswith(piece) else piece))
    return found


def is_generated_artifact(rel):
    """Untracked build output, caches, bytecode, and *.so under build/."""
    text = (rel or "").replace("\\", "/").strip("/")
    if not text:
        return False
    parts = text.split("/")
    for part in parts:
        if part in _GENERATED_DIRS or part.endswith(".egg-info"):
            return True
    if text.endswith(".pyc"):
        return True
    if text.endswith(".so") and "build" in parts:
        return True
    return False


def _git(repo, args, timeout=60):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _own_toplevel(worktree):
    try:
        proc = _git(worktree, ["rev-parse", "--show-toplevel"])
    except (OSError, subprocess.TimeoutExpired):
        return False
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return False
    try:
        return Path(proc.stdout.strip()).resolve() == Path(worktree).resolve()
    except OSError:
        return False


def tracked_at_base(worktree):
    """Paths tracked in this worktree. A directory that is not its own repo yields nothing."""
    if not _own_toplevel(worktree):
        return set()
    try:
        proc = _git(worktree, ["ls-files", "-z"])
    except (OSError, subprocess.TimeoutExpired):
        return set()
    found = set()
    for part in (proc.stdout or "").split("\0"):
        rel = part.strip().replace("\\", "/")
        if rel:
            found.add(rel)
    return found


def partition_untracked_generated(worktree, paths, tracked=None):
    """Return (kept, excluded). Tracked-at-base paths stay even if they look generated."""
    if tracked is None:
        tracked = tracked_at_base(worktree)
    kept = []
    excluded = []
    for rel in paths or []:
        norm = (rel or "").replace("\\", "/")
        if norm and norm not in tracked and is_generated_artifact(norm):
            excluded.append(norm)
        else:
            kept.append(rel)
    return kept, excluded


def excluded_generated_receipt(paths):
    names = list(paths or [])
    return {"count": len(names), "paths": names[:20]}


def head_blob(worktree, rel):
    """Text at HEAD, None if the path is new, '' when this dir is not its own repo."""
    if not _own_toplevel(worktree):
        return ""
    try:
        proc = _git(worktree, ["show", "HEAD:%s" % rel])
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode != 0:
        return None
    return proc.stdout


def _meaningful_ignore(text):
    found = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        found.append(stripped)
    return found


def _ignore_match(pattern, rel):
    pat = (pattern or "").strip()
    if not pat or pat.startswith("#"):
        return False
    anchored = pat.startswith("/")
    if anchored:
        pat = pat[1:]
    directory = pat.endswith("/")
    if directory:
        pat = pat[:-1]
    rel = (rel or "").replace("\\", "/")
    parts = [part for part in rel.split("/") if part]
    pat_parts = [part for part in pat.split("/") if part]
    if directory:
        if anchored:
            return parts[: len(pat_parts)] == pat_parts
        for index in range(len(parts)):
            if parts[index : index + len(pat_parts)] == pat_parts:
                return True
        return False
    from fnmatch import fnmatch

    if anchored:
        return fnmatch(rel, pat)
    if fnmatch(rel, pat) or fnmatch(parts[-1] if parts else "", pat):
        return True
    for index in range(len(parts)):
        if fnmatch("/".join(parts[index:]), pat):
            return True
    return False


def _generated_pattern(pattern):
    token = pattern.strip().strip("/")
    name = token.split("/")[-1]
    if name in _GENERATED_DIRS or name.endswith(".egg-info"):
        return True
    if name in {"*.pyc", "*.egg-info"} or token.endswith(".pyc"):
        return True
    if name in {"*.so", "*.so"} and "build" in token.split("/"):
        return True
    return False


def _ignore_addition_allowed(pattern, tracked):
    if pattern.startswith("!"):
        return False
    if pattern.strip() in _DANGEROUS_PATTERNS:
        return False
    for probe in _TEST_PROBES:
        if _ignore_match(pattern, probe):
            return False
    for path in tracked or ():
        if _ignore_match(pattern, path):
            return False
    bare = pattern.strip().lstrip("/")
    if bare == "tests" or bare.startswith("tests/") or bare.startswith("tests\\"):
        return False
    if _generated_pattern(pattern):
        return True
    return True


def gitignore_change_allowed(old, new, tracked):
    old_lines = _meaningful_ignore(old or "")
    new_lines = _meaningful_ignore(new or "")
    remaining = list(new_lines)
    for line in old_lines:
        if line not in remaining:
            return False
        remaining.remove(line)
    for line in remaining:
        if not _ignore_addition_allowed(line, tracked):
            return False
    return True


def _toml_tables(text):
    tables = {}
    current = None
    body = []

    def flush():
        nonlocal current, body
        if current is None:
            return
        tables[current] = "\n".join(body).strip()
        current = None
        body = []

    for line in (text or "").splitlines():
        if line.strip().startswith("[["):
            if current is not None:
                body.append(line)
            continue
        match = _TABLE_RE.match(line)
        if match:
            flush()
            current = match.group(1).strip()
            body = []
            continue
        if current is not None:
            body.append(line)
    flush()
    return tables


def _protected_table(name):
    low = (name or "").strip().lower()
    for prefix in (
        "tool.pytest",
        "tool.unittest",
        "tool.coverage",
        "tool.tox",
        "tool.hatch.envs",
    ):
        if low == prefix or low.startswith(prefix + "."):
            return True
    return False


def _test_dep_keys(body):
    found = {}
    for line in (body or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().strip("\"'")
        if key == "test" or key.startswith("test"):
            found[key] = value.strip()
    return found


def pyproject_change_allowed(old, new):
    old_tables = _toml_tables(old or "")
    new_tables = _toml_tables(new or "")
    for name in set(old_tables) | set(new_tables):
        low = name.lower()
        if low == "project.optional-dependencies" or low.startswith("project.optional-dependencies."):
            old_keys = _test_dep_keys(old_tables[name]) if name in old_tables else None
            new_keys = _test_dep_keys(new_tables[name]) if name in new_tables else None
            if name not in old_tables and new_keys:
                return False
            if name not in new_tables and old_keys:
                return False
            if (old_keys or {}) != (new_keys or {}):
                return False
            continue
        if _protected_table(name) and old_tables.get(name) != new_tables.get(name):
            return False
    return True


def gate_edit_allowed(worktree, rel):
    """True when a .gitignore or pyproject.toml edit is outside the gate guard.

    conftest, pytest.ini, tox.ini, setup.cfg, sitecustomize, usercustomize,
    and .gitattributes stay protected. Other paths are not decided here.
    """
    name = Path(str(rel).replace("\\", "/")).name
    if name in _FULLY_PROTECTED:
        return False
    if name not in {".gitignore", "pyproject.toml"}:
        return False
    try:
        new = (Path(worktree) / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    old = head_blob(worktree, rel)
    if old is None:
        old = ""
    if name == ".gitignore":
        return gitignore_change_allowed(old, new, tracked_at_base(worktree))
    return pyproject_change_allowed(old, new)


def sigint_grace_seconds(default=20.0):
    raw = os.environ.get("DOLIOS_BUILD_SIGINT_GRACE", "").strip()
    if not raw:
        return float(default)
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(default)


def _signal_group(pgid, sig):
    if not pgid or pgid <= 0 or pgid == os.getpgrp():
        return
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _proc_stat_fields(pid):
    """Fields after comm in /proc/pid/stat. None when the proc entry is gone."""
    try:
        raw = Path("/proc/%s/stat" % pid).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    end = raw.rfind(")")
    if end < 0:
        return None
    return raw[end + 2 :].split()


def _group_alive(pgid):
    """True when some member of the group is still running.

    signal 0 succeeds for a zombie the parent has not reaped yet. A leader
    that already exited must not hold the SIGINT grace open.
    """
    if not pgid or pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    fields = _proc_stat_fields(pgid)
    if not fields:
        return False
    if fields[0] not in {"Z", "X"}:
        return True
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return True
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) == int(pgid):
            continue
        member = _proc_stat_fields(entry.name)
        if not member or len(member) < 3 or member[0] in {"Z", "X"}:
            continue
        try:
            member_pgrp = int(member[2])
        except ValueError:
            continue
        if member_pgrp == int(pgid):
            return True
    return False


def _wait_group(pgid, seconds):
    deadline = time.monotonic() + max(0.0, float(seconds))
    while time.monotonic() < deadline:
        if not _group_alive(pgid):
            return True
        time.sleep(0.05)
    return not _group_alive(pgid)


def stop_group_for_timeout(pgid, kill_grace=2.0):
    """SIGINT, wait for a flush, then SIGTERM, then SIGKILL.

    The grace is DOLIOS_BUILD_SIGINT_GRACE seconds (default 20). A process that
    exits on SIGINT does not wait out the grace.
    """
    if not pgid or pgid <= 0 or pgid == os.getpgrp():
        return
    if not _group_alive(pgid):
        return
    _signal_group(pgid, signal.SIGINT)
    if _wait_group(pgid, sigint_grace_seconds()):
        return
    _signal_group(pgid, signal.SIGTERM)
    if _wait_group(pgid, kill_grace):
        return
    _signal_group(pgid, signal.SIGKILL)


def _token(usage, *names):
    for name in names:
        if name in usage and usage.get(name) is not None:
            try:
                return int(usage.get(name) or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def _price_tokens(usage, prices, model):
    row = _price_row(prices, _strip_build(usage.get("model") or usage.get("primaryModelId") or model))
    incoming = _token(usage, "inputTokens", "input_tokens", "promptTokens", "prompt_tokens")
    outgoing = _token(usage, "outputTokens", "output_tokens", "completionTokens")
    cached = _token(usage, "cachedInputTokens", "cached_input_tokens", "cachedTokens", "cached_tokens")
    if cached > incoming:
        cached = incoming
    uncached = incoming - cached
    usd = (
        uncached * float(row.get("in") or 0)
        + cached * float(row.get("cached_in") if row.get("cached_in") is not None else row.get("in") or 0)
        + outgoing * float(row.get("out") or 0)
    ) / 1_000_000
    return usd, incoming, outgoing


def _session_record_from_usage(data, prices, phase):
    session = data.get("session") if isinstance(data, dict) else None
    if not isinstance(session, dict):
        return None
    incoming = _token(session, "inputTokens", "input_tokens", "promptTokens")
    outgoing = _token(session, "outputTokens", "output_tokens")
    ticks = session.get("costUsdTicks")
    if ticks is not None:
        try:
            usd = float(ticks) / 1e10
        except (TypeError, ValueError):
            usd = 0.0
        return {
            "usd": usd,
            "input_tokens": incoming,
            "output_tokens": outgoing,
            "estimated": False,
            "source": "usage.json",
            "phase": phase,
            "model": str(session.get("primaryModelId") or ""),
        }
    usd, incoming, outgoing = _price_tokens(session, prices, "grok-4.7")
    return {
        "usd": usd,
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "estimated": True,
        "source": "usage.json",
        "phase": phase,
        "model": str(session.get("primaryModelId") or ""),
    }


def _last_updates_usage(path):
    last = None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("usage"), dict):
            last = obj["usage"]
    return last


def session_roots_for(worktree):
    quoted = urllib.parse.quote(str(Path(worktree).resolve()), safe="")
    roots = []
    grok_home = os.environ.get("GROK_HOME", "").strip()
    if grok_home:
        roots.append(Path(grok_home) / "sessions" / quoted)
    home = os.environ.get("HOME", "").strip()
    if home:
        roots.append(Path(home) / ".grok" / "sessions" / quoted)
    unique = []
    seen = set()
    for root in roots:
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def collect_call_usage(worktree, started, phase, prices, seen_ids=None):
    """Sessions for this worktree touched at or after the call started.

    Reads usage.json and, if that file is missing, the last usage object in
    updates.jsonl. Does not open auth.json or chat history.
    """
    if worktree is None:
        return []
    rows = []
    skew = float(started) - 1.0
    for root in session_roots_for(worktree):
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            try:
                mtime = child.stat().st_mtime
            except OSError:
                continue
            usage_path = child / "usage.json"
            updates_path = child / "updates.jsonl"
            touched = mtime >= skew
            if usage_path.is_file():
                try:
                    touched = touched or usage_path.stat().st_mtime >= skew
                except OSError:
                    pass
            elif updates_path.is_file():
                try:
                    touched = touched or updates_path.stat().st_mtime >= skew
                except OSError:
                    pass
            if not touched:
                continue
            ident = child.name
            if seen_ids is not None and ident in seen_ids:
                continue
            record = None
            if usage_path.is_file():
                try:
                    data = json.loads(usage_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    data = None
                if isinstance(data, dict):
                    record = _session_record_from_usage(data, prices, phase)
            if record is None and updates_path.is_file():
                usage = _last_updates_usage(updates_path)
                if isinstance(usage, dict):
                    usd, incoming, outgoing = _price_tokens(usage, prices, "grok-4.7")
                    record = {
                        "usd": usd,
                        "input_tokens": incoming,
                        "output_tokens": outgoing,
                        "estimated": True,
                        "source": "updates.jsonl",
                        "phase": phase,
                        "model": str(usage.get("model") or usage.get("primaryModelId") or ""),
                    }
            if record is None:
                continue
            record["id"] = ident
            if seen_ids is not None:
                seen_ids.add(ident)
            rows.append(record)
    return rows


def usage_receipt(rows):
    sessions = []
    usd = 0.0
    incoming = 0
    outgoing = 0
    for row in rows or []:
        usd += float(row.get("usd") or 0)
        incoming += int(row.get("input_tokens") or 0)
        outgoing += int(row.get("output_tokens") or 0)
        sessions.append(
            {
                "id": row.get("id"),
                "phase": row.get("phase"),
                "usd": row.get("usd"),
                "estimated": bool(row.get("estimated")),
                "source": row.get("source"),
            }
        )
    return {
        "usd": usd,
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "sessions": sessions,
    }


def format_spend_line(rows):
    payload = usage_receipt(rows)
    estimated = sum(1 for row in rows or [] if row.get("estimated"))
    return "spend $%.2f (%d sessions, %d estimated)" % (
        payload["usd"],
        len(payload["sessions"]),
        estimated,
    )


def changed_symbols(diff_text):
    """def/class names touched by the diff, in first-seen order."""
    found = []
    seen = set()
    for raw in (diff_text or "").splitlines():
        if not raw or raw[:1] not in "+- ":
            continue
        if raw.startswith(("+++", "---")):
            continue
        match = _DEF_LINE.match(raw[1:].strip())
        if not match:
            continue
        name = match.group(1)
        if name in seen:
            continue
        seen.add(name)
        found.append(name)
        if len(found) >= 15:
            break
    return found


def _tool_bin(env_name, program, fallbacks):
    """A set env var is the only candidate, even when the file is missing."""
    if env_name in os.environ:
        raw = os.environ[env_name].strip()
        if not raw:
            return None
        path = Path(raw)
        if path.is_file() and os.access(path, os.X_OK):
            return path
        return None
    found = shutil.which(program)
    if found:
        return Path(found)
    for path in fallbacks:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def _run_tool(argv, cwd, timeout=12):
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return proc.returncode, proc.stdout or ""


def _usable_tool_text(text):
    body = (text or "").strip()
    if not body:
        return ""
    if body.startswith("{") and '"error"' in body[:400]:
        return ""
    return body


def _cm_project(worktree, stdout):
    start = (stdout or "").find("{")
    if start < 0:
        return None
    try:
        data = json.loads(stdout[start:])
    except json.JSONDecodeError:
        return None
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, list):
        return None
    wanted = {str(Path(worktree).resolve())}
    try:
        top = _git(worktree, ["rev-parse", "--show-toplevel"])
    except (OSError, subprocess.TimeoutExpired):
        top = None
    if top is not None and top.returncode == 0 and (top.stdout or "").strip():
        try:
            wanted.add(str(Path(top.stdout.strip()).resolve()))
        except OSError:
            pass
    for proj in projects:
        if not isinstance(proj, dict):
            continue
        name = str(proj.get("name") or "").strip()
        root = str(proj.get("root_path") or "").strip()
        if not name or not root:
            continue
        try:
            if str(Path(root).resolve()) in wanted:
                return name
        except OSError:
            continue
    return None


def _cm_map(worktree, symbols):
    if not symbols:
        return ""
    home = os.environ.get("HOME") or str(Path.home())
    cache_root = os.environ.get("DOLIOS_TOOL_CACHE") or str(Path(home) / ".cache" / "dolios")
    binary = _tool_bin(
        "DOLIOS_CODEBASE_MEMORY",
        "codebase-memory-mcp",
        [
            Path(cache_root) / "bin" / "codebase-memory-mcp",
            Path.home() / ".local/bin/codebase-memory-mcp",
        ],
    )
    if binary is None:
        return ""
    code, out = _run_tool([str(binary), "cli", "list_projects"], worktree)
    if code != 0:
        return ""
    project = _cm_project(worktree, out)
    if not project:
        return ""
    chunks = []
    for name in symbols:
        code, traced = _run_tool(
            [
                str(binary),
                "cli",
                "trace_path",
                "--function-name",
                name,
                "--project",
                project,
                "--direction",
                "both",
            ],
            worktree,
        )
        usable = _usable_tool_text(traced)
        if code != 0 or not usable:
            continue
        chunks.append(usable)
    return "\n".join(chunks)


def _tsa_map(worktree, paths):
    binary = _tool_bin(
        "DOLIOS_TSA_BIN",
        "tree-sitter-analyzer",
        [dolios_tmp() / "tree-sitter-analyzer/.venv/bin/tree-sitter-analyzer"],
    )
    if binary is None:
        return ""
    argv = [str(binary), "--change-impact", "--format", "json", "--change-impact-no-tests"]
    for path in (paths or [])[:20]:
        argv.extend(["--change-impact-scope", path])
    code, out = _run_tool(argv, worktree, timeout=20)
    if code != 0:
        return ""
    return _usable_tool_text(out)


def _git_grep_map(worktree, symbols):
    if not symbols:
        return "no changed symbols"
    lines = []
    for name in symbols:
        try:
            proc = _git(worktree, ["grep", "-n", "-I", "-F", "--untracked", "-e", name])
        except (OSError, subprocess.TimeoutExpired):
            continue
        text = (proc.stdout or "").strip()
        if not text:
            continue
        lines.append("symbol %s" % name)
        lines.extend(text.splitlines()[:8])
    if not lines:
        return "no changed symbols"
    return "\n".join(lines)


def _bound_text(text, cap=TAIL_CAP):
    if len(text) <= cap:
        return text
    return text[:cap] + "\n...[impact truncated]\n"


def change_impact_map(worktree, diff_text, paths):
    """Callers and callees for one review. Never raises.

    Prefer codebase-memory-mcp, then Tree-sitter Analyzer --change-impact,
    then git grep of changed symbol names. A missing tool is not a failure.
    """
    try:
        symbols = changed_symbols(diff_text)
        mapped = _cm_map(worktree, symbols)
        if mapped:
            return _bound_text(mapped), "codebase-memory-mcp"
        mapped = _tsa_map(worktree, paths)
        if mapped:
            return _bound_text(mapped), "tree-sitter-analyzer"
        return _bound_text(_git_grep_map(worktree, symbols)), "git-grep"
    except Exception:
        return "no changed symbols", "git-grep"
