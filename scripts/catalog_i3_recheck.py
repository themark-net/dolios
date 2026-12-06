#!/usr/bin/env python3
"""Weekly I3 recheck. Probes are read-only. Demote only on a second definite failure.

Reads data/i3-health-checks.json. Writes the report under the loop state
dir ($PFY_LOOP_STATE / --state), at i3-recheck.json. The tick copies that
file to data/i3-recheck.json. The week id is the America/Los_Angeles ISO
week. When nothing is due and that file already names the week, the run
prints "skipped week" and does not write. PFY_I3_RECHECK_FORCE=1 or
--force runs the full scan anyway.

A passing tool is due once per week. A flagged or demoted tool is due at
most once per 24 hours. The first definite failure flags `failing 1/2` and
leaves the card at I3. The second consecutive definite failure demotes
I3 to I2, sets recheck_failed, and records demoted_by_recheck. A pass
resets the count and the last counted strike, and re-promotes only a card
this recheck demoted. `--force` or `PFY_I3_RECHECK_FORCE=1` still probes,
but a failure within 24 hours of the last counted strike is
`failing (forced, not counted)` and does not add a strike. A
dependency outage (cage down, container not running, timeout, docker CLI
error, lock held, cage check off) flags and does not count as a strike.

Every argv is checked against an allowlist at registry load, before it
runs. python3 or python may run only scripts/i3_probes.py or
bootstrap/grok-cli/scripts/verify_skills.py. docker may inspect, ps, or
version. docker exec is allowed only when the container matches
agent-cage-[a-z0-9-]+ and the command is exactly one read-only shape:
command -v BIN, BIN --version, BIN -V, test -e/-f/-d PATH, cat PATH, or
ls with read-only flags. No -u/--user, -e/--env, -w/--workdir, -i/-t, or
--privileged, in any spelling. Anything else is `flag` /
`refused: non-read-only command` and is not executed. A row
whose probe touches docker is a cage row even when the registry says
cage false. PFY_CAGE_CHECK=0 flags those rows `cage check off` and does
not call docker. A row with no command does not demote.

Prints one tab-separated line per checked card: working, flag, or demote,
then the slug and the reason. A re-promoted card also prints promote.
The last line is summary with working, flagged, demoted, outage, and total
counts for this run. When definite failures reach max(MASS_MIN, ceil(MASS_FRACTION
of the I3 rows whose argv ran)), or at least MASS_MIN rows share one failure
class, the run is an environment outage: every definite failure is flagged
`mass failure (N/M, class X): treated as environment outage`, with no strike
and no demote. MASS_MIN is 5 and MASS_FRACTION is 1/3. Exit 0 after a report.
Exit 2 on a bad argument.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.cage_health import env_off, row_is_cage  # noqa: E402
from scripts.catalog_apply_verdict import receipt_problem  # noqa: E402
from scripts.promotion_rules import append_ledger, ledger_entry, load_rules  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")
BACKOFF_S = 24 * 3600
STRIKE_LIMIT = 2
# A run whose definite failures are this common is an environment outage.
MASS_MIN = 5
MASS_FRACTION = 1 / 3
_DEFINITE_LABELS = ("binary missing", "file missing", "wrong version", "mismatch", "not json")
_CONTAINER_RE = re.compile(r"^agent-cage-[a-z0-9-]+$")
_BIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,64}$")
_ABS_PATH_RE = re.compile(r"^/(?:usr|bin|sbin|opt|app|home|var)(?:/[A-Za-z0-9._+-]+)+$")
_LS_SHORT_RE = re.compile(r"^-[1aAFhl]+$")
_LS_LONG = frozenset({"--all", "--almost-all", "--human-readable", "--classify"})
_SHELL_META_RE = re.compile(r"[;&|<>`$\\*?!'\"()\n]")
_EXEC_DENY = frozenset({
    "sh", "bash", "zsh", "dash", "env", "eval",
    "rm", "touch", "tee", "mv", "cp", "ln", "chmod", "chown", "dd",
    "pip", "pip3", "apt", "apt-get", "npm", "curl", "wget",
    "python", "python3", "sudo", "make",
})
KNOWN_TOP = {"version", "timeout_s", "checks"}
KNOWN_ENTRY = {"argv", "cage", "timeout_s", "none"}
PY_SCRIPTS = {
    "scripts/i3_probes.py",
    "bootstrap/grok-cli/scripts/verify_skills.py",
}
MUTATING = {
    "make", "compose", "cp", "pip", "pip3", "install", "sudo",
    "up", "start", "stop", "restart", "rm", "build", "pull", "push",
}
MODEL_SLUGS = {"litellm", "ollama", "llama-cpp-ngram-mod"}
REFUSED = "refused: non-read-only command"


def week_id(now: datetime | None = None) -> str:
    return _as_pt(now).strftime("%G-W%V")


def _as_pt(now: datetime | None) -> datetime:
    current = now or datetime.now(PT)
    if current.tzinfo is None:
        current = current.replace(tzinfo=PT)
    else:
        current = current.astimezone(PT)
    return current


def _stamp(now: datetime | None) -> str:
    return _as_pt(now).strftime("%Y-%m-%dT%H:%M:%S%z")


def _parse_stamp(text: object) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
    return parsed.astimezone(PT)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _pid_alive(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        first = path.read_text(encoding="utf-8").split()
    except OSError:
        return False
    if not first or not first[0].isdigit():
        return False
    return Path(f"/proc/{first[0]}").is_dir()


def _lane_busy(state: Path | None, slug: str) -> bool:
    if state is None:
        return False
    return _pid_alive(state / "eval" / f"{slug}.pid") or _pid_alive(state / "integrate" / f"{slug}.pid")


def _shell_meta(part: str) -> bool:
    """True for whitespace, '..', or a shell metacharacter."""
    if any(ch.isspace() for ch in part) or ".." in part:
        return True
    return _SHELL_META_RE.search(part) is not None


def _docker_option_forbidden(part: str) -> bool:
    """True for -u/--user, -e/--env, -w/--workdir, -i/-t, --privileged, including combined shorts."""
    low = part.lower()
    if low in {
        "-u", "--user", "--privileged", "-e", "--env", "--env-file",
        "-w", "--workdir", "-i", "-t", "-it", "-ti",
    }:
        return True
    if low.startswith((
        "--user=", "--env=", "--env-file=", "--workdir=", "--privileged",
        "-u=", "-w=", "-e=",
    )):
        return True
    if low.startswith("-") and not low.startswith("--"):
        flags = low[1:].split("=", 1)[0]
        if any(ch in flags for ch in "ueitw"):
            return True
    return False


def _bin_ok(token: str) -> bool:
    if token.lower() in _EXEC_DENY or _shell_meta(token):
        return False
    if "/" in token:
        return _path_ok(token)
    return _BIN_RE.fullmatch(token) is not None


def _path_ok(token: str) -> bool:
    if _shell_meta(token):
        return False
    return _ABS_PATH_RE.fullmatch(token) is not None


def _ls_ok(cmd: list[str]) -> bool:
    if not cmd or cmd[0] != "ls":
        return False
    for part in cmd[1:]:
        if part.startswith("-"):
            if _LS_SHORT_RE.fullmatch(part) is None and part not in _LS_LONG:
                return False
        elif not _path_ok(part):
            return False
    return True


def _exec_cmd_ok(cmd: list[str]) -> bool:
    """True when cmd is one explicit read-only argv shape. Default deny."""
    if not cmd or any(_shell_meta(part) for part in cmd):
        return False
    if len(cmd) == 3 and cmd[0] == "command" and cmd[1] == "-v" and _bin_ok(cmd[2]):
        return True
    if len(cmd) == 2 and cmd[1] in {"--version", "-V"} and _bin_ok(cmd[0]):
        return True
    if len(cmd) == 3 and cmd[0] == "test" and cmd[1] in {"-e", "-f", "-d"} and _path_ok(cmd[2]):
        return True
    if len(cmd) == 2 and cmd[0] == "cat" and _path_ok(cmd[1]):
        return True
    return _ls_ok(cmd)


def _docker_refusal(argv: list[str]) -> str | None:
    if len(argv) < 2 or any(_shell_meta(part) for part in argv[1:]):
        return REFUSED
    sub = argv[1].lower()
    if sub in {"inspect", "ps", "version"}:
        if any(_docker_option_forbidden(part) for part in argv[2:]):
            return REFUSED
        return None
    if sub != "exec":
        return REFUSED
    rest = argv[2:]
    # No docker flags before the container. -u, -uroot, --user=root, -e, -it, -w all start with '-'.
    if len(rest) < 2 or rest[0].startswith("-") or _docker_option_forbidden(rest[0]):
        return REFUSED
    if _CONTAINER_RE.fullmatch(rest[0]) is None:
        return REFUSED
    if not _exec_cmd_ok(rest[1:]):
        return REFUSED
    return None


def command_refusal(argv: object) -> str | None:
    """None when argv is a read-only allowlisted command."""
    if not isinstance(argv, list) or not argv or not all(isinstance(part, str) and part for part in argv):
        return REFUSED
    base = Path(argv[0]).name
    if base in {"make", "sudo", "pip", "pip3", "bash", "sh", "dash", "zsh"}:
        return REFUSED
    lowered = [part.lower() for part in argv]
    if base in {"python3", "python"}:
        if len(argv) < 2:
            return REFUSED
        script = argv[1].replace("\\", "/")
        if script not in PY_SCRIPTS or _shell_meta(script):
            return REFUSED
        for part in lowered[2:]:
            if (
                part in MUTATING
                or part in {"-c", "--user", "-u"}
                or part.startswith("--user=")
                or part.startswith("-u")
                or _shell_meta(part)
            ):
                return REFUSED
        return None
    if base == "docker":
        return _docker_refusal(argv)
    if base == "systemctl":
        if "--user" not in argv:
            return REFUSED
        if not any(part in {"is-active", "is-enabled"} for part in argv):
            return REFUSED
        if any(part in MUTATING or part in {"enable", "disable", "mask"} or _shell_meta(part) for part in argv):
            return REFUSED
        return None
    return REFUSED


def _load_registry(root: Path) -> tuple[dict, int, str | None, dict[str, str]]:
    """Return checks, timeout, top-level refusal, and per-slug command refusals.

    Every argv is checked here, before any probe runs.
    """
    path = root / "data" / "i3-health-checks.json"
    data = _read_json(path) or {}
    if not isinstance(data, dict):
        return {}, 20, "refused: unknown registry key", {}
    extra = sorted(str(key) for key in data if str(key) not in KNOWN_TOP)
    top = ("refused: unknown registry key " + ",".join(extra)) if extra else None
    checks = data.get("checks") if isinstance(data.get("checks"), dict) else {}
    timeout = data.get("timeout_s") if isinstance(data.get("timeout_s"), int) else 20
    refused: dict[str, str] = {}
    if isinstance(checks, dict):
        for slug, raw in checks.items():
            argv = raw.get("argv") if isinstance(raw, dict) else None
            if isinstance(argv, list):
                reason = command_refusal(argv)
                if reason:
                    refused[str(slug)] = reason
    return checks, timeout, top, refused


def _unknown_entry(raw: object) -> str | None:
    if not isinstance(raw, dict):
        return None
    extra = sorted(
        str(key) for key in raw
        if str(key) not in KNOWN_ENTRY and not str(key).startswith("_")
    )
    if not extra:
        return None
    return "refused: unknown registry key " + ",".join(extra)


def _entry(checks: dict, slug: str) -> tuple[list[str] | None, bool, int | None, str | None]:
    """Return (argv or None, cage flag, timeout, no-probe reason)."""
    raw = checks.get(slug, "none")
    if isinstance(raw, dict):
        argv = raw.get("argv")
        cage = raw.get("cage") is True
        timeout = raw.get("timeout_s") if isinstance(raw.get("timeout_s"), int) else None
        if isinstance(argv, list) and argv and all(isinstance(part, str) and part for part in argv):
            return argv, cage, timeout, None
        text = raw.get("none")
        if isinstance(text, str) and text.strip():
            return None, cage, timeout, text.strip()
        return None, cage, timeout, "no probe: no command registered"
    if isinstance(raw, str) and raw.strip() and raw != "none":
        return None, False, None, raw.strip()
    return None, False, None, "no probe: no command registered"


def _cage_reason(root: Path, state: Path | None) -> str:
    script = Path(__file__).resolve().parent / "cage_health.py"
    if not script.is_file():
        return "cage_health.py missing"
    cmd = [sys.executable, str(script), "--root", str(root)]
    if state is not None:
        cmd.extend(["--state", str(state)])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"cage health failed: {exc}"
    text = (result.stdout or "").strip() or (result.stderr or "").strip() or "cage health failed"
    if result.returncode not in (0, 1) or not text:
        return "cage health failed"
    if result.returncode == 0 and text == "ok":
        return "ok"
    return text


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.communicate(timeout=1)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.communicate(timeout=1)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass


def _run_argv(argv: list[str], root: Path, timeout: int, env: dict | None = None) -> tuple[int, str]:
    """Run argv in its own session. On timeout, kill the whole process group."""
    try:
        proc = subprocess.Popen(
            argv,
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            env=env,
        )
    except OSError as exc:
        return 127, f"binary missing: {exc}"
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        return 124, "timeout"
    text = (err or out or "").strip()
    if len(text) > 240:
        text = text[-240:]
    if proc.returncode == 0:
        return 0, text or "pass"
    return proc.returncode or 1, text or f"exit {proc.returncode}"


def _failure_class(code: int, detail: str) -> str:
    """pass, definite, or outage. Unknown failures are outages so they cannot demote."""
    if code == 0:
        return "pass"
    text = (detail or "").lower()
    definite = ("binary missing", "file missing", "mismatch", "wrong version", "not json")
    if any(bit in text for bit in definite):
        return "definite"
    outage = (
        "timeout", "docker-cli", "not running", "unreachable", "lock held",
        "cage check off", "cage-down", "refused:", "http ",
    )
    if code == 124 or any(bit in text for bit in outage):
        return "outage"
    if "missing" in text:
        return "definite"
    return "outage"


def _lock_held() -> bool:
    """True when PFY_MODEL_LOCK is set and another process holds it.

    Does not create the lock and does not call flock in a blocking way.
    Unset means the recheck does not look at the lock.
    """
    import fcntl

    path = os.environ.get("PFY_MODEL_LOCK", "").strip()
    if not path:
        return False
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _probe_env(state: Path | None) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if state is None:
        return env
    scratch = state / "probe-scratch"
    try:
        scratch.mkdir(parents=True, exist_ok=True)
    except OSError:
        return env
    env["PFY_LOOP_STATE"] = str(state)
    env["TMPDIR"] = str(scratch)
    return env


def _today() -> str:
    return datetime.now(PT).strftime("%Y-%m-%d")


def _record(card: dict, root: Path, old: object, target: str, result: str, detail: str) -> None:
    rules = load_rules(root)
    ok = result == "promote"
    entry = ledger_entry(
        rules, "stage", old, target, result,
        [("i3-recheck", ok, detail)], _today(), "",
    )
    append_ledger(card, entry)


def _cards(root: Path) -> list[Path]:
    stages = root / "data" / "stages"
    if not stages.is_dir():
        return []
    return sorted(path for path in stages.glob("*.json") if path.is_file() and not path.name.startswith("_"))


def _kind(card: dict) -> str:
    stage = card.get("integration_stage")
    failed = card.get("recheck_failed")
    if stage == "I3":
        return "i3"
    if stage == "I2" and isinstance(failed, str) and failed:
        return "recover"
    return ""


def _definite_label(detail: str) -> str:
    text = (detail or "").lower()
    for label in _DEFINITE_LABELS:
        if label in text:
            return label
    if "missing" in text:
        return "missing"
    return "definite"


def _mass_reason(rows: list[dict], checked_i3: int) -> str | None:
    """Reason when this run's definite failures are an environment outage."""
    count = len(rows)
    if count == 0:
        return None
    classes: dict[str, int] = {}
    for row in rows:
        label = str(row.get("label") or "definite")
        classes[label] = classes.get(label, 0) + 1
    limit = max(MASS_MIN, math.ceil(checked_i3 * MASS_FRACTION))
    same = [label for label, seen in classes.items() if seen >= MASS_MIN]
    if count < limit and not same:
        return None
    if same:
        klass = sorted(same, key=lambda label: (-classes[label], label))[0]
    else:
        klass = "mixed"
    return f"mass failure ({count}/{checked_i3}, class {klass}): treated as environment outage"


def _summary(results: list[dict], outage: int = 0) -> str:
    working = sum(1 for row in results if row["status"] == "working")
    flagged = sum(1 for row in results if row["status"] == "flagged")
    demoted = sum(1 for row in results if row["status"] == "demoted")
    return (
        f"summary\tworking={working} flagged={flagged} "
        f"demoted={demoted} outage={outage} total={len(results)}"
    )


def _prior(root: Path, state: Path | None) -> dict:
    if state is not None:
        path = state / "i3-recheck.json"
        data = _read_json(path) if path.is_file() else None
        if data:
            return data
    fallback = root / "data" / "i3-recheck.json"
    if fallback.is_file():
        data = _read_json(fallback)
        if data:
            return data
    return {}


def _is_due(record: dict, week: str, now: datetime) -> bool:
    if not record:
        return True
    status = record.get("status")
    last = _parse_stamp(record.get("last_checked"))
    current = _as_pt(now)
    if status in {"flagged", "demoted"}:
        if last is None:
            return True
        return (current - last).total_seconds() >= BACKOFF_S
    if status in {"working", "skipped"} and record.get("checked_week") == week:
        return False
    return True


def _remember(slug_state: dict, slug: str, record: dict) -> None:
    slug_state[slug] = record


def recheck(root: Path, state: Path | None, force: bool, now: datetime | None = None) -> list[str]:
    """Run one recheck. Return lines for the loop log. Writes the state report."""
    if env_off("PFY_I3_RECHECK"):
        return ["opt-out"]
    current = _as_pt(now)
    week = week_id(current)
    prior = _prior(root, state)
    prior_slugs = prior.get("slugs") if isinstance(prior.get("slugs"), dict) else {}
    if not prior_slugs and isinstance(prior.get("results"), list):
        for row in prior["results"]:
            if isinstance(row, dict) and isinstance(row.get("slug"), str):
                prior_slugs[row["slug"]] = {
                    "failures": 0,
                    "status": row.get("status") or "working",
                    "checked_week": prior.get("week"),
                    "demoted_by_recheck": False,
                }
    selected: list[tuple[Path, dict]] = []
    for path in _cards(root):
        card = _read_json(path)
        if card is None or not _kind(card):
            continue
        selected.append((path, card))
    due: list[tuple[Path, dict]] = []
    for path, card in selected:
        record = prior_slugs.get(path.stem)
        record = record if isinstance(record, dict) else {}
        if force or _is_due(record, week, current):
            due.append((path, card))
    if not force and not due and prior.get("week") == week:
        return ["skipped week"]
    checks, default_timeout, top_refusal, refused_argv = _load_registry(root)
    lines: list[str] = []
    results: list[dict] = []
    slug_state = {key: dict(value) for key, value in prior_slugs.items() if isinstance(value, dict)}
    cage_slugs = [
        path.stem for path, _card in due
        if row_is_cage(root, path.stem, checks.get(path.stem))
    ]
    cage: str | None = None
    check_off = env_off("PFY_CAGE_CHECK")
    if check_off and cage_slugs:
        cage = "cage check off"
        lines.append("cage: cage check off")
    elif cage_slugs and not check_off:
        cage = _cage_reason(root, state)
        lines.append(f"cage: {cage}")
        if state is not None:
            try:
                state.mkdir(parents=True, exist_ok=True)
                (state / "cage.reason").write_text(cage + "\n", encoding="utf-8")
            except OSError:
                pass
    else:
        lines.append("cage: unchecked")
    env = _probe_env(state)
    lock = _lock_held()
    pending: list[dict] = []
    checked_i3 = 0

    def _count_strike(item: dict) -> None:
        path = item["path"]
        card = item["card"]
        record = item["record"]
        slug = item["slug"]
        stage = item["stage"]
        failed_marker = item["failed_marker"]
        receipt = item["receipt"]
        detail = item["detail"]
        last_strike = _parse_stamp(record.get("last_strike"))
        if (
            force
            and last_strike is not None
            and (current - last_strike).total_seconds() < BACKOFF_S
        ):
            reason = f"failing (forced, not counted): {detail}"
            record["status"] = "flagged"
            record["reason"] = reason
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            record["failures"] = int(record.get("failures") or 0)
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append({"slug": slug, "status": "flagged", "reason": reason, "receipt": receipt})
            lines.append(f"flag\t{slug}\t{reason}")
            return
        failures = int(record.get("failures") or 0) + 1
        shown = min(failures, STRIKE_LIMIT)
        reason = f"failing {shown}/2: {detail}"
        record["failures"] = failures
        record["last_strike"] = _stamp(current)
        record["reason"] = reason
        record["last_checked"] = _stamp(current)
        record["checked_week"] = week
        if failures >= STRIKE_LIMIT and stage == "I3":
            card["integration_stage"] = "I2"
            card["recheck_failed"] = detail
            _record(card, root, "I3", "I2", "demote", reason)
            _write_json(path, card)
            record["status"] = "demoted"
            record["demoted_by_recheck"] = True
            _remember(slug_state, slug, record)
            results.append({"slug": slug, "status": "demoted", "reason": reason, "receipt": receipt})
            lines.append(f"demote\t{slug}\t{reason}")
            return
        if failures >= STRIKE_LIMIT:
            record["status"] = "demoted"
            record["demoted_by_recheck"] = True
            if stage == "I2" and failed_marker != detail:
                card["recheck_failed"] = detail
                _write_json(path, card)
            _remember(slug_state, slug, record)
            results.append({"slug": slug, "status": "demoted", "reason": reason, "receipt": receipt})
            lines.append(f"flag\t{slug}\t{reason}")
            return
        record["status"] = "flagged"
        record["demoted_by_recheck"] = False
        _remember(slug_state, slug, record)
        results.append({"slug": slug, "status": "flagged", "reason": reason, "receipt": receipt})
        lines.append(f"flag\t{slug}\t{reason}")

    for path, card in due:
        slug = path.stem
        stage = card.get("integration_stage")
        failed_marker = card.get("recheck_failed") if isinstance(card.get("recheck_failed"), str) else ""
        record = dict(slug_state.get(slug) or {})
        raw = checks.get(slug, "none")
        cage_flag = row_is_cage(root, slug, raw)

        def flag(reason: str, status: str = "flagged", receipt: dict | None = None) -> None:
            record["status"] = status
            record["reason"] = reason
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            record["failures"] = int(record.get("failures") or 0)
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append({"slug": slug, "status": status, "reason": reason, "receipt": receipt})
            if status == "flagged":
                lines.append(f"flag\t{slug}\t{reason}")

        if _lane_busy(state, slug):
            record["status"] = "skipped"
            record["reason"] = "lane pid alive"
            record["checked_week"] = week
            record.setdefault("failures", int(record.get("failures") or 0))
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append({"slug": slug, "status": "skipped", "reason": "lane pid alive", "receipt": None})
            continue
        if top_refusal:
            flag(top_refusal)
            continue
        unknown = _unknown_entry(raw)
        if unknown:
            flag(unknown)
            continue
        if lock and slug in MODEL_SLUGS:
            flag("lock held")
            continue
        if cage_flag and check_off:
            flag("cage check off")
            continue
        if cage_flag and cage and cage not in {"ok", "unchecked"}:
            flag(f"cage-down: {cage}")
            continue
        argv, _cage_bit, timeout, no_probe = _entry(checks, slug)
        if argv is None:
            flag(no_probe or "no probe: no command registered")
            continue
        refusal = refused_argv.get(slug)
        if refusal:
            flag(refusal)
            continue
        started = _stamp(current)
        code, detail = _run_argv(argv, root, timeout or default_timeout, env)
        if stage == "I3":
            checked_i3 += 1
        finished = _stamp(current)
        receipt = {
            "slug": slug,
            "week": week,
            "command": argv,
            "exit": code,
            "outcome": "pass" if code == 0 else "fail",
            "started": started,
            "finished": finished,
            "detail": detail,
        }
        kind = _failure_class(code, detail)
        if kind == "pass":
            problem = receipt_problem(card, root, slug)
            reason = "working; no main-run receipt" if problem else (detail or "pass")
            record["failures"] = 0
            record.pop("last_strike", None)
            record["demoted_by_recheck"] = False
            record["status"] = "working"
            record["reason"] = reason
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            _remember(slug_state, slug, record)
            if stage == "I2" and failed_marker:
                card["integration_stage"] = "I3"
                card.pop("recheck_failed", None)
                _record(card, root, stage, "I3", "promote", "recheck passed")
                _write_json(path, card)
                lines.append(f"promote\t{slug}")
            elif failed_marker:
                card.pop("recheck_failed", None)
                _write_json(path, card)
            results.append({"slug": slug, "status": "working", "reason": reason, "receipt": receipt})
            lines.append(f"working\t{slug}\t{reason}")
            continue
        if kind != "definite":
            flag(detail or f"exit {code}", receipt=receipt)
            continue
        pending.append({
            "path": path,
            "card": card,
            "record": record,
            "slug": slug,
            "stage": stage,
            "failed_marker": failed_marker,
            "receipt": receipt,
            "detail": detail,
            "label": _definite_label(detail),
        })
    mass = _mass_reason(pending, checked_i3)
    outage_n = 0
    if mass:
        outage_n = len(pending)
        lines.append(f"outage\t{mass}")
        for item in pending:
            record = item["record"]
            slug = item["slug"]
            record["status"] = "flagged"
            record["reason"] = mass
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            record["failures"] = int(record.get("failures") or 0)
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append({
                "slug": slug, "status": "flagged", "reason": mass, "receipt": item["receipt"],
            })
            lines.append(f"flag\t{slug}\t{mass}")
    else:
        for item in pending:
            _count_strike(item)
    by_slug: dict[str, dict] = {}
    if isinstance(prior.get("results"), list):
        for row in prior["results"]:
            if isinstance(row, dict) and isinstance(row.get("slug"), str):
                by_slug[row["slug"]] = row
    for row in results:
        by_slug[row["slug"]] = row
    stored = [by_slug[key] for key in sorted(by_slug)]
    if state is not None:
        try:
            _write_json(state / "i3-recheck.json", {
                "week": week,
                "results": stored,
                "slugs": slug_state,
                "outage": outage_n,
            })
        except OSError as exc:
            lines.append(f"flag\tstate\t{exc}")
    lines.append(_summary(results, outage_n))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Weekly I3 health recheck.")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--state", default="", help="Loop state dir for the report, cage reason, and live pids.")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser()
    state = Path(args.state).expanduser() if args.state else None
    if state is None:
        raw_state = os.environ.get("PFY_LOOP_STATE", "").strip()
        if raw_state:
            state = Path(raw_state).expanduser()
    force = args.force or os.environ.get("PFY_I3_RECHECK_FORCE") == "1"
    try:
        for line in recheck(root, state, force):
            print(line)
    except Exception as exc:  # noqa: BLE001 - the loop must see a named failure
        sys.stderr.write(f"i3 recheck failed: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
