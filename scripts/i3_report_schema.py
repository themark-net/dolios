#!/usr/bin/env python3
"""Strict schema for the public I3 recheck report (data/i3-recheck.json).

The committed file is never a copy of a state file. `publish` reads the state
report, rebuilds it from this schema, and writes only the rebuilt text. Free
text, unknown keys and unknown slugs cannot pass through.

    i3_report_schema.py publish --root ROOT SRC DST

SRC is opened O_NOFOLLOW and judged on the open fd: a regular file, one link,
owned by this user, at most MAX_BYTES. DST is written to an O_EXCL|O_NOFOLLOW
random temp file in its directory, fsynced, then renamed over DST. A refusal
prints `refused recheck report SRC: <why>` on stderr, writes nothing, and
exits 0 so the tick goes on. A missing SRC is silent.

Schema (`rebuild`): week (YYYY-Www), results[], slugs{}, outage, outage_runs,
alert. A row keeps slug (must be a card in data/stages), status, reason
(REASON_CODES), failure_class and a receipt. A receipt keeps slug, week, exit
(int, -255..255), outcome, code, detail (= code), started, finished (timestamps that
parse), and `command` only when it equals that slug's registry argv. Anything
else is dropped. Counters are capped at COUNT_MAX. Digits are ASCII only.
A report with no valid week or results is refused whole.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from datetime import datetime
from pathlib import Path

MAX_BYTES = 8 * 1024 * 1024
STAMP_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
REASON_CODES = frozenset({
    "ok",
    "ok-no-receipt",
    "flag-cage-down",
    "flag-no-probe",
    "flag-outage-mass",
    "flag-outage-timeout",
    "flag-outage-lock",
    "flag-outage-docker",
    "flag-outage-unreachable",
    "flag-outage-unknown",
    "flag-outage-env",
    "flag-failing-1of2",
    "flag-backoff",
    "flag-refused",
    "flag-unknown-key",
    "flag-state-write",
    "demote-2of2",
    "skipped-live-pid",
    "cage-check-off",
    "alert-persistent-mass-outage",
})
FAILURE_CLASSES = frozenset({
    "pass",
    "none",
    "binary-missing",
    "file-missing",
    "wrong-version",
    "mismatch",
    "not-json",
    "missing",
    "definite",
    "timeout",
    "docker-cli",
    "not-running",
    "unreachable",
    "lock-held",
    "cage-down",
    "cage-check-off",
    "refused",
    "unknown",
    "mixed",
    "env",
    "mass",
})
STATUSES = frozenset({"working", "flagged", "demoted", "skipped"})
OUTCOMES = frozenset({"pass", "fail"})
ALERT = "alert-persistent-mass-outage"
FALLBACK_REASON = "flag-outage-unknown"
# ASCII only and fullmatch: no trailing newline, no other scripts' digits.
_WEEK = re.compile(r"[0-9]{4}-W[0-9]{2}")
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{4}")
# Numbers are a covert channel if unbounded. exit is a process status
# (0..255, or minus a signal number); counters stay small.
EXIT_MIN, EXIT_MAX = -255, 255
COUNT_MAX = 1000


class Refused(Exception):
    """The report cannot be published."""


def _member(value: object, allowed: frozenset) -> bool:
    """Membership that never raises on an unhashable or non-string value."""
    return isinstance(value, str) and value in allowed


def _week_ok(value: object) -> bool:
    return isinstance(value, str) and _WEEK.fullmatch(value) is not None


def _stamp_ok(text: object) -> bool:
    if text == "":
        return True
    if not isinstance(text, str) or _STAMP.fullmatch(text) is None:
        return False
    try:
        datetime.strptime(text, STAMP_FORMAT)
    except ValueError:
        return False
    return True


def _int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _count(value: object) -> int:
    """A counter, clamped to COUNT_MAX. Anything else is 0."""
    return min(value, COUNT_MAX) if _int(value) else 0


def _exit_ok(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and EXIT_MIN <= value <= EXIT_MAX


def stage_slugs(root: Path) -> frozenset[str]:
    stages = root / "data" / "stages"
    try:
        names = os.listdir(stages)
    except OSError:
        return frozenset()
    return frozenset(
        name[:-5] for name in names
        if name.endswith(".json") and not name.startswith("_") and _SLUG.fullmatch(name[:-5])
    )


def registry_argv(root: Path) -> dict[str, list[str]]:
    try:
        data = json.loads((root / "data" / "i3-health-checks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    checks = data.get("checks") if isinstance(data, dict) else None
    out: dict[str, list[str]] = {}
    if isinstance(checks, dict):
        for slug, raw in checks.items():
            argv = raw.get("argv") if isinstance(raw, dict) else None
            if isinstance(argv, list) and argv and all(isinstance(part, str) for part in argv):
                out[str(slug)] = list(argv)
    return out


def _receipt(raw: object, slug: str, reason: str, argv: dict[str, list[str]]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    week = raw.get("week", "")
    if week != "" and not _week_ok(week):
        return None
    if not _exit_ok(raw.get("exit")):
        return None
    if not _member(raw.get("outcome"), OUTCOMES):
        return None
    started, finished = raw.get("started", ""), raw.get("finished", "")
    if not _stamp_ok(started) or not _stamp_ok(finished):
        return None
    code = raw["code"] if _member(raw.get("code"), REASON_CODES) else reason
    out = {
        "slug": slug,
        "week": week,
        "exit": raw["exit"],
        "outcome": raw["outcome"],
        "code": code,
        "detail": code,
        "started": started,
        "finished": finished,
    }
    command = raw.get("command")
    if command is not None and slug in argv and command == argv[slug]:
        out["command"] = list(argv[slug])
    return out


def _row(raw: object, slugs: frozenset[str], argv: dict[str, list[str]]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    slug = raw.get("slug")
    if not isinstance(slug, str) or slug not in slugs:
        return None
    reason = raw["reason"] if _member(raw.get("reason"), REASON_CODES) else FALLBACK_REASON
    out = {
        "slug": slug,
        "status": raw["status"] if _member(raw.get("status"), STATUSES) else "flagged",
        "reason": reason,
    }
    if _member(raw.get("failure_class"), FAILURE_CLASSES):
        out["failure_class"] = raw["failure_class"]
    out["receipt"] = _receipt(raw.get("receipt"), slug, reason, argv)
    return out


def _record(raw: object) -> dict:
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    if _int(raw.get("failures")):
        out["failures"] = _count(raw["failures"])
    if _member(raw.get("status"), STATUSES):
        out["status"] = raw["status"]
    if "reason" in raw:
        out["reason"] = raw["reason"] if _member(raw["reason"], REASON_CODES) else FALLBACK_REASON
    if _member(raw.get("failure_class"), FAILURE_CLASSES):
        out["failure_class"] = raw["failure_class"]
    week = raw.get("checked_week")
    if _week_ok(week):
        out["checked_week"] = week
    for key in ("last_checked", "last_strike"):
        if isinstance(raw.get(key), str) and raw[key] and _stamp_ok(raw[key]):
            out[key] = raw[key]
    if isinstance(raw.get("demoted_by_recheck"), bool):
        out["demoted_by_recheck"] = raw["demoted_by_recheck"]
    return out


def rebuild(data: object, slugs: frozenset[str], argv: dict[str, list[str]]) -> dict:
    """Return the public report built field by field. Raise Refused if unusable."""
    if not isinstance(data, dict):
        raise Refused("not an object")
    week = data.get("week")
    if not _week_ok(week):
        raise Refused("no valid week")
    results = data.get("results")
    if not isinstance(results, list):
        raise Refused("no results list")
    by_slug: dict[str, dict] = {}
    for raw in results:
        row = _row(raw, slugs, argv)
        if row is not None:
            by_slug[row["slug"]] = row
    out: dict = {"week": week, "results": [by_slug[key] for key in sorted(by_slug)]}
    raw_slugs = data.get("slugs")
    records: dict[str, dict] = {}
    if isinstance(raw_slugs, dict):
        for key in sorted(k for k in raw_slugs if isinstance(k, str) and k in slugs):
            records[key] = _record(raw_slugs[key])
    out["slugs"] = records
    out["outage"] = _count(data.get("outage"))
    out["outage_runs"] = _count(data.get("outage_runs"))
    if data.get("alert") == ALERT:
        out["alert"] = ALERT
    return out


def render(report: dict) -> bytes:
    return (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8")


def read_source(path: str) -> bytes:
    """Read SRC on an O_NOFOLLOW fd. Raise Refused with a short reason."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise Refused(f"cannot open without following links ({exc.__class__.__name__})")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused("not a regular file")
        if info.st_nlink != 1:
            raise Refused("has more than one link")
        if info.st_uid != os.geteuid():
            raise Refused("not owned by this user")
        if info.st_size > MAX_BYTES:
            raise Refused("too large")
        try:
            data = os.read(fd, MAX_BYTES + 1)
        except OSError as exc:
            raise Refused(f"cannot read ({exc.__class__.__name__})")
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise Refused("too large")
    return data


def _tmp_token() -> str:
    return os.urandom(6).hex()


def write_atomic(dst: str, payload: bytes) -> None:
    """Write payload to an O_EXCL|O_NOFOLLOW random temp name, fsync, rename."""
    directory = os.path.dirname(os.path.abspath(dst))
    tmp = os.path.join(directory, f".{os.path.basename(dst)}.{os.getpid()}.{_tmp_token()}.tmp")
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        0o644,
    )
    try:
        try:
            view = memoryview(payload)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def publish(src: str, dst: str, root: Path) -> str:
    """Return "" when published or src is missing, else the refusal reason."""
    try:
        raw = read_source(src)
    except FileNotFoundError:
        return ""
    except Refused as exc:
        return str(exc)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "not json"
    try:
        report = rebuild(data, stage_slugs(root), registry_argv(root))
    except Refused as exc:
        return str(exc)
    try:
        write_atomic(dst, render(report))
    except OSError as exc:
        return f"cannot write destination ({exc.__class__.__name__})"
    return ""


def main(argv: list[str]) -> int:
    if len(argv) != 5 or argv[0] != "publish" or argv[1] != "--root":
        sys.stderr.write("usage: i3_report_schema.py publish --root ROOT SRC DST\n")
        return 2
    _cmd, _flag, root, src, dst = argv
    why = publish(src, dst, Path(root))
    if why:
        sys.stderr.write(f"refused recheck report {src}: {why}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
