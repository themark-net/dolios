"""Detect which optional flags the installed opencode accepts.

Older opencode builds (for example v2.6.6) reject "opencode run --pure" and
"--variant" with "Unrecognized flag". Callers ask here and only pass a flag
the binary lists in its help, so the harness works with either build without
changing the installed opencode.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

_CACHE: dict[tuple, tuple[frozenset[str], str]] = {}


def _run(argv: list[str]) -> str:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (proc.stdout or "") + (proc.stderr or "")


def _lists_run_subcommand(top: str) -> bool:
    """True when top-level help is a real CLI listing that has a run subcommand.

    opencode 1.18.x prints "Commands:" with lines like "opencode run [message..]";
    v2.x prints "SUBCOMMANDS" / "OpenCode command line". Test stubs print a usage
    line or nothing, and must not be asked for run --help (they act as the agent).
    """
    if "SUBCOMMANDS" in top or "OpenCode command line" in top:
        return True
    if re.search(r"(?mi)^\s*commands:\s*$", top):
        return True
    return bool(re.search(r"(?m)^\s+(?:\S*opencode\s+)?run(?:\s|$|\s*\[)", top))


def run_help_text(binary: str) -> str:
    """Help text for opencode run, without starting an agent.

    Test stubs often act as the agent on any run argv, so first ask
    <binary> --help. Only a real CLI (top-level help lists its commands, including run) is
    then asked for run --help, where its run flags are listed.
    """
    top = _run([binary, "--help"])
    if _lists_run_subcommand(top):
        run_help = _run([binary, "run", "--help"])
        if run_help.strip():
            return run_help
    return top


def _probe(binary: str) -> tuple[frozenset[str], str]:
    try:
        st = Path(binary).stat()
        key = (str(binary), st.st_mtime_ns, st.st_size)
    except OSError:
        key = (str(binary), 0, 0)
    if key not in _CACHE:
        text = run_help_text(binary)
        flags = frozenset(re.findall(r"(?<![\w-])--[a-z][a-z0-9-]*", text))
        if not flags and "FLAGS" not in text:
            # Help unreadable: keep the historical flags.
            flags = frozenset({"--pure", "--variant", "--model"})
        _CACHE[key] = (flags, text)
    return _CACHE[key]


def supported_run_flags(binary: str) -> frozenset[str]:
    return _probe(binary)[0]


def opencode_run_argv(binary: str, model: str, variant: str, prompt: str, *, extra: list[str] | None = None) -> list[str]:
    """opencode run argv; --pure and --variant only when the binary lists them.

    When --variant is not supported but the model flag documents the
    provider/model#variant form, a non-default variant is passed that way.
    """
    flags, text = _probe(binary)
    cmd = [binary, "run"]
    if "--pure" in flags:
        cmd.append("--pure")
    cmd += list(extra or [])
    spec = "ollama/%s" % model
    if "--variant" in flags:
        cmd += ["--model", spec, "--variant", variant]
    else:
        if variant and variant != "none" and "model#variant" in text:
            spec = "%s#%s" % (spec, variant)
        cmd += ["--model", spec]
    cmd.append(prompt)
    return cmd
