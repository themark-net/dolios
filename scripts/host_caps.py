#!/usr/bin/env python3
"""Host capability tags, tool-hidden runs, and host-not-supported verdicts.

A test that fails only because this host lacks a tool (pasta cannot exec,
bwrap missing, no systemd user bus) is not a code defect. Report it as
"host-not-supported" so a host gap is never scored as a FAIL. A tool that a
variant hides on purpose is different: there the failure is what a host
without the tool (an ubuntu CI shard) would see, so it stays FAIL.

  host_caps.py probe [--fast]                  JSON caps for this process
  host_caps.py run --hide bwrap[,pasta] [--mode fs|path] -- CMD...
  host_caps.py matrix [--variants a,b] [--root DIR] [--out FILE] MODULE...
  host_caps.py classify --rc N --log FILE      PASS | FAIL | host-not-supported

Hiding:
  path  PATH mirror without the tools. Code that looks a tool up by absolute
        path (integrate_main_check.BWRAP_PATHS) still finds it.
  fs    bwrap view of / with each tool path masked by /dev/null, plus that
        PATH mirror. A systemd-run shim on the mirror re-applies the same mask
        inside the transient user unit, so pregate_pasta_rerun.sh cannot
        escape the hide by starting a unit in the unmasked user manager.
        Side effect: bwrap sets no_new_privs=1 in the view (recorded in
        inner_caps). Needs a usable bwrap on the host, otherwise the variant
        is "variant-unavailable".

Exit: probe/run/classify 0 unless usage error (2); run returns the command's
rc; matrix 0 when no variant is FAIL, 1 when one is.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS = ("bwrap", "pasta", "user-bus")
TOOL_PATHS = {
    "bwrap": ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap"),
    "pasta": ("/usr/bin/pasta", "/bin/pasta", "/usr/local/bin/pasta", "/usr/bin/passt"),
}
# Failure text that means "this host lacks the tool", per capability.
SIGNATURES = {
    "pasta": (r"pasta cannot exec", r"pasta (?:is )?(?:not found|unavailable|missing)", r"AppArmor denial"),
    "bwrap": (r"bwrap sandbox unavailable", r"bwrap (?:is )?(?:not found|unavailable|missing)",
              r"No such file or directory: '/usr/bin/bwrap'"),
    "user-bus": (r"systemd-run --user unavailable", r"Failed to connect to (?:user )?bus",
                 r"Failed to start transient service unit"),
}
VARIANTS = {
    "host": {"hide": [], "mode": None},
    "env-hide": {"hide": [], "mode": None, "env": {"DOLIOS_TEST_HIDE_SANDBOX": "1"}},
    "path-hide-bwrap": {"hide": ["bwrap"], "mode": "path"},
    "fs-hide-bwrap": {"hide": ["bwrap"], "mode": "fs"},
    "fs-hide-pasta": {"hide": ["pasta"], "mode": "fs"},
}
# fs-hide-pasta is opt-in: the bwrap view sets no_new_privs, so a nested bwrap
# and pasta exec are lost too; on most hosts it reports variant-not-supported.
DEFAULT_VARIANTS = ("host", "env-hide", "path-hide-bwrap", "fs-hide-bwrap")
HIDDEN_ENV = "DOLIOS_HOST_CAPS_HIDDEN"  # set inside a variant: the tools hidden on purpose


def _run(argv: list[str], timeout: float = 20) -> int:
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=timeout).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 127


def _first_exec(cands) -> str | None:
    for cand in cands:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def no_new_privs() -> int | None:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("NoNewPrivs:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def probe(fast: bool = False) -> dict:
    """Caps of this process. fast skips the systemd-run round trip (bus = socket present)."""
    bwrap = _first_exec(TOOL_PATHS["bwrap"]) or shutil.which("bwrap")
    pasta = _first_exec(TOOL_PATHS["pasta"][:3]) or shutil.which("pasta")
    true = shutil.which("true") or "/usr/bin/true"
    bwrap_ok = bool(bwrap) and _run([bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--", true], 10) == 0
    pasta_ok = bool(pasta) and _run([pasta, "-q", "--no-udp", "--no-icmp", "-t", "none", "-u", "none",
                                     "--", true], 20) == 0
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    sock = os.path.join(runtime, "bus")
    sock_ok = os.path.exists(sock) and stat.S_ISSOCK(os.stat(sock).st_mode) if os.path.exists(sock) else False
    sdrun = shutil.which("systemd-run")
    if fast:
        bus_ok = bool(sdrun) and sock_ok
        bus_how = "socket"
    else:
        bus_ok = bool(sdrun) and sock_ok and _run([sdrun, "--user", "--pipe", "--wait", "--quiet",
                                                   "--collect", "--", true], 15) == 0
        bus_how = "systemd-run"
    caps = {
        "bwrap": {"path": bwrap, "usable": bwrap_ok},
        "pasta": {"path": pasta, "can_exec": pasta_ok},
        "user-bus": {"socket": sock_ok, "systemd_run": sdrun, "usable": bus_ok, "probe": bus_how},
        "no_new_privs": no_new_privs(),
        "env_hide_sandbox": os.environ.get("DOLIOS_TEST_HIDE_SANDBOX") == "1",
        "hidden_on_purpose": [t for t in os.environ.get(HIDDEN_ENV, "").split(",") if t],
    }
    caps["ok"] = {"bwrap": bwrap_ok, "pasta": pasta_ok, "user-bus": bus_ok}
    caps["tags"] = [f"{t}:{'ok' if caps['ok'][t] else 'missing'}" for t in TOOLS] + [f"nnp:{caps['no_new_privs']}"]
    return caps


# --- classification ---------------------------------------------------------
BLOCK_RE = re.compile(r"^(?:FAIL|ERROR): .*?(?=^(?:FAIL|ERROR): |^-{20,}\nRan |\Z)", re.M | re.S)


def failure_blocks(text: str) -> list[str]:
    return [m.group(0) for m in BLOCK_RE.finditer(text or "")]


def missing_caps(caps: dict) -> set[str]:
    """Caps the host lacks, minus the ones a variant hid on purpose."""
    purpose = set(caps.get("hidden_on_purpose") or [])
    return {t for t, ok in caps.get("ok", {}).items() if not ok and t not in purpose}


def block_cause(block: str, missing: set[str]) -> str | None:
    for tool in sorted(missing):
        if any(re.search(rx, block) for rx in SIGNATURES[tool]):
            return tool
    return None


# Failure text that means "the tool-hidden view changed something besides the
# hidden tool": bwrap sets no_new_privs=1, which denies pasta's exec under
# AppArmor and sends pregate_pasta_rerun.sh down its MUST_RUN branch.
COLLATERAL_SIGNATURES = (r"no_new_privs", r"AppArmor", r"DOLIOS_SANDBOX_MUST_RUN",
                         r"sandbox self-test fails", r"via systemd-run --user")


def collateral_caps(caps: dict, host: dict) -> set[str]:
    out = missing_caps(caps) - missing_caps(host)
    if caps.get("no_new_privs") == 1 and host.get("no_new_privs") == 0:
        out.add("nnp")
    return out


def classify(rc: int, text: str, caps: dict, host: dict | None = None) -> dict:
    """PASS on rc 0. host-not-supported when every failure block names a tool
    this host lacks (not hidden on purpose). FAIL otherwise, including a
    non-zero rc with no parseable failure block (fail closed).

    host: the caps outside a tool-hidden view. When the view lost more than
    the hidden tool (collateral, e.g. no_new_privs) and a failure block shows
    that collateral, the result is variant-not-supported: the view cannot
    model a host that lacks only that tool, so it is neither PASS nor FAIL."""
    if rc == 0:
        return {"status": "PASS", "host_missing": []}
    blocks = failure_blocks(text)
    if host is not None:
        coll = collateral_caps(caps, host)
        hit = [b for b in blocks if any(re.search(rx, b) for rx in COLLATERAL_SIGNATURES)
               or block_cause(b, coll - {"nnp"})]
        if coll and hit:
            return {"status": "variant-not-supported", "host_missing": [], "collateral": sorted(coll),
                    "blocks": len(blocks), "collateral_blocks": len(hit)}
    miss = missing_caps(caps)
    causes = [block_cause(b, miss) for b in blocks]
    if blocks and all(causes):
        return {"status": "host-not-supported", "host_missing": sorted(set(causes)), "blocks": len(blocks)}
    return {"status": "FAIL", "host_missing": sorted({c for c in causes if c}), "blocks": len(blocks),
            "unexplained_blocks": sum(1 for c in causes if not c)}


# --- tool-hidden environments -----------------------------------------------
SHIM = """#!{py}
# Generated by host_caps.py: systemd-run that keeps the tool-hidden view.
import os, sys
REAL = {real!r}
MASK = {mask!r}
BWRAP = {bwrap!r}
args = sys.argv[1:]
if "--" in args:
    i = args.index("--")
    # systemd-run resolves the executable in this (masked) view, so start the
    # unit with /bin/sh, which execs the real bwrap path in the unmasked unit.
    args = (args[:i + 1] + ["/bin/sh", "-c", 'exec "$0" "$@"', BWRAP, "--dev-bind", "/", "/"]
            + MASK + ["--"] + args[i + 1:])
os.execv(REAL, [REAL] + args)
"""


def path_mirror(dest: Path, hide: list[str], path: str) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    names = set(hide)
    if "pasta" in names:
        names.add("passt")
    for d in path.split(os.pathsep):
        if not d or not os.path.isdir(d):
            continue
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            continue
        for b in entries:
            src = os.path.join(d, b)
            link = dest / b
            if b in names or link.exists() or link.is_symlink() or os.path.isdir(src) or not os.access(src, os.X_OK):
                continue
            link.symlink_to(src)
    return dest


def mask_args(hide: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for tool in hide:
        for cand in TOOL_PATHS.get(tool, ()):
            if not os.path.exists(cand):
                continue
            real = os.path.realpath(cand)
            if real in seen:
                continue
            seen.add(real)
            out += ["--ro-bind", "/dev/null", real]
    return out


def hidden_env(hide: list[str], mode: str, scratch: Path, base: dict | None = None):
    """(argv prefix, env) that run a command with the tools hidden; None prefix = unavailable."""
    env = dict(base if base is not None else os.environ)
    env[HIDDEN_ENV] = ",".join(hide)
    mirror = path_mirror(scratch / "path", hide, env.get("PATH", ""))
    env["PATH"] = str(mirror)
    if mode == "path":
        return [], env
    bwrap = _first_exec(TOOL_PATHS["bwrap"]) or shutil.which("bwrap")
    if not bwrap or _run([bwrap, "--dev-bind", "/", "/", "--", shutil.which("true") or "/usr/bin/true"], 10) != 0:
        return None, env
    mask = mask_args(hide)
    real_sd = shutil.which("systemd-run", path=os.environ.get("PATH", ""))
    if real_sd:
        shim = mirror / "systemd-run"
        if shim.exists() or shim.is_symlink():
            shim.unlink()
        shim.write_text(SHIM.format(py=sys.executable, real=real_sd, mask=mask, bwrap=bwrap), encoding="utf-8")
        shim.chmod(0o755)
    return [bwrap, "--dev-bind", "/", "/", *mask, "--"], env


# --- unittest matrix ------------------------------------------------------------
def _parse(txt: str) -> dict:
    ran = re.findall(r"^Ran (\d+) test", txt, re.M)
    return {"ran": int(ran[-1]) if ran else 0,
            "ok": len(re.findall(r"\.\.\. ok$", txt, re.M)),
            "fail": len(re.findall(r"\.\.\. (?:FAIL|ERROR)$", txt, re.M)),
            "skipped": len(re.findall(r"\.\.\. skipped", txt)),
            "failing": re.findall(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", txt, re.M)[:10],
            "fail_messages": [x[:300] for x in re.findall(r"^(\w*(?:Error|Exception)\b.*)$", txt, re.M)][:6],
            "skip_reasons": sorted(set(re.findall(r"\.\.\. skipped '([^']{0,120})", txt)))[:6]}


def run_variant(name: str, modules: list[str], root: Path, scratch: Path, timeout: int,
                host: dict | None = None) -> dict:
    spec = VARIANTS[name]
    vdir = scratch / name
    (vdir / "tmp").mkdir(parents=True, exist_ok=True)
    base = dict(os.environ)
    base.pop("DOLIOS_TEST_HIDE_SANDBOX", None)
    base.update(spec.get("env", {}))
    base["TMPDIR"] = str(vdir / "tmp")
    base["PYTHONDONTWRITEBYTECODE"] = "1"
    if spec["hide"]:
        prefix, env = hidden_env(spec["hide"], spec["mode"], vdir, base)
    else:
        prefix, env = [], base
    row = {"variant": name, "hide": spec["hide"], "mode": spec["mode"]}
    if prefix is None:
        row.update(status="variant-unavailable", reason="no usable bwrap to build the fs view")
        return row
    me = os.path.abspath(__file__)
    try:
        inner = subprocess.run(prefix + [sys.executable, me, "probe", "--fast"], env=env, cwd=root,
                               capture_output=True, text=True, timeout=60)
        row["inner_caps"] = json.loads(inner.stdout) if inner.returncode == 0 else {"error": inner.stderr[-300:]}
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        row["inner_caps"] = {"error": str(exc)[:300]}
    t0 = time.time()
    try:
        p = subprocess.run(prefix + [sys.executable, "-m", "unittest", "-v", *modules], env=env, cwd=root,
                           capture_output=True, text=True, timeout=timeout)
        rc, txt = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        rc, txt = 124, "timeout"
    row.update(rc=rc, seconds=round(time.time() - t0, 1), **_parse(txt))
    caps = row["inner_caps"] if "ok" in row.get("inner_caps", {}) else {"ok": {}}
    row.update(classify(rc, txt, caps, host if spec["mode"] == "fs" else None))
    leaked = ineffective_hide(spec["hide"], spec["mode"], caps)
    if row.get("status") == "FAIL" and leaked:
        # The PATH hide did not remove the tool (code finds it by absolute path), so the
        # failure comes from the PATH change alone and says nothing about a host without it.
        row.update(status="variant-not-supported", hide_ineffective=leaked)
    if spec["hide"] and "ok" in caps:
        row["hide_effective"] = all(not caps["ok"].get(t, False) or t == "user-bus" for t in spec["hide"])
    row["tail"] = txt[-1500:]
    return row


def ineffective_hide(hide: list[str], mode: str | None, caps: dict) -> list[str]:
    """Tools a PATH-only hide left usable (absolute-path lookup). fs hides are not judged here."""
    if mode != "path":
        return []
    return [t for t in hide if caps.get("ok", {}).get(t)]


def matrix_verdict(rows: list[dict]) -> str:
    """FAIL if any variant FAILs. Otherwise host-not-supported if the host run
    (or every run) could not judge. variant-not-supported and
    variant-unavailable rows never decide the verdict."""
    st = [r.get("status") for r in rows]
    if "FAIL" in st:
        return "FAIL"
    if "host-not-supported" in st:
        return "host-not-supported"
    return "PASS" if "PASS" in st else "host-not-supported"


def matrix(modules: list[str], root: Path, variants: list[str], timeout: int = 600) -> dict:
    host = probe(fast=False)
    with tempfile.TemporaryDirectory(prefix="hc-", dir=os.environ.get("TMPDIR") or None) as td:
        rows = [run_variant(v, modules, root, Path(td), timeout, host) for v in variants]
    return {"host_caps": host, "modules": modules, "variants": rows, "verdict": matrix_verdict(rows),
            "env_divergence": len({r.get("rc") for r in rows if "rc" in r}) > 1}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe"); p.add_argument("--fast", action="store_true")
    r = sub.add_parser("run"); r.add_argument("--hide", required=True); r.add_argument("--mode", default="fs", choices=("fs", "path"))
    r.add_argument("command", nargs=argparse.REMAINDER)
    m = sub.add_parser("matrix"); m.add_argument("--variants", default=",".join(DEFAULT_VARIANTS))
    m.add_argument("--root", type=Path, default=Path.cwd()); m.add_argument("--out", type=Path)
    m.add_argument("--timeout", type=int, default=600); m.add_argument("modules", nargs="+")
    c = sub.add_parser("classify"); c.add_argument("--rc", type=int, required=True); c.add_argument("--log", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "probe":
        print(json.dumps(probe(fast=a.fast), sort_keys=True))
        return 0
    if a.cmd == "classify":
        print(classify(a.rc, a.log.read_text(encoding="utf-8", errors="replace"), probe(fast=False))["status"])
        return 0
    if a.cmd == "run":
        hide = [t for t in a.hide.split(",") if t]
        bad = [t for t in hide if t not in ("bwrap", "pasta")]
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        if bad or not cmd:
            print(f"usage: --hide takes bwrap,pasta and needs -- CMD (got {bad or 'no command'})", file=sys.stderr)
            return 2
        with tempfile.TemporaryDirectory(prefix="hc-run-") as td:
            prefix, env = hidden_env(hide, a.mode, Path(td))
            if prefix is None:
                print("variant-unavailable: no usable bwrap to build the fs view", file=sys.stderr)
                return 2
            return subprocess.run(prefix + cmd, env=env).returncode
    bad = [v for v in a.variants.split(",") if v not in VARIANTS]
    if bad:
        print(f"unknown variant(s) {bad}; valid: {sorted(VARIANTS)}", file=sys.stderr)
        return 2
    doc = matrix(a.modules, a.root.resolve(), a.variants.split(","), a.timeout)
    text = json.dumps(doc, indent=1, sort_keys=True)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n", encoding="utf-8")
    for row in doc["variants"]:
        print(f"{row['variant']}: {row.get('status')} rc={row.get('rc')} ran={row.get('ran')} "
              f"skipped={row.get('skipped')} missing={row.get('host_missing')} nnp={row.get('inner_caps', {}).get('no_new_privs')}")
    print(f"verdict: {doc['verdict']}")
    return 1 if doc["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
