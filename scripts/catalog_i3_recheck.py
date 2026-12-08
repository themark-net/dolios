#!/usr/bin/env python3
"""Weekly I3 recheck. Probes are read-only. Demote only on a second definite failure.

Reads data/i3-health-checks.json. Writes the report under the loop state
dir ($DOLIOS_LOOP_STATE / --state), at i3-recheck.json. The tick copies that
file to data/i3-recheck.json. The week id is the America/Los_Angeles ISO
week. When nothing is due and that file already names the week, the run
prints "skipped week" and does not write. DOLIOS_I3_RECHECK_FORCE=1 or
--force runs the full scan anyway.

A passing tool is due once per week. A flagged or demoted tool is due at
most once per 24 hours. The first definite failure flags `flag-failing-1of2`
and leaves the card at I3. The second consecutive definite failure demotes
I3 to I2, sets recheck_failed to `demote-2of2`, and records demoted_by_recheck.
A pass resets the count and the last counted strike, and re-promotes only a
card this recheck demoted. `--force` or `DOLIOS_I3_RECHECK_FORCE=1` still probes,
but a failure within 24 hours of the last counted strike is `flag-backoff`
and does not add a strike. A dependency outage (cage down, container not
running, timeout, docker CLI error, lock held, cage check off) flags a
reason code and does not count as a strike.

Every argv is checked against an allowlist at registry load, before it
runs. python3 or python may run only scripts/i3_probes.py or
bootstrap/grok-cli/scripts/verify_skills.py. docker may ps or version.
docker inspect is allowed only with one template from {{.State.Status}},
{{.State.Running}}, or {{.State.Health.Status}}. docker exec is allowed
only when the container matches agent-cage-[a-z0-9-]+ and the command is
exactly one read-only shape: command -v BIN, BIN --version, BIN -V,
test -e/-f/-d under /usr/bin, /usr/local/bin, or /opt, or ls of those
roots. cat is refused. Secret paths are refused. No -u/--user, -e/--env,
-w/--workdir, -i/-t, or --privileged, in any spelling. Anything else is
`flag` / `flag-refused` and is not executed. A row whose probe touches
docker is a cage row even when the registry says cage false.
DOLIOS_CAGE_CHECK=0 flags those rows `cage-check-off` and does not call
docker. A row with no command does not demote. A live eval or
integrate pid skips that slug for this tick only and does not stamp
checked_week, so the next tick evaluates it again. The pid file is
`pid starttime` (field 22 of /proc/<pid>/stat). A bare pid matches
only when the process cmdline contains a lane marker. A reused pid
does not match.

Committed fields (the state report the tick copies to data/i3-recheck.json,
card recheck_failed, ledger detail, and the printed reason) are codes from
REASON_CODES. Probe stdout, stderr, and exception text are redacted,
truncated to 2000 bytes, and written mode 0600 under
$STATE/i3-recheck/<slug>.last.txt only.

Prints one tab-separated line per checked card: working, flag, or demote,
then the slug and the reason code. A re-promoted card also prints promote.
The last line is summary with working, flagged, demoted, outage, and total
counts for this run. The outage denominator is every I3 card, not only the
rows rechecked in this run. Let P be that population and T be
max(MASS_MIN, ceil(P / 3)). MASS_MIN is 5. An outage is: definite failures
this run, plus I3 rows still failing from an earlier run (failures >= 1 and
last strike 24h to 48h old), at least T; or at least MASS_MIN rows this run
sharing one failure class that is not a per-tool class (binary-missing,
file-missing, wrong-version, mismatch, not-json, missing). Those rows are
flagged `flag-outage-mass` with no strike and no demote. A retry of rows
that already failed the same way at least 24h ago, in a sane environment
and not forced, is real: it strikes and can demote even when the count
would otherwise be an outage. The environment is sane when python3 and
git or docker resolve in a trusted directory and HOME is an existing
directory. If it is not sane, definite failures are `flag-outage-env`,
with no strikes. Passes stay passes and refusals stay refusals. Two
outage runs in a row print `ALERT i3-recheck persistent-mass-outage runs=N`
and set alert to `alert-persistent-mass-outage`. Exit 0 after a report.
Exit 2 on a bad argument.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.cage_health import env_off, row_is_cage  # noqa: E402
from scripts.catalog_apply_verdict import receipt_problem  # noqa: E402
from scripts.i3_report_schema import (  # noqa: E402
    EXIT_MAX, EXIT_MIN, FAILURE_CLASSES, REASON_CODES, Refused, read_source,
)
from scripts.promotion_rules import append_ledger, ledger_entry, load_rules  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")
BACKOFF_S = 24 * 3600
STRIKE_LIMIT = 2
# A run whose definite failures are this common is an environment outage.
# The denominator is the whole I3 population. Per-tool classes do not
# trip the same-class rule; they count only toward T.
MASS_MIN = 5
MASS_FRACTION = 1 / 3
_PER_TOOL = frozenset({
    "binary-missing", "file-missing", "wrong-version", "mismatch", "not-json", "missing",
})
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
# Committed reasons are this set and nothing else. Raw probe text never is.
# The sets live in i3_report_schema.py, which also rebuilds the public report.
# test/ls may name only these roots. The registry rows do not cat or ls.
_PROBE_ROOTS = ("/usr/bin", "/usr/local/bin", "/opt")
_SAFE_INSPECT = frozenset({
    "{{.State.Status}}",
    "{{.State.Running}}",
    "{{.State.Health.Status}}",
})
_INSPECT_DENY = ("env", "config", "mounts", "networksettings", "hostconfig", "json", "range", "with")
_SECRET_WORD = re.compile(r"(?i)(?:token|secret|credential|passw)")
_SECRET_FILE = re.compile(r"(?i)(?:^id_rsa|\.pem$|\.key$)")
_HOME_DOT = frozenset({".ssh", ".config", ".grok", ".aws", ".gnupg", ".agentcage"})
RAW_LIMIT = 2000
_REDACT_SK = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}")
_REDACT_GHP = re.compile(r"\bghp_[A-Za-z0-9]{8,}")
_REDACT_XAI = re.compile(r"\bxai-[A-Za-z0-9_\-]{8,}")
_REDACT_BEARER = re.compile(r"(?i)\bBearer\s+\S+")
_REDACT_AWS = re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{12,}\b")
_REDACT_LABELED = re.compile(
    r"(?i)\b([A-Za-z0-9_]*?(?:pass(?:word|wd|phrase)?|secret|token|(?:api|private|access|secret|auth|signing)[_ -]?key|credential)s?)"
    r"[\"']?\s*[:=]\s*(?!\[REDACTED\])"
    r"(?:\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|[^\s,}\]]+)"
)
_REDACT_PEM = re.compile(
    r"-----BEGIN [A-Z0-9 ]+-----.*?-----END [A-Z0-9 ]+-----",
    re.DOTALL,
)
_REDACT_URL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/@]+:[^\s/@]+@")
_REDACT_ASSIGN = re.compile(
    r"(?i)\b((?:[A-Za-z_][A-Za-z0-9_]*)?(?:KEY|TOKEN|SECRET|PASSWORD)[A-Za-z0-9_]*)=[^\s]+"
)
_REDACT_WORD = re.compile(
    r"(?i)\b(?=[A-Za-z0-9_]{16,}\b)[A-Za-z0-9_]*(?:secret|token|password)[A-Za-z0-9_]*\b"
)
_REDACT_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_REDACT_B64 = re.compile(r"\b[A-Za-z0-9+/]{32,}={0,2}\b")
_REDACT_HOME = re.compile(r"/home/[^/\s]+")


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


def _tmp_token() -> str:
    return os.urandom(6).hex()


def _write_json(path: Path, data: dict) -> None:
    """Write JSON to a random O_EXCL|O_NOFOLLOW temp name, fsync, then rename.

    A link planted at any temp name is never written through, and a link at
    the destination is replaced, not followed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{_tmp_token()}.tmp")
    fd = os.open(
        tmp,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        0o666,
    )
    try:
        try:
            view = memoryview(payload)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_LANE_CMDLINE_MARKERS = ("eval_lane", "integrate_lane", "catalog_loop", "lane-eval-marker")


def _proc_start(pid: str) -> str | None:
    """Start ticks: the 20th field after the comm's closing paren."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    end = raw.rfind(")")
    if end < 0:
        return None
    fields = raw[end + 1:].split()
    if len(fields) < 20 or not fields[19].isdigit():
        return None
    return fields[19]


def _cmdline_is_lane(pid: str) -> bool:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    text = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
    return any(marker in text for marker in _LANE_CMDLINE_MARKERS)


def _pid_alive(path: Path) -> bool:
    """True when this pid file still names the same lane process.

    `pid starttime` must match field 22. A bare pid is unknown identity
    and matches only a cmdline that contains a lane marker. A dead pid,
    a reused pid, or garbage does not match.
    """
    if not path.is_file():
        return False
    try:
        parts = path.read_text(encoding="utf-8").split()
    except OSError:
        return False
    if not parts or not parts[0].isdigit():
        return False
    pid = parts[0]
    if not Path(f"/proc/{pid}").is_dir():
        return False
    if len(parts) >= 2 and parts[1].isdigit():
        return _proc_start(pid) == parts[1]
    return _cmdline_is_lane(pid)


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


def redact_probe_output(text: str) -> str:
    """Strip secrets from probe text before it is written under the state dir.

    The committed report never carries this text. Patterns: PEM blocks, URLs
    with credentials, Bearer tokens, sk- / ghp_ / xai- tokens, KEY= / TOKEN= /
    SECRET= / PASSWORD= assignments, long secret-like words, hex and base64
    runs of 32 or more characters, and /home/<user> collapsed to ~.
    """
    if not text:
        return ""
    out = _REDACT_PEM.sub("[REDACTED]", text)
    out = _REDACT_URL.sub("[REDACTED]@", out)
    out = _REDACT_BEARER.sub("Bearer [REDACTED]", out)
    out = _REDACT_SK.sub("[REDACTED]", out)
    out = _REDACT_GHP.sub("[REDACTED]", out)
    out = _REDACT_XAI.sub("[REDACTED]", out)
    out = _REDACT_AWS.sub("[REDACTED]", out)
    out = _REDACT_ASSIGN.sub(r"\1=[REDACTED]", out)
    out = _REDACT_LABELED.sub(r"\1: [REDACTED]", out)
    out = _REDACT_WORD.sub("[REDACTED]", out)
    out = _REDACT_HEX.sub("[REDACTED]", out)
    out = _REDACT_B64.sub("[REDACTED]", out)
    out = _REDACT_HOME.sub("~", out)
    return out


def _truncate_raw(text: str) -> bytes:
    redacted = redact_probe_output(text)
    raw = redacted.encode("utf-8")
    if len(raw) <= RAW_LIMIT:
        return raw
    return raw[:RAW_LIMIT]


_SPILL_REFUSED: list[str] = []
_SPILL_REPLACED: list[str] = []


def _spill_refuse(code: str) -> str:
    _SPILL_REFUSED.append(code)
    return code


def _spill_raw(state: Path | None, slug: str, text: str) -> str:
    """Write redacted probe text under the state dir, mode 0600. Nowhere else.

    Returns "" on success, else a short refusal code (also counted for the
    run's ALERT line). The write never follows a link: the spill dir is opened
    with O_NOFOLLOW|O_DIRECTORY and must be ours, the file is created O_EXCL
    with O_NOFOLLOW under a temp name, fchmod 0600 on the fd, then renamed over
    the destination. A planted symlink or hardlink at the destination is
    replaced, never written through. Nothing is chmod'ed by path.
    """
    if state is None:
        return ""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", slug)[:80] or "probe"
    blob = _truncate_raw(text)
    flags_dir = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0)
    state_fd = dir_fd = -1
    tmp_name = ""
    try:
        try:
            state.mkdir(parents=True, exist_ok=True)
        except OSError:
            return _spill_refuse("spill-state-unusable")
        try:
            # The state dir itself must be a real directory of ours, not a link.
            state_fd = os.open(state, flags_dir | os.O_NOFOLLOW)
        except OSError:
            return _spill_refuse("spill-state-not-a-real-dir")
        state_info = os.fstat(state_fd)
        if not stat.S_ISDIR(state_info.st_mode) or state_info.st_uid != os.geteuid():
            return _spill_refuse("spill-state-not-ours")
        try:
            os.mkdir("i3-recheck", 0o700, dir_fd=state_fd)
        except FileExistsError:
            pass
        except OSError:
            return _spill_refuse("spill-dir-unusable")
        try:
            dir_fd = os.open("i3-recheck", flags_dir | os.O_NOFOLLOW, dir_fd=state_fd)
        except OSError:
            return _spill_refuse("spill-dir-not-a-real-dir")
        info = os.fstat(dir_fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            return _spill_refuse("spill-dir-not-ours")
        if stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(dir_fd, 0o700)
        tmp_name = f".{safe}.{os.getpid()}.{os.urandom(6).hex()}.tmp"
        fd = os.open(
            tmp_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
            0o600,
            dir_fd=dir_fd,
        )
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(blob)
            while view:
                view = view[os.write(fd, view):]
        finally:
            os.close(fd)
        dest_name = f"{safe}.last.txt"
        try:
            planted = os.lstat(dest_name, dir_fd=dir_fd)
        except OSError:
            planted = None
        if planted is not None and (
            not stat.S_ISREG(planted.st_mode) or planted.st_nlink != 1
            or planted.st_uid != os.geteuid()
        ):
            _SPILL_REPLACED.append(safe)
        try:
            os.rename(tmp_name, dest_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except OSError:
            return _spill_refuse("spill-dest-unusable")
        tmp_name = ""
        return ""
    except OSError:
        return _spill_refuse("spill-write-failed")
    finally:
        if tmp_name and dir_fd >= 0:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
        for handle in (dir_fd, state_fd):
            if handle >= 0:
                try:
                    os.close(handle)
                except OSError:
                    pass


def _path_secret(token: str) -> bool:
    """True for secret locations, including after ~ expansion and normpath."""
    raw = token.strip()
    if not raw:
        return True
    expanded = os.path.expanduser(raw) if raw.startswith("~") else raw
    norm = os.path.normpath(expanded)
    parts = [part for part in norm.split("/") if part and part != "."]
    if any(part == ".env" or part.startswith(".env.") for part in parts):
        return True
    if any(part in _HOME_DOT for part in parts):
        return True
    if any(_SECRET_WORD.search(part) for part in parts):
        return True
    base = parts[-1] if parts else ""
    if _SECRET_FILE.search(base):
        return True
    if norm == "/root" or norm.startswith("/root/"):
        return True
    if norm == "/etc/shadow" or norm.startswith("/etc/shadow"):
        return True
    if norm.startswith("/var/lib/docker"):
        return True
    if norm.startswith("/proc/self") or norm.startswith("/proc/self/"):
        return True
    if "/environ" in norm and norm.startswith("/proc/"):
        return True
    return False


def _probe_path_ok(token: str) -> bool:
    """test/ls path: a non-secret file under /usr/bin, /usr/local/bin, or /opt.

    The three roots themselves are allowed even though the general absolute-path
    check wants a path under the root.
    """
    if _shell_meta(token) or _path_secret(token):
        return False
    norm = os.path.normpath(token)
    if norm in _PROBE_ROOTS:
        return True
    if not _path_ok(token):
        return False
    return any(norm == root or norm.startswith(root + "/") for root in _PROBE_ROOTS)


def _ls_ok(cmd: list[str]) -> bool:
    """ls of an explicit safe root only. No bare ls, no cat."""
    if not cmd or cmd[0] != "ls":
        return False
    paths = []
    for part in cmd[1:]:
        if part.startswith("-"):
            if _LS_SHORT_RE.fullmatch(part) is None and part not in _LS_LONG:
                return False
        else:
            paths.append(part)
    if not paths:
        return False
    return all(_probe_path_ok(part) for part in paths)


def _inspect_template_ok(template: str) -> bool:
    if template not in _SAFE_INSPECT:
        return False
    low = template.lower()
    if any(bit in low for bit in _INSPECT_DENY):
        return False
    if template.strip() in {".", "{{.}}", "{{ . }}"}:
        return False
    return True


def _inspect_refusal(argv: list[str]) -> str | None:
    """docker inspect needs one safe --format. Full inspect is refused."""
    args = argv[2:]
    templates: list[str] = []
    index = 0
    while index < len(args):
        part = args[index]
        low = part.lower()
        if low in {"--format", "-f"}:
            if index + 1 >= len(args):
                return REFUSED
            templates.append(args[index + 1])
            index += 2
            continue
        if low.startswith("--format=") or low.startswith("-f="):
            templates.append(part.split("=", 1)[1])
            index += 1
            continue
        if part.startswith("-"):
            return REFUSED
        index += 1
    if len(templates) != 1 or not _inspect_template_ok(templates[0]):
        return REFUSED
    return None


def _exec_cmd_ok(cmd: list[str]) -> bool:
    """True when cmd is one explicit read-only argv shape. Default deny.

    cat is not allowed. test and ls may name only /usr/bin, /usr/local/bin,
    and /opt, and not a secret path.
    """
    if not cmd or any(_shell_meta(part) for part in cmd):
        return False
    if cmd[0] == "cat":
        return False
    if len(cmd) == 3 and cmd[0] == "command" and cmd[1] == "-v" and _bin_ok(cmd[2]):
        return not _path_secret(cmd[2])
    if len(cmd) == 2 and cmd[1] in {"--version", "-V"} and _bin_ok(cmd[0]):
        return not _path_secret(cmd[0])
    if len(cmd) == 3 and cmd[0] == "test" and cmd[1] in {"-e", "-f", "-d"} and _probe_path_ok(cmd[2]):
        return True
    return _ls_ok(cmd)


_PS_TEMPLATES = frozenset({"{{.Names}}", "{{.Status}}", "{{.State}}"})
_VERSION_TEMPLATES = frozenset({"{{.Server.Version}}", "{{.Client.Version}}"})


def _ps_version_refusal(sub: str, args: list[str]) -> str | None:
    """docker ps / version: at most -a/--all (ps) and one --format from a short list."""
    allowed = _PS_TEMPLATES if sub == "ps" else _VERSION_TEMPLATES
    templates: list[str] = []
    index = 0
    while index < len(args):
        part = args[index]
        low = part.lower()
        if low == "--format":
            if index + 1 >= len(args):
                return REFUSED
            templates.append(args[index + 1])
            index += 2
            continue
        if low.startswith("--format="):
            templates.append(part.split("=", 1)[1])
            index += 1
            continue
        if sub == "ps" and low in {"-a", "--all"}:
            index += 1
            continue
        return REFUSED
    if len(templates) > 1 or any(item not in allowed for item in templates):
        return REFUSED
    return None


def _docker_refusal(argv: list[str]) -> str | None:
    if len(argv) < 2 or any(_shell_meta(part) for part in argv[1:]):
        return REFUSED
    sub = argv[1].lower()
    if sub == "inspect":
        if any(_docker_option_forbidden(part) for part in argv[2:]):
            return REFUSED
        return _inspect_refusal(argv)
    if sub in {"ps", "version"}:
        if any(_docker_option_forbidden(part) for part in argv[2:]):
            return REFUSED
        return _ps_version_refusal(sub, argv[2:])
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


_BARE_BIN = frozenset({"docker", "python3", "python", "systemctl"})
_PY_REAL = re.compile(r"python3(?:\.\d+)+")


def _default_trusted_dirs() -> set[str]:
    """Trusted binary directories. Not read from the repo."""
    dirs = {os.path.realpath(path) for path in ("/usr/bin", "/usr/local/bin", "/bin")}
    dirs.add(os.path.dirname(os.path.realpath(sys.executable)))
    return dirs


def _hook_dirs() -> set[str]:
    """Extra trust dirs for tests. Ignored unless DOLIOS_TEST is exactly 1.

    DOLIOS_I3_TRUSTED_BIN_DIRS is a path-separated list. Production does not
    read it, and repo files cannot add directories.
    """
    if os.environ.get("DOLIOS_TEST") != "1":
        return set()
    raw = os.environ.get("DOLIOS_I3_TRUSTED_BIN_DIRS", "")
    return {os.path.realpath(part) for part in raw.split(os.pathsep) if part}


def _world_writable(path: str) -> bool:
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return True
    return bool(mode & stat.S_IWOTH)


def _basename_matches(requested: str, real_base: str) -> bool:
    if requested in {"python", "python3"}:
        return real_base == "python3" or _PY_REAL.fullmatch(real_base) is not None
    return real_base == requested


def _outside_default_roots(real: str) -> bool:
    """True when the resolved binary sits in /tmp, $HOME, or this repo."""
    if real == "/tmp" or real.startswith("/tmp/"):
        return True
    home = os.path.realpath(os.path.expanduser("~"))
    if home and (real == home or real.startswith(home + os.sep)):
        return True
    repo = os.path.realpath(ROOT)
    if real == repo or real.startswith(repo + os.sep):
        return True
    return False


def _running_interpreter_ok(real: str, name: str, real_dir: str) -> bool:
    """The exact running interpreter, trusted in a world-writable dir only when
    that dir is sticky (like /tmp) or this is a hosted CI runner, which keeps the
    toolcache in a 0777 tree. Anywhere else a world-writable dir is refused.
    """
    if name not in {"python", "python3"} or real != os.path.realpath(sys.executable):
        return False
    try:
        mode = os.stat(real_dir).st_mode
    except OSError:
        return False
    if not mode & stat.S_IWOTH:
        return False
    return bool(mode & stat.S_ISVTX) or os.environ.get("GITHUB_ACTIONS") == "true"


def _symlink_in_world_writable_dir(candidate: str) -> bool:
    """True when any symlink component of candidate sits in a world-writable dir."""
    parts = Path(candidate).parts
    here = Path(parts[0])
    for part in parts[1:]:
        nxt = here / part
        if os.path.islink(nxt) and _world_writable(str(here)):
            return True
        here = nxt
    return False


def _resolve_argv0(argv0: str) -> str | None:
    """The validated absolute real path for argv[0], or None when refused.

    Bare names are resolved with shutil.which on PATH. An absolute path is
    used as given. Relative paths are refused. Callers exec the returned real
    path, never the name they checked, so a link swapped after the check cannot
    change what runs. A symlink component in a world-writable directory is
    refused unless it resolves to the interpreter already running this code.
    """
    if "/" in argv0:
        if not os.path.isabs(argv0):
            return None
        requested = os.path.basename(argv0)
        candidate = argv0
    else:
        requested = argv0
        if requested not in _BARE_BIN:
            return None
        found = shutil.which(requested)
        if not found:
            return None
        candidate = found
    real = os.path.realpath(candidate)
    real_dir = os.path.dirname(real)
    if not _basename_matches(requested, os.path.basename(real)):
        return None
    self_python = os.path.realpath(sys.executable)
    # The interpreter already running this code is trusted even when its
    # directory is world-writable (hosted runners keep it under a 0777 tree).
    if _running_interpreter_ok(real, requested, real_dir):
        return real
    if _symlink_in_world_writable_dir(candidate):
        return None
    if _world_writable(real_dir):
        return None
    if real_dir in _hook_dirs():
        return real
    py_dir = os.path.dirname(self_python)
    if real_dir not in _default_trusted_dirs():
        return None
    if real_dir != py_dir and _outside_default_roots(real):
        return None
    return real


def _argv0_allowed(argv0: str) -> bool:
    """True when argv[0] resolves to a trusted docker, python3, or systemctl."""
    return _resolve_argv0(argv0) is not None


def command_refusal(argv: object) -> str | None:
    """None when argv is a read-only allowlisted command.

    argv[0] must resolve to docker, python3 (or python3.N), or systemctl in
    /usr/bin, /usr/local/bin, /bin, or the directory of sys.executable.
    DOLIOS_I3_TRUSTED_BIN_DIRS widens that set only when DOLIOS_TEST is exactly 1.
    """
    if not isinstance(argv, list) or not argv or not all(isinstance(part, str) and part for part in argv):
        return REFUSED
    base = Path(argv[0]).name
    if base in {"make", "sudo", "pip", "pip3", "bash", "sh", "dash", "zsh"}:
        return REFUSED
    if not _argv0_allowed(argv[0]):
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


def _run_argv(argv: list[str], root: Path, timeout: int, env: dict | None = None) -> tuple[int, str, str]:
    """Run argv in its own session. Return (code, class text, raw stdout+stderr).

    On timeout, kill the whole process group. The raw blob is for the local
    state file only. Callers publish a reason code, never this text.
    """
    real = _resolve_argv0(argv[0]) if argv else None
    if real is None:
        raw = "refused: argv0 did not resolve to a trusted binary"
        return 126, raw, raw
    argv = [real, *argv[1:]]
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
        raw = f"binary missing: {exc}"
        return 127, raw, raw
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        return 124, "timeout", "timeout"
    raw = f"{out or ''}\n{err or ''}"
    text = (err or out or "").strip()
    if len(text) > 240:
        text = text[-240:]
    if proc.returncode == 0:
        return 0, text or "pass", raw
    return proc.returncode or 1, text or f"exit {proc.returncode}", raw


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
    """True when DOLIOS_MODEL_LOCK is set and another process holds it.

    Does not create the lock and does not call flock in a blocking way.
    Unset means the recheck does not look at the lock.
    """
    import fcntl

    path = os.environ.get("DOLIOS_MODEL_LOCK", "").strip()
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
    env["DOLIOS_LOOP_STATE"] = str(state)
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
    for phrase, label in (
        ("binary missing", "binary-missing"),
        ("file missing", "file-missing"),
        ("wrong version", "wrong-version"),
        ("mismatch", "mismatch"),
        ("not json", "not-json"),
    ):
        if phrase in text:
            return label
    if "missing" in text:
        return "missing"
    return "definite"


def _which_trusted(name: str, *basenames: str) -> bool:
    """True when name resolves on PATH to a trusted directory and basename."""
    found = shutil.which(name)
    if not found:
        return False
    real = os.path.realpath(found)
    real_dir = os.path.dirname(real)
    base = os.path.basename(real)
    if basenames and base not in basenames and not any(
        _basename_matches(wanted, base) for wanted in basenames
    ):
        return False
    self_python = os.path.realpath(sys.executable)
    # The interpreter already running this code is trusted even when its
    # directory is world-writable (hosted runners keep it under a 0777 tree).
    if _running_interpreter_ok(real, name, real_dir):
        return True
    if _world_writable(real_dir):
        return False
    if real_dir in _hook_dirs():
        return True
    py_dir = os.path.dirname(self_python)
    if real_dir not in _default_trusted_dirs():
        return False
    if real_dir != py_dir and _outside_default_roots(real):
        return False
    return True


def _env_sane() -> bool:
    """python3 and git or docker resolve in a trusted dir, and HOME is a directory.

    A failed probe does not demote while this is false. The run is an outage.
    """
    py_ok = _which_trusted("python3", "python3")
    tool_ok = _which_trusted("git", "git") or _which_trusted("docker", "docker")
    home = os.environ.get("HOME", "")
    return bool(py_ok and tool_ok and home and os.path.isdir(home))


def _carried_failures(slug_state: dict, pending: set[str], i3_slugs: list[str], now: datetime) -> int:
    """I3 rows still failing from an earlier run, last strike between 24h and 48h."""
    count = 0
    current = _as_pt(now)
    for slug in i3_slugs:
        if slug in pending:
            continue
        record = slug_state.get(slug) if isinstance(slug_state.get(slug), dict) else {}
        if int(record.get("failures") or 0) < 1:
            continue
        last = _parse_stamp(record.get("last_strike"))
        if last is None:
            continue
        age = (current - last).total_seconds()
        if BACKOFF_S <= age <= 2 * BACKOFF_S:
            count += 1
    return count


def _retry_cohort(rows: list[dict], now: datetime, force: bool) -> bool:
    """True when every definite failure is the same class as a strike >= 24h ago.

    A sane, non-forced retry of those rows is real. It is not an outage.
    """
    if force or not rows:
        return False
    current = _as_pt(now)
    for item in rows:
        record = item["record"]
        if int(record.get("failures") or 0) < 1:
            return False
        last = _parse_stamp(record.get("last_strike"))
        if last is None or (current - last).total_seconds() < BACKOFF_S:
            return False
        if record.get("failure_class") != item.get("label"):
            return False
    return True


def _mass_reason(rows: list[dict], population: int, carried: int) -> tuple[str, str] | None:
    """(reason code, failure class) when this run is an environment outage.

    population is every I3 card. carried is earlier failures not in rows.
    Per-tool classes count only toward the population threshold.
    """
    count = len(rows)
    if count == 0 and carried == 0:
        return None
    classes: dict[str, int] = {}
    for row in rows:
        label = str(row.get("label") or "definite")
        classes[label] = classes.get(label, 0) + 1
    limit = max(MASS_MIN, math.ceil(max(population, 0) * MASS_FRACTION))
    same = [
        label for label, seen in classes.items()
        if label not in _PER_TOOL and seen >= MASS_MIN
    ]
    if count + carried < limit and not same:
        return None
    if count == 0:
        return "flag-outage-mass", "mass"
    if same:
        klass = sorted(same, key=lambda label: (-classes[label], label))[0]
    else:
        klass = "mixed" if len(classes) != 1 else next(iter(classes))
    if klass not in FAILURE_CLASSES:
        klass = "definite"
    return "flag-outage-mass", klass


def _outage_code(code: int, detail: str) -> str:
    text = (detail or "").lower()
    if code == 124 or "timeout" in text:
        return "flag-outage-timeout"
    if "lock held" in text:
        return "flag-outage-lock"
    if "cage check off" in text:
        return "cage-check-off"
    if "unreachable" in text or "http " in text:
        return "flag-outage-unreachable"
    if "docker-cli" in text or "not running" in text:
        return "flag-outage-docker" if "docker-cli" in text else "flag-cage-down"
    if text.startswith("refused:"):
        return "flag-refused"
    return "flag-outage-unknown"


def _outage_class(code: int, detail: str) -> str:
    text = (detail or "").lower()
    if code == 124 or "timeout" in text:
        return "timeout"
    if "docker-cli" in text:
        return "docker-cli"
    if "not running" in text:
        return "not-running"
    if "unreachable" in text or "http " in text:
        return "unreachable"
    if "lock held" in text:
        return "lock-held"
    if "refused:" in text:
        return "refused"
    return "unknown"


def _public_receipt(slug: str, week: str, exit_code: int, outcome: str, code: str,
                    started: str, finished: str) -> dict:
    """Receipt stored on a card or in the committed report: code and exit only."""
    return {
        "slug": slug,
        "week": week,
        "exit": exit_code,
        "outcome": outcome,
        "code": code,
        "detail": code,
        "started": started,
        "finished": finished,
    }


def _result_row(slug: str, status: str, reason: str, failure_class: str,
                receipt: dict | None) -> dict:
    return {
        "slug": slug,
        "status": status,
        "reason": reason,
        "failure_class": failure_class,
        "receipt": receipt,
    }


_PRIOR_RESULT_STATUS = frozenset({"working", "flagged", "demoted", "skipped"})


def _coerce_prior_result(row: dict) -> dict:
    """Drop free text copied forward from an older report."""
    reason = row.get("reason")
    if reason not in REASON_CODES:
        reason = "flag-outage-unknown"
    status = row.get("status") if row.get("status") in _PRIOR_RESULT_STATUS else "flagged"
    out = {"slug": row.get("slug"), "status": status, "reason": reason}
    klass = row.get("failure_class")
    if klass in FAILURE_CLASSES:
        out["failure_class"] = klass
    receipt = row.get("receipt")
    if receipt is None:
        out["receipt"] = None
    elif isinstance(receipt, dict):
        code = receipt.get("code") if receipt.get("code") in REASON_CODES else reason
        raw_exit = receipt.get("exit")
        exit_code = (
            raw_exit if isinstance(raw_exit, int) and not isinstance(raw_exit, bool)
            and EXIT_MIN <= raw_exit <= EXIT_MAX else 0
        )
        outcome = receipt.get("outcome") if receipt.get("outcome") in {"pass", "fail"} else "fail"
        out["receipt"] = _public_receipt(
            str(row.get("slug") or ""),
            str(receipt.get("week") or ""),
            exit_code,
            outcome,
            str(code),
            str(receipt.get("started") or ""),
            str(receipt.get("finished") or ""),
        )
    return out


def _coerce_prior_slug(record: dict) -> dict:
    kept = {}
    for key in (
        "failures", "status", "reason", "failure_class", "checked_week",
        "last_checked", "last_strike", "demoted_by_recheck",
    ):
        if key in record:
            kept[key] = record[key]
    if kept.get("reason") not in REASON_CODES:
        if "reason" in record:
            kept["reason"] = "flag-outage-unknown"
        else:
            kept.pop("reason", None)
    if kept.get("failure_class") not in FAILURE_CLASSES:
        kept.pop("failure_class", None)
    return kept


def _summary(results: list[dict], outage: int = 0) -> str:
    working = sum(1 for row in results if row["status"] == "working")
    flagged = sum(1 for row in results if row["status"] == "flagged")
    demoted = sum(1 for row in results if row["status"] == "demoted")
    return (
        f"summary\tworking={working} flagged={flagged} "
        f"demoted={demoted} outage={outage} total={len(results)}"
    )


def _read_report(path: Path) -> dict | None:
    """Read a report on an O_NOFOLLOW fd: regular, one link, ours, bounded.

    Anything else reads as no report, so a planted link is never followed.
    """
    try:
        data = json.loads(read_source(str(path)).decode("utf-8"))
    except (OSError, Refused, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _prior(root: Path, state: Path | None) -> dict:
    if state is not None:
        data = _read_report(state / "i3-recheck.json")
        if data:
            return data
    data = _read_report(root / "data" / "i3-recheck.json")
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
    if env_off("DOLIOS_I3_RECHECK"):
        return ["opt-out"]
    del _SPILL_REFUSED[:]
    del _SPILL_REPLACED[:]
    current = _as_pt(now)
    week = week_id(current)
    prior = _prior(root, state)
    prior_slugs = prior.get("slugs") if isinstance(prior.get("slugs"), dict) else {}
    if not prior_slugs and isinstance(prior.get("results"), list):
        for row in prior["results"]:
            if isinstance(row, dict) and isinstance(row.get("slug"), str):
                rebuilt = {
                    "failures": 0,
                    "status": row.get("status") or "working",
                    "demoted_by_recheck": False,
                }
                # A live-pid skip is not a weekly check. Copying the week
                # would hide the slug until next week.
                if row.get("status") != "skipped":
                    rebuilt["checked_week"] = prior.get("week")
                prior_slugs[row["slug"]] = rebuilt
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
    slug_state = {
        key: _coerce_prior_slug(value)
        for key, value in prior_slugs.items()
        if isinstance(value, dict)
    }
    cage_slugs = [
        path.stem for path, _card in due
        if row_is_cage(root, path.stem, checks.get(path.stem))
    ]
    cage: str | None = None
    check_off = env_off("DOLIOS_CAGE_CHECK")
    if check_off and cage_slugs:
        cage = "cage check off"
        lines.append("cage: cage-check-off")
    elif cage_slugs and not check_off:
        cage = _cage_reason(root, state)
        cage_code = "ok" if cage == "ok" else "flag-cage-down"
        lines.append(f"cage: {cage_code}")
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

    def _count_strike(item: dict) -> None:
        path = item["path"]
        card = item["card"]
        record = item["record"]
        slug = item["slug"]
        stage = item["stage"]
        failed_marker = item["failed_marker"]
        detail = item["detail"]
        label = item["label"]
        last_strike = _parse_stamp(record.get("last_strike"))
        if (
            force
            and last_strike is not None
            and (current - last_strike).total_seconds() < BACKOFF_S
        ):
            reason = "flag-backoff"
            receipt = _public_receipt(
                slug, week, item["exit"], "fail", reason, item["started"], item["finished"],
            )
            record["status"] = "flagged"
            record["reason"] = reason
            record["failure_class"] = label
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            record["failures"] = int(record.get("failures") or 0)
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append(_result_row(slug, "flagged", reason, label, receipt))
            lines.append(f"flag\t{slug}\t{reason}")
            return
        failures = int(record.get("failures") or 0) + 1
        reason = "demote-2of2" if failures >= STRIKE_LIMIT else "flag-failing-1of2"
        receipt = _public_receipt(
            slug, week, item["exit"], "fail", reason, item["started"], item["finished"],
        )
        record["failures"] = failures
        record["last_strike"] = _stamp(current)
        record["reason"] = reason
        record["failure_class"] = label
        record["last_checked"] = _stamp(current)
        record["checked_week"] = week
        if failures >= STRIKE_LIMIT and stage == "I3":
            card["integration_stage"] = "I2"
            card["recheck_failed"] = reason
            _record(card, root, "I3", "I2", "demote", reason)
            _write_json(path, card)
            record["status"] = "demoted"
            record["demoted_by_recheck"] = True
            _remember(slug_state, slug, record)
            results.append(_result_row(slug, "demoted", reason, label, receipt))
            lines.append(f"demote\t{slug}\t{reason}")
            return
        if failures >= STRIKE_LIMIT:
            record["status"] = "demoted"
            record["demoted_by_recheck"] = True
            if stage == "I2" and failed_marker != reason:
                card["recheck_failed"] = reason
                _write_json(path, card)
            _remember(slug_state, slug, record)
            results.append(_result_row(slug, "demoted", reason, label, receipt))
            lines.append(f"flag\t{slug}\t{reason}")
            return
        record["status"] = "flagged"
        record["demoted_by_recheck"] = False
        _remember(slug_state, slug, record)
        results.append(_result_row(slug, "flagged", reason, label, receipt))
        lines.append(f"flag\t{slug}\t{reason}")

    for path, card in due:
        slug = path.stem
        stage = card.get("integration_stage")
        failed_marker = card.get("recheck_failed") if isinstance(card.get("recheck_failed"), str) else ""
        record = dict(slug_state.get(slug) or {})
        raw = checks.get(slug, "none")
        cage_flag = row_is_cage(root, slug, raw)

        def flag(reason: str, status: str = "flagged", receipt: dict | None = None,
                 failure_class: str = "unknown", note: str = "") -> None:
            if note:
                _spill_raw(state, slug, note)
            record["status"] = status
            record["reason"] = reason
            record["failure_class"] = failure_class
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            record["failures"] = int(record.get("failures") or 0)
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append(_result_row(slug, status, reason, failure_class, receipt))
            if status == "flagged":
                lines.append(f"flag\t{slug}\t{reason}")

        if _lane_busy(state, slug):
            record["status"] = "skipped"
            record["reason"] = "skipped-live-pid"
            record["failure_class"] = "none"
            record.pop("checked_week", None)
            record.setdefault("failures", int(record.get("failures") or 0))
            record.setdefault("demoted_by_recheck", False)
            _remember(slug_state, slug, record)
            results.append(_result_row(slug, "skipped", "skipped-live-pid", "none", None))
            continue
        if top_refusal:
            code_name = "flag-unknown-key" if "unknown registry key" in top_refusal else "flag-refused"
            flag(code_name, failure_class="refused", note=top_refusal)
            continue
        unknown = _unknown_entry(raw)
        if unknown:
            flag("flag-unknown-key", failure_class="refused", note=unknown)
            continue
        if lock and slug in MODEL_SLUGS:
            flag("flag-outage-lock", failure_class="lock-held", note="lock held")
            continue
        if cage_flag and check_off:
            flag("cage-check-off", failure_class="cage-check-off", note="cage check off")
            continue
        if cage_flag and cage and cage not in {"ok", "unchecked"}:
            flag("flag-cage-down", failure_class="cage-down", note=cage)
            continue
        argv, _cage_bit, timeout, no_probe = _entry(checks, slug)
        if argv is None:
            flag("flag-no-probe", failure_class="none", note=no_probe or "no probe: no command registered")
            continue
        refusal = refused_argv.get(slug)
        if refusal:
            flag("flag-refused", failure_class="refused", note=refusal)
            continue
        started = _stamp(current)
        code, detail, raw_out = _run_argv(argv, root, timeout or default_timeout, env)
        _spill_raw(state, slug, raw_out)
        finished = _stamp(current)
        kind = _failure_class(code, detail)
        if kind == "pass":
            problem = receipt_problem(card, root, slug)
            reason = "ok-no-receipt" if problem else "ok"
            receipt = _public_receipt(slug, week, code, "pass", reason, started, finished)
            record["failures"] = 0
            record.pop("last_strike", None)
            record["demoted_by_recheck"] = False
            record["status"] = "working"
            record["reason"] = reason
            record["failure_class"] = "pass"
            record["last_checked"] = _stamp(current)
            record["checked_week"] = week
            _remember(slug_state, slug, record)
            if stage == "I2" and failed_marker:
                card["integration_stage"] = "I3"
                card.pop("recheck_failed", None)
                _record(card, root, stage, "I3", "promote", "ok")
                _write_json(path, card)
                lines.append(f"promote\t{slug}")
            elif failed_marker:
                card.pop("recheck_failed", None)
                _write_json(path, card)
            results.append(_result_row(slug, "working", reason, "pass", receipt))
            lines.append(f"working\t{slug}\t{reason}")
            continue
        if kind != "definite":
            reason = _outage_code(code, detail)
            receipt = _public_receipt(slug, week, code, "fail", reason, started, finished)
            flag(reason, receipt=receipt, failure_class=_outage_class(code, detail))
            continue
        pending.append({
            "path": path,
            "card": card,
            "record": record,
            "slug": slug,
            "stage": stage,
            "failed_marker": failed_marker,
            "exit": code,
            "started": started,
            "finished": finished,
            "detail": detail,
            "label": _definite_label(detail),
        })
    i3_slugs = [path.stem for path, card in selected if card.get("integration_stage") == "I3"]
    pending_slugs = {item["slug"] for item in pending}
    carried = _carried_failures(slug_state, pending_slugs, i3_slugs, current)
    sane = _env_sane()
    breaker = False
    outage_n = 0

    def _hold(item: dict, reason: str, klass: str) -> None:
        record = item["record"]
        slug = item["slug"]
        receipt = _public_receipt(
            slug, week, item["exit"], "fail", reason, item["started"], item["finished"],
        )
        record["status"] = "flagged"
        record["reason"] = reason
        record["failure_class"] = klass
        record["last_checked"] = _stamp(current)
        record["checked_week"] = week
        record["failures"] = int(record.get("failures") or 0)
        record.setdefault("demoted_by_recheck", False)
        _remember(slug_state, slug, record)
        results.append(_result_row(slug, "flagged", reason, klass, receipt))
        lines.append(f"flag\t{slug}\t{reason}")

    if not sane:
        breaker = True
        lines.append("outage\tflag-outage-env")
        outage_n = len(pending)
        for item in pending:
            _hold(item, "flag-outage-env", "env")
    elif _retry_cohort(pending, current, force):
        for item in pending:
            _count_strike(item)
    else:
        mass = _mass_reason(pending, len(i3_slugs), carried)
        if mass:
            reason, klass = mass
            breaker = True
            outage_n = len(pending)
            lines.append(f"outage\t{reason}")
            for item in pending:
                _hold(item, reason, klass)
        else:
            for item in pending:
                _count_strike(item)
    prior_runs = prior.get("outage_runs")
    outage_runs = (prior_runs if isinstance(prior_runs, int) and prior_runs > 0 else 0)
    outage_runs = outage_runs + 1 if breaker else 0
    if _SPILL_REFUSED:
        lines.append(f"ALERT i3-recheck spill-refused n={len(_SPILL_REFUSED)} first={_SPILL_REFUSED[0]}")
    if _SPILL_REPLACED:
        lines.append(f"ALERT i3-recheck spill-link-replaced n={len(_SPILL_REPLACED)} first={_SPILL_REPLACED[0]}")
    alert = "alert-persistent-mass-outage" if outage_runs >= 2 else ""
    if alert:
        lines.append(f"ALERT i3-recheck persistent-mass-outage runs={outage_runs}")
    by_slug: dict[str, dict] = {}
    if isinstance(prior.get("results"), list):
        for row in prior["results"]:
            if isinstance(row, dict) and isinstance(row.get("slug"), str):
                by_slug[row["slug"]] = _coerce_prior_result(row)
    for row in results:
        by_slug[row["slug"]] = row
    stored = [by_slug[key] for key in sorted(by_slug)]
    if state is not None:
        try:
            # Last gate before the committed file: free text cannot pass.
            report = {
                "week": week,
                "results": [_coerce_prior_result(row) for row in stored],
                "slugs": {key: _coerce_prior_slug(value) for key, value in slug_state.items()},
                "outage": outage_n,
                "outage_runs": outage_runs,
            }
            if alert:
                report["alert"] = alert
            _write_json(state / "i3-recheck.json", report)
        except OSError:
            lines.append("flag\tstate\tflag-state-write")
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
        raw_state = os.environ.get("DOLIOS_LOOP_STATE", "").strip()
        if raw_state:
            state = Path(raw_state).expanduser()
    force = args.force or os.environ.get("DOLIOS_I3_RECHECK_FORCE") == "1"
    try:
        for line in recheck(root, state, force):
            print(line)
    except Exception as exc:  # noqa: BLE001 - the loop must see a named failure
        _spill_raw(state, "recheck", f"{type(exc).__name__}: {exc}")
        sys.stderr.write("i3 recheck failed: flag-outage-unknown\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
