#!/usr/bin/env python3
"""Weekly I3 recheck. Demote on a real check failure. Re-promote when it passes.

Reads data/i3-health-checks.json. Writes data/i3-recheck.json (a recheck
receipt, not a main-run receipt). The week id is the America/Los_Angeles
ISO week. When that file already names the week and no I2 card still
carries recheck_failed, the run prints "skipped week" and does not write.
PFY_I3_RECHECK_FORCE=1 or --force runs the full scan anyway. The catalog
loop commits the report with the same
fetch/rebase retries as the other generated files, so a lane push during
the tick is rebased rather than raced at :00.

A row with no command does not demote. Its reason is "no probe: ..." (a
bare "none" is "no probe: no command registered") and the line is flag.
A passing probe with no valid main-run receipt stays working. The reason
is "working; no main-run receipt". cage-down is flagged and does not demote.
A live lane pid is skipped so a lane push is left alone. A later pass
re-promotes only a card this recheck demoted (recheck_failed set, stage I2).
The same week still prints exactly "skipped week" unless one of those cards
is waiting, or --force / PFY_I3_RECHECK_FORCE=1.

Prints one tab-separated line per checked I3 card:
working, flag, or demote, then the slug and the reason. A demoted card
that returns to I3 also prints promote and the slug. The last line is
summary with working, flagged, demoted, and total counts. Status values
are working, flagged, demoted, or skipped. Exit 0 after a report. Exit 2
on a bad argument.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.catalog_apply_verdict import receipt_problem  # noqa: E402
from scripts.promotion_rules import append_ledger, ledger_entry, load_rules  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")


def week_id(now: datetime | None = None) -> str:
    current = now or datetime.now(PT)
    if current.tzinfo is None:
        current = current.replace(tzinfo=PT)
    else:
        current = current.astimezone(PT)
    return current.strftime("%G-W%V")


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


def _load_registry(root: Path) -> tuple[dict, int]:
    path = root / "data" / "i3-health-checks.json"
    data = _read_json(path) or {}
    checks = data.get("checks") if isinstance(data.get("checks"), dict) else {}
    timeout = data.get("timeout_s") if isinstance(data.get("timeout_s"), int) else 20
    return checks, timeout


def _entry(checks: dict, slug: str) -> tuple[list[str] | None, bool, int | None, str | None]:
    """Return (argv or None, cage, timeout, no-probe reason).

    A no-probe reason is set only when there is no command. A real argv
    returns None for that field.
    """
    raw = checks.get(slug, "none")
    if isinstance(raw, dict):
        argv = raw.get("argv")
        cage = raw.get("cage") is True
        timeout = raw.get("timeout_s") if isinstance(raw.get("timeout_s"), int) else None
        if isinstance(argv, list) and argv and all(isinstance(part, str) for part in argv):
            return argv, cage, timeout, None
        text = raw.get("none")
        if isinstance(text, str) and text.startswith("no probe:"):
            return None, cage, timeout, text
        return None, cage, timeout, "no probe: no command registered"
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
    if result.returncode == 0 and text == "ok":
        return "ok"
    return text


def _run_argv(argv: list[str], root: Path, timeout: int) -> tuple[int, str]:
    try:
        result = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as exc:
        return 127, str(exc)
    err = (result.stderr or result.stdout or "").strip()
    if len(err) > 240:
        err = err[-240:]
    if result.returncode == 0:
        return 0, err or "pass"
    return result.returncode, err or f"exit {result.returncode}"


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


def _summary(results: list[dict]) -> str:
    working = sum(1 for row in results if row["status"] == "working")
    flagged = sum(1 for row in results if row["status"] == "flagged")
    demoted = sum(1 for row in results if row["status"] == "demoted")
    return (
        f"summary\tworking={working} flagged={flagged} "
        f"demoted={demoted} total={len(results)}"
    )


def recheck(root: Path, state: Path | None, force: bool, now: datetime | None = None) -> list[str]:
    """Run one recheck. Return lines for the loop log. Writes the report."""
    week = week_id(now)
    report_path = root / "data" / "i3-recheck.json"
    old_report = _read_json(report_path) if report_path.is_file() else None
    same_week = bool(old_report and old_report.get("week") == week)
    selected: list[tuple[Path, dict]] = []
    for path in _cards(root):
        card = _read_json(path)
        if card is None or not _kind(card):
            continue
        selected.append((path, card))
    partial = False
    if same_week and not force:
        selected = [(path, card) for path, card in selected if _kind(card) == "recover"]
        if not selected:
            return ["skipped week"]
        partial = True
    checks, default_timeout = _load_registry(root)
    lines: list[str] = []
    results: list[dict] = []
    cage: str | None = None
    cage_needed = False
    for path, card in selected:
        _argv, cage_flag, _timeout, _why = _entry(checks, path.stem)
        if cage_flag:
            cage_needed = True
    if cage_needed:
        cage = _cage_reason(root, state)
        lines.append(f"cage: {cage}")
        if state is not None:
            state.mkdir(parents=True, exist_ok=True)
            (state / "cage.reason").write_text(cage + "\n", encoding="utf-8")
    else:
        lines.append("cage: unchecked")
    for path, card in selected:
        slug = path.stem
        stage = card.get("integration_stage")
        failed_marker = card.get("recheck_failed") if isinstance(card.get("recheck_failed"), str) else ""
        if _lane_busy(state, slug):
            results.append({"slug": slug, "status": "skipped", "reason": "lane pid alive", "receipt": None})
            continue
        argv, cage_flag, timeout, no_probe = _entry(checks, slug)
        problem = receipt_problem(card, root, slug)
        if cage_flag and cage and cage != "ok":
            reason = f"cage-down: {cage}"
            results.append({
                "slug": slug,
                "status": "flagged",
                "reason": reason,
                "receipt": None,
            })
            lines.append(f"flag\t{slug}\t{reason}")
            continue
        if argv is None:
            reason = no_probe or "no probe: no command registered"
            results.append({"slug": slug, "status": "flagged", "reason": reason, "receipt": None})
            lines.append(f"flag\t{slug}\t{reason}")
            continue
        started = datetime.now(PT).strftime("%Y-%m-%dT%H:%M:%S%z")
        code, detail = _run_argv(argv, root, timeout or default_timeout)
        finished = datetime.now(PT).strftime("%Y-%m-%dT%H:%M:%S%z")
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
        if code == 0:
            reason = "working; no main-run receipt" if problem else (detail or "pass")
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
        reason = detail or f"exit {code}"
        if stage == "I3":
            card["integration_stage"] = "I2"
            card["recheck_failed"] = reason
            _record(card, root, "I3", "I2", "demote", reason)
            _write_json(path, card)
            lines.append(f"demote\t{slug}\t{reason}")
        elif stage == "I2" and failed_marker != reason:
            card["recheck_failed"] = reason
            _write_json(path, card)
        results.append({"slug": slug, "status": "demoted", "reason": reason, "receipt": receipt})
    stored = results
    if partial and old_report:
        prior = old_report.get("results") if isinstance(old_report.get("results"), list) else []
        by_slug = {row["slug"]: row for row in prior if isinstance(row, dict) and isinstance(row.get("slug"), str)}
        for row in results:
            by_slug[row["slug"]] = row
        stored = [by_slug[key] for key in sorted(by_slug)]
    _write_json(report_path, {"week": week, "results": stored})
    lines.append(_summary(results))
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Weekly I3 health recheck.")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--state", default="", help="Loop state dir for the cage reason and live pids.")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser()
    state = Path(args.state).expanduser() if args.state else None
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
