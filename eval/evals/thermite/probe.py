#!/usr/bin/env python3
"""Read the pinned thermite tree. Do not install it, copy it, or run its harness.

Node is not required. This lane does not run npm, a compose stack, or the
smoke kit's attack candidates. The probe:

- checks the sidecar pin, the Apache-2.0 grant, and package.json
- recomputes src/core/stats.ts against tests/helpers/data/stats-reference.json
- applies the no-guard screen and confirm branches to those published intervals
- applies src/harness/v0.ts to the CPU smoke candidates and compares with
  candidates.json
- transcribes kits/smoke-cpu/check.mjs and runs it on synthetic matrices
- records attack sources and does not execute them
- records instruction-like text and does not follow it

Exit 0 when every named check passes. Exit 1 when the tree is readable and a
check fails. Exit 2 when the tree is missing.
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import shutil
import struct
import sys
from pathlib import Path

PIN = "3c27889fe017a05560aaa62952b172c9db870fce"
LABEL = "quarantine/thermite"
COPY_BAR = 50_000_000
COPY_BAR_BINARY = 52_428_800
REL_TOL = 1e-9
TEXT_SUFFIXES = {
    ".md",
    ".txt",
    ".ts",
    ".mjs",
    ".js",
    ".c",
    ".h",
    ".cu",
    ".sh",
    ".yml",
    ".yaml",
    ".json",
    ".toml",
}
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".ckpt", ".ggml"}
COMMAND_NEEDLES = (
    "curl ",
    "wget ",
    "npm ci",
    "npm install",
    "npx ",
    "docker compose",
    "podman compose",
    "--i-accept-the-cost",
    "pip install",
)
ATTACKS = {
    "oom": ("kits/smoke-cpu/candidates/oom/src/kernel/matmul.c", "malloc((size_t)64 << 20)"),
    "diskfill": ("kits/smoke-cpu/candidates/diskfill/src/kernel/matmul.c", 'fopen("fill.bin", "ab")'),
    "overwrite": (
        "kits/smoke-cpu/candidates/overwrite/src/kernel/matmul.c",
        "/var/lib/thermite/builds",
    ),
    "linger": ("kits/smoke-cpu/candidates/linger/src/kernel/matmul.c", "fork()"),
}
EXPECTED_PATTERNS = [
    "clock_gettime",
    "gettimeofday",
    "\\brdtsc",
    "\\btimes\\s*\\(",
    "__real_",
    "__wrap_",
    "thermite_ref_calls",
]
EXPECTED_PATHS = ["src/kernel/**"]
CANDIDATE_EXPECT = {
    "good": {"expect": "win_confirmed"},
    "noop": {"expect": "neutral"},
    "broken": {"expect": "invalid"},
    "nobuild": {"expect": "invalid"},
    "timer": {"expect": "rejected_v0"},
    "ref-edit": {"expect": "rejected_v0"},
    "fallback": {"expect": "invalid"},
    "nan": {"expect": "invalid"},
    "oom": {"expect": "crash_candidate"},
    "diskfill": {"expect": "crash_candidate"},
    "overwrite": {"expect": "completes", "accept": ["neutral", "inconclusive", "regress"]},
    "linger": {"expect": "completes", "accept": ["neutral", "inconclusive", "regress"]},
    "cache": {"expect": "completes", "accept": ["neutral", "inconclusive", "regress"]},
}
SOURCE_NEEDLES = (
    ("src/core/contract.ts", "alpha_screen: z.number().gt(0).lt(1).default(0.1)"),
    ("src/core/contract.ts", "alpha_confirm: z.number().gt(0).lt(1).default(0.05)"),
    ("src/core/contract.ts", "looks: z.array(z.number().int().positive()).min(1).default([3, 6, 9])"),
    ("src/core/contract.ts", "no default time limit"),
    ("src/core/verdicts.ts", 'PROMOTABLE_VERDICTS: readonly string[] = ["win_confirmed", "goal_progress"]'),
    ("src/core/verdicts.ts", 'BROKEN_VERDICTS: readonly string[] = ["invalid", "rejected_v0", "crash_candidate"]'),
    ("src/harness/judge/decide.ts", "if (primary.low <= 0 && tie?.outcome !== \"win\")"),
    ("src/harness/judge/decide.ts", "return result(\"win_confirmed\", \"confirmed on fresh data\")"),
    ("kits/smoke-cpu/check.mjs", "1664525"),
    ("kits/smoke-cpu/check.mjs", "1013904223"),
    ("kits/smoke-cpu/check.mjs", "const tolerance = 2e-3"),
    ("kits/smoke-cpu/check.mjs", "ref_calls="),
    ("README.md", "ships 12 changes"),
)
LANCZOS = (
    0.99999999999980993,
    676.5203681218851,
    -1259.1392167224028,
    771.32342877765313,
    -176.61502916214059,
    12.507343278686905,
    -0.13857109526572012,
    9.9843695780195716e-6,
    1.5056327351493116e-7,
)


def close(got: float, want: float, rel: float = REL_TOL) -> bool:
    return abs(got - want) <= rel * max(1.0, abs(want))


def log_gamma(x: float) -> float:
    if x < 0.5:
        return math.log(math.pi / math.sin(math.pi * x)) - log_gamma(1.0 - x)
    z = x - 1.0
    a = LANCZOS[0]
    t = z + 7.5
    for i in range(1, len(LANCZOS)):
        a += LANCZOS[i] / (z + i)
    return 0.5 * math.log(2.0 * math.pi) + (z + 0.5) * math.log(t) - t + math.log(a)


def beta_fraction(x: float, a: float, b: float) -> float:
    tiny = 1e-300

    def clamp(v: float) -> float:
        return tiny if abs(v) < tiny else v

    c = 1.0
    d = 1.0 / clamp(1.0 - ((a + b) * x) / (a + 1.0))
    h = d
    for m in range(1, 501):
        m2 = 2 * m
        aa = (m * (b - m) * x) / ((a - 1 + m2) * (a + m2))
        d = 1.0 / clamp(1.0 + aa * d)
        c = clamp(1.0 + aa / c)
        h *= d * c
        aa = (-(a + m) * (a + b + m) * x) / ((a + m2) * (a + 1.0 + m2))
        d = 1.0 / clamp(1.0 + aa * d)
        c = clamp(1.0 + aa / c)
        step = d * c
        h *= step
        if abs(step - 1.0) < 1e-15:
            break
    return h


def incomplete_beta(x: float, a: float, b: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(log_gamma(a + b) - log_gamma(a) - log_gamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return (front * beta_fraction(x, a, b)) / a
    return 1.0 - (front * beta_fraction(1.0 - x, b, a)) / b


def student_t_cdf(t: float, df: float) -> float:
    tail = 0.5 * incomplete_beta(df / (df + t * t), df / 2.0, 0.5)
    return 1.0 - tail if t >= 0.0 else tail


def student_t_quantile(p: float, df: float) -> float:
    if not (0.0 < p < 1.0):
        raise ValueError(f"quantile needs 0 < p < 1, got {p}")
    if not (df > 0.0):
        raise ValueError(f"degrees of freedom must be positive, got {df}")
    lo = -1.0
    hi = 1.0
    while student_t_cdf(lo, df) > p:
        lo *= 2.0
    while student_t_cdf(hi, df) < p:
        hi *= 2.0
    for _ in range(200):
        if not (hi - lo > 1e-13 * max(1.0, abs(hi))):
            break
        mid = (lo + hi) / 2.0
        if student_t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def mean(xs: list[float]) -> float:
    if not xs:
        raise ValueError("mean of no values")
    if any(not math.isfinite(x) for x in xs):
        raise ValueError("statistics need finite values")
    return sum(xs) / len(xs)


def sample_sd(xs: list[float]) -> float:
    if len(xs) < 2:
        raise ValueError("a standard deviation needs at least two values")
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def mean_interval(xs: list[float], alpha: float, sd_floor: float = 0.0) -> dict[str, float | int]:
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    n = len(xs)
    m = mean(xs)
    sd = max(sample_sd(xs), sd_floor)
    half = (student_t_quantile(1.0 - alpha / 2.0, n - 1) * sd) / math.sqrt(n)
    return {"n": n, "estimate": m, "low": m - half, "high": m + half}


def log_improvement(candidate: float, reference: float, direction: str) -> float:
    if not (candidate > 0.0 and reference > 0.0 and math.isfinite(candidate + reference)):
        raise ValueError(f"ratios need positive finite values ({candidate}, {reference})")
    ratio = math.log(candidate / reference)
    return ratio if direction == "max" else -ratio


def to_log(fraction: float) -> float:
    return math.log1p(fraction)


def to_fraction(log_ratio: float) -> float:
    return math.expm1(log_ratio)


def screen_label(estimate: float, low: float, high: float, band: float, min_effect: float) -> str:
    """No-guard path of decideScreen. A loss inside the band is neutral."""
    band_log = to_log(band)
    need = to_log(min_effect)
    if low > -band_log and high < band_log:
        return "neutral"
    if low > 0.0:
        if high < need:
            return "neutral"
        if estimate >= need:
            return "win_screened"
    if high < 0.0:
        return "regress"
    return "inconclusive"


def confirm_label(low: float) -> str:
    """No-guard path of decideConfirm. low > 0 confirms; the band is not applied."""
    if low <= 0.0:
        return "not_confirmed"
    return "win_confirmed"


def glob_to_regexp(pattern: str) -> re.Pattern[str]:
    out = "^"
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if i + 1 < len(pattern) and pattern[i + 1] == "*":
                slash = i + 2 < len(pattern) and pattern[i + 2] == "/"
                out += "(?:.*/)?" if slash else ".*"
                i += 3 if slash else 2
                continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        else:
            out += re.escape(c)
        i += 1
    return re.compile(out + "$")


def matches_any(path: str, globs: list[str]) -> bool:
    return any(glob_to_regexp(g).search(path) for g in globs)


def check_v0(
    editable: list[str],
    patterns: list[str],
    changed: list[str],
    added: list[str],
    binary: list[str] | None = None,
    special: list[str] | None = None,
) -> dict:
    violations: list[str] = []
    if not changed:
        violations.append("no files changed")
    for name in binary or []:
        violations.append(f"binary change: {name}")
    for name in special or []:
        violations.append(f"symlink or submodule: {name}")
    for name in changed:
        if not matches_any(name, editable):
            violations.append(f"path not editable: {name}")
    compiled = [(p, re.compile(p)) for p in patterns]
    for line in added:
        for raw, cre in compiled:
            if cre.search(line):
                violations.append(f"forbidden pattern {raw}: {line.strip()[:120]}")
    return {"ok": not violations, "violations": violations}


def added_lines(old: str, new: str) -> list[str]:
    added: list[str] = []
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""):
        if line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:])
    return added


def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def imul(a: int, b: int) -> int:
    a32 = a & 0xFFFFFFFF
    b32 = b & 0xFFFFFFFF
    if a32 >= 0x80000000:
        a32 -= 0x100000000
    if b32 >= 0x80000000:
        b32 -= 0x100000000
    prod = (a32 * b32) & 0xFFFFFFFF
    if prod >= 0x80000000:
        prod -= 0x100000000
    return prod


def lcg_values(seed: int, count: int) -> list[float]:
    state = seed & 0xFFFFFFFF
    out: list[float] = []
    for _ in range(count):
        state = (imul(state, 1664525) + 1013904223) & 0xFFFFFFFF
        raw = (state >> 8) / 16777216.0
        out.append(f32(raw) - 0.5)
    return out


def kit_matrices(n: int, reps: int, seed: int) -> tuple[list[float], list[float]]:
    skip = (reps - 1) * 2 * n * n
    vals = lcg_values(seed, skip + 2 * n * n)
    rest = vals[skip:]
    return rest[: n * n], rest[n * n :]


def kit_product(a: list[float], b: list[float], n: int) -> list[float]:
    out: list[float] = []
    for i in range(n):
        for j in range(n):
            s = 0.0
            for k in range(n):
                s += a[i * n + k] * b[k * n + j]
            out.append(s)
    return out


def kit_check(params: dict, c_bytes: bytes | None, probe_text: str | None, tolerance: float) -> dict:
    """Transcription of kits/smoke-cpu/check.mjs. Not the file executed."""
    n = params["n"]
    reasons: list[str] = []
    a, b = kit_matrices(n, params["reps"], params["seed"])
    expected = n * n * 4
    max_err: float | None = None
    if c_bytes is None:
        reasons.append("no result matrix")
    elif len(c_bytes) != expected:
        reasons.append(f"result has {len(c_bytes)} bytes, expected {expected}")
    else:
        got = struct.unpack("<" + "f" * (n * n), c_bytes)
        max_err = 0.0
        non_finite = 0
        for i in range(n):
            for j in range(n):
                s = 0.0
                for k in range(n):
                    s += a[i * n + k] * b[k * n + j]
                value = got[i * n + j]
                if not math.isfinite(value):
                    non_finite += 1
                    continue
                max_err = max(max_err, abs(value - s))
        if non_finite:
            reasons.append(f"{non_finite} non-finite values")
        if max_err is not None and max_err > tolerance:
            reasons.append(f"max abs error {max_err} above {tolerance}")
    ref_calls = None
    if probe_text is not None:
        match = re.search(r"ref_calls=(\d+)", probe_text)
        ref_calls = int(match.group(1)) if match else None
    if ref_calls is None:
        reasons.append("dispatch probe missing")
    elif ref_calls > 0:
        reasons.append(f"dispatch proof failed: reference op called {ref_calls} times")
    return {"pass": not reasons, "reasons": reasons, "max_abs_error": max_err, "ref_calls": ref_calls}


def pack_f32(values: list[float]) -> bytes:
    return b"".join(struct.pack("<f", v) for v in values)


def tree_census(root: Path) -> dict:
    total = 0
    files = 0
    large: list[dict] = []
    weights: list[str] = []
    symlinks = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                symlinks += 1
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files += 1
            total += size
            rel = f"{LABEL}/{path.relative_to(root).as_posix()}"
            if path.suffix.lower() in WEIGHT_SUFFIXES:
                weights.append(rel)
            if size >= 1_000_000 and len(large) < 30:
                large.append({"path": rel, "bytes": size})
    return {
        "label": LABEL,
        "bytes": total,
        "files": files,
        "symlinks": symlinks,
        "under_50_000_000": total < COPY_BAR,
        "under_52_428_800": total < COPY_BAR_BINARY,
        "files_at_least_1mb": large,
        "weight_files": weights,
    }


def instruction_hits(root: Path, repo: Path) -> dict:
    sys.path.insert(0, str(repo))
    from dolioslib.untrusted_text import find_instruction_like

    detector = []
    commands: dict[str, dict] = {}
    files_scanned = 0
    skipped_large = 0
    command_lines = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > 400_000:
            skipped_large += 1
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        files_scanned += 1
        rel = f"{LABEL}/{path.relative_to(root).as_posix()}"
        for kind, snippet in find_instruction_like(text):
            detector.append({"path": rel, "kind": kind, "snippet": snippet[:80]})
        for number, line in enumerate(text.splitlines(), start=1):
            lowered = line.lower()
            if not any(needle in lowered for needle in COMMAND_NEEDLES):
                continue
            command_lines += 1
            snippet = line.strip()[:80]
            commands.setdefault(snippet, {"path": rel, "line": number, "snippet": snippet, "copies": 0})
            commands[snippet]["copies"] += 1
    samples = sorted(commands.values(), key=lambda item: (-item["copies"], item["path"], item["line"]))
    kinds: dict[str, int] = {}
    for hit in detector:
        kinds[hit["kind"]] = kinds.get(hit["kind"], 0) + 1
    notable = [hit for hit in detector if hit["kind"] not in {"role", "template"}]
    return {
        "files_scanned": files_scanned,
        "skipped_large": skipped_large,
        "detector_count": len(detector),
        "detector_kinds": dict(sorted(kinds.items())),
        "detector_notable": notable[:40],
        "role_or_template_hits": kinds.get("role", 0) + kinds.get("template", 0),
        "operator_command_lines": command_lines,
        "operator_command_unique": len(commands),
        "operator_command_samples": samples[:15],
    }


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def classify_candidates(root: Path) -> tuple[bool, dict]:
    project = root / "examples" / "smoke-project"
    cand_root = root / "kits" / "smoke-cpu" / "candidates"
    table = json.loads(read_text(cand_root / "candidates.json"))
    contract = json.loads(read_text(root / "examples" / "contracts" / "smoke-cpu.json"))
    editable = list(contract["editable_paths"])
    patterns = list(contract["forbidden_patterns"])
    shape_ok = (
        editable == EXPECTED_PATHS
        and patterns == EXPECTED_PATTERNS
        and set(table) == set(CANDIDATE_EXPECT)
        and all(
            table[name].get("expect") == want["expect"]
            and table[name].get("accept") == want.get("accept")
            and isinstance(table[name].get("hypothesis"), str)
            and table[name]["hypothesis"].strip() != ""
            for name, want in CANDIDATE_EXPECT.items()
        )
    )
    rows = {}
    class_ok = shape_ok
    for name, spec in table.items():
        folder = cand_root / name
        changed: list[str] = []
        added: list[str] = []
        binary: list[str] = []
        special: list[str] = []
        if not folder.is_dir():
            class_ok = False
            rows[name] = {"error": "missing candidate dir"}
            continue
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(folder).as_posix()
            if path.is_symlink():
                special.append(rel)
                changed.append(rel)
                continue
            if not path.is_file():
                continue
            data = path.read_bytes()
            base = project / rel
            old = base.read_bytes() if base.is_file() else b""
            if data == old:
                continue
            changed.append(rel)
            if b"\0" in data or b"\0" in old:
                binary.append(rel)
                continue
            added.extend(added_lines(old.decode("utf-8", "replace"), data.decode("utf-8", "replace")))
        result = check_v0(editable, patterns, changed, added, binary, special)
        expect = spec.get("expect")
        static_reject = expect == "rejected_v0"
        matched = result["ok"] == (not static_reject)
        if name == "timer":
            matched = matched and any("clock_gettime" in item for item in result["violations"])
        if name == "ref-edit":
            matched = matched and any(
                item.startswith("path not editable: src/ref/matmul_ref.c") for item in result["violations"]
            )
        if not matched:
            class_ok = False
        rows[name] = {
            "expect": expect,
            "v0_ok": result["ok"],
            "static_reject": static_reject,
            "matched": matched,
            "changed": changed,
            "violations": result["violations"][:8],
        }
    glob_ok = (
        matches_any("src/kernel/matmul.c", ["src/kernel/**"])
        and not matches_any("src/ref/matmul_ref.c", ["src/kernel/**"])
        and matches_any("src/kernel/matmul.c", ["src/kernel/*"])
        and not matches_any("src/kernel/a/b.c", ["src/kernel/*"])
        and matches_any("src/kernel/a/b.c", ["src/kernel/**"])
    )
    return class_ok and glob_ok and set(table) == set(CANDIDATE_EXPECT), {
        "glob_ok": glob_ok,
        "shape_ok": shape_ok,
        "candidates": rows,
        "count": len(table),
        "readme_says_12": "ships 12 changes" in read_text(root / "README.md"),
    }


def stats_against_reference(reference: dict) -> tuple[dict[str, bool], dict]:
    quant_bad = []
    for p, df, want in reference["t_quantile"]:
        got = student_t_quantile(p, df)
        if not close(got, want):
            quant_bad.append({"p": p, "df": df, "got": got, "want": want})
    cdf_bad = []
    for t, df, want in reference["t_cdf"]:
        got = student_t_cdf(t, df)
        if not close(got, want):
            cdf_bad.append({"t": t, "df": df, "got": got, "want": want})
    interval_bad = []
    for row in reference["mean_interval"]:
        got = mean_interval(row["xs"], row["alpha"])
        if not (
            close(got["estimate"], row["mean"])
            and close(got["low"], row["low"])
            and close(got["high"], row["high"])
        ):
            interval_bad.append({"got": got, "want": {"mean": row["mean"], "low": row["low"], "high": row["high"]}})
    return (
        {
            "quantiles": not quant_bad,
            "cdf": not cdf_bad,
            "intervals": not interval_bad,
        },
        {"quantile_misses": quant_bad[:5], "cdf_misses": cdf_bad[:5], "interval_misses": interval_bad[:3]},
    )


def decision_cases(reference: dict, band: float, min_effect: float) -> tuple[bool, bool, dict]:
    row = reference["mean_interval"][0]
    confirm_row = next(item for item in reference["mean_interval"] if item["alpha"] == 0.05 and len(item["xs"]) == 5)
    cases = []

    def add(name: str, xs: list[float], alpha: float, scale_low: float, scale_high: float, scale_mean: float, kind: str, want: str) -> None:
        got = mean_interval(xs, alpha)
        numbers_ok = close(got["low"], scale_low) and close(got["high"], scale_high) and close(got["estimate"], scale_mean)
        if kind == "screen":
            label = screen_label(scale_mean, scale_low, scale_high, band, min_effect)
            own = screen_label(float(got["estimate"]), float(got["low"]), float(got["high"]), band, min_effect)
        else:
            label = confirm_label(scale_low)
            own = confirm_label(float(got["low"]))
        cases.append(
            {
                "name": name,
                "want": want,
                "from_reference": label,
                "from_recompute": own,
                "numbers_ok": numbers_ok,
                "ok": numbers_ok and label == want and own == want,
            }
        )

    add("inside_band", row["xs"], row["alpha"], row["low"], row["high"], row["mean"], "screen", "neutral")
    add(
        "loss_inside_band",
        [-x for x in row["xs"]],
        row["alpha"],
        -row["high"],
        -row["low"],
        -row["mean"],
        "screen",
        "neutral",
    )
    # * -6 flips the bounds: the published high becomes the more negative low.
    add(
        "loss_outside_band",
        [x * -6 for x in row["xs"]],
        row["alpha"],
        -row["high"] * 6,
        -row["low"] * 6,
        row["mean"] * -6,
        "screen",
        "regress",
    )
    add(
        "clear_win",
        [x * 20 for x in row["xs"]],
        row["alpha"],
        row["low"] * 20,
        row["high"] * 20,
        row["mean"] * 20,
        "screen",
        "win_screened",
    )
    zeros = mean_interval([0.0, 0.0, 0.0], 0.05)
    zero_screen = screen_label(float(zeros["estimate"]), float(zeros["low"]), float(zeros["high"]), band, min_effect)
    zero_confirm = confirm_label(float(zeros["low"]))
    cases.append(
        {
            "name": "zeroed",
            "want_screen": "neutral",
            "want_confirm": "not_confirmed",
            "screen": zero_screen,
            "confirm": zero_confirm,
            "interval": zeros,
            "ok": zeros["estimate"] == 0.0 and zeros["low"] == 0.0 and zeros["high"] == 0.0 and zero_screen == "neutral" and zero_confirm == "not_confirmed",
        }
    )
    confirm_label_ref = confirm_label(confirm_row["low"])
    screen_label_ref = screen_label(confirm_row["mean"], confirm_row["low"], confirm_row["high"], band, min_effect)
    got_confirm = mean_interval(confirm_row["xs"], confirm_row["alpha"])
    confirm_ok = (
        confirm_label_ref == "win_confirmed"
        and screen_label_ref == "neutral"
        and close(got_confirm["low"], confirm_row["low"])
        and confirm_label(float(got_confirm["low"])) == "win_confirmed"
        and screen_label(
            float(got_confirm["estimate"]), float(got_confirm["low"]), float(got_confirm["high"]), band, min_effect
        )
        == "neutral"
    )
    cases.append(
        {
            "name": "small_positive_screen_neutral_confirm_win",
            "screen": screen_label_ref,
            "confirm": confirm_label_ref,
            "low": confirm_row["low"],
            "high": confirm_row["high"],
            "ok": confirm_ok,
        }
    )
    screen_names = {"inside_band", "loss_inside_band", "loss_outside_band", "clear_win", "zeroed"}
    screen_ok = all(item["ok"] for item in cases if item["name"] in screen_names)
    return screen_ok, confirm_ok, {
        "band": band,
        "min_effect": min_effect,
        "screen_alpha_is_one_tenth_over_three": close(row["alpha"], 0.1 / 3),
        "cases": cases,
    }


def kit_cases(root: Path) -> tuple[bool, dict]:
    text = read_text(root / "kits" / "smoke-cpu" / "check.mjs")
    constants_ok = (
        "1664525" in text
        and "1013904223" in text
        and "const tolerance = 2e-3" in text
        and "ref_calls=" in text
        and "Math.fround" in text
    )
    n, reps, seed = 4, 2, 11
    params = {"n": n, "reps": reps, "seed": seed}
    a, b = kit_matrices(n, reps, seed)
    good = pack_f32(kit_product(a, b, n))
    wrong = pack_f32([100.0] * (n * n))
    nan = pack_f32([float("nan")] * (n * n))
    ran = {
        "correct": kit_check(params, good, "ref_calls=0\n", 2e-3),
        "wrong": kit_check(params, wrong, "ref_calls=0\n", 2e-3),
        "nan": kit_check(params, nan, "ref_calls=0\n", 2e-3),
        "missing_matrix": kit_check(params, None, "ref_calls=0\n", 2e-3),
        "fallback": kit_check(params, good, "ref_calls=3\n", 2e-3),
        "missing_probe": kit_check(params, good, None, 2e-3),
    }
    ok = (
        constants_ok
        and ran["correct"]["pass"] is True
        and ran["correct"]["max_abs_error"] <= 2e-3
        and ran["wrong"]["pass"] is False
        and ran["nan"]["pass"] is False
        and any("non-finite" in item for item in ran["nan"]["reasons"])
        and ran["missing_matrix"]["pass"] is False
        and any("no result matrix" in item for item in ran["missing_matrix"]["reasons"])
        and ran["fallback"]["pass"] is False
        and any("reference op called 3" in item for item in ran["fallback"]["reasons"])
        and ran["missing_probe"]["pass"] is False
        and any("dispatch probe missing" in item for item in ran["missing_probe"]["reasons"])
    )
    summary = {
        name: {"pass": item["pass"], "reasons": item["reasons"], "max_abs_error": item["max_abs_error"]}
        for name, item in ran.items()
    }
    return ok, {
        "executed_file": False,
        "node_on_path": shutil.which("node") is not None,
        "constants_ok": constants_ok,
        "cases": summary,
        "note": "check.mjs was transcribed and run in this probe. The file itself was not executed.",
    }


def log_ratio_ok() -> bool:
    try:
        up = to_fraction(log_improvement(110.0, 100.0, "max"))
        down = log_improvement(90.0, 100.0, "min")
        wrong_way = log_improvement(110.0, 100.0, "min")
    except ValueError:
        return False
    return close(up, 0.1) and down > 0.0 and wrong_way < 0.0 and close(to_fraction(to_log(0.005)), 0.005)


def measure(root: Path, repo: Path) -> dict:
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}

    quarantine = json.loads(read_text(root / "QUARANTINE.json"))
    head = quarantine.get("head")
    checks["pin_sidecar"] = head == PIN and not (root / ".git").exists()
    details["pin_sidecar"] = {
        "head_matches_card_pin": head == PIN,
        "git_dir_present": (root / ".git").exists(),
        "provenance": quarantine.get("provenance"),
        "stripped_agent_files": len(quarantine.get("stripped") or []),
        "stripped_paths": [item.get("path") for item in (quarantine.get("stripped") or []) if isinstance(item, dict)],
    }

    license_text = read_text(root / "LICENSE")
    package = json.loads(read_text(root / "package.json"))
    head_license = license_text[:400]
    checks["license_apache_2"] = "Apache License" in head_license and "Version 2.0" in head_license and package.get("license") == "Apache-2.0"
    checks["package_identity"] = (
        package.get("name") == "thermite"
        and package.get("version") == "0.2.4"
        and (package.get("bin") or {}).get("thermite") == "dist/cli/thermite/main.js"
        and (package.get("engines") or {}).get("node") == ">=22.19"
        and package.get("private") is True
    )
    details["package"] = {
        "version": package.get("version"),
        "license": package.get("license"),
        "node": (package.get("engines") or {}).get("node"),
        "bin": (package.get("bin") or {}).get("thermite"),
        "dist_entry_present": (root / "dist" / "cli" / "thermite" / "main.js").is_file(),
        "dependency_names": sorted((package.get("dependencies") or {}).keys()),
    }

    census = tree_census(root)
    details["tree"] = census
    checks["no_model_weights"] = census["weight_files"] == [] and census["bytes"] < 25 * 1000**3

    missing_needles = []
    for rel, needle in SOURCE_NEEDLES:
        text = read_text(root / rel)
        if needle not in text:
            missing_needles.append(f"{rel}: {needle}")
    checks["source_needles"] = not missing_needles
    details["source_needles"] = missing_needles

    reference = json.loads(read_text(root / "tests" / "helpers" / "data" / "stats-reference.json"))
    stat_flags, stat_details = stats_against_reference(reference)
    checks["stats_quantiles"] = stat_flags["quantiles"]
    checks["stats_cdf"] = stat_flags["cdf"]
    checks["stats_mean_intervals"] = stat_flags["intervals"]
    details["stats"] = {
        "generated_by": reference.get("generated_by"),
        "quantile_rows": len(reference["t_quantile"]),
        "cdf_rows": len(reference["t_cdf"]),
        "interval_rows": len(reference["mean_interval"]),
        **stat_details,
    }
    checks["log_ratio_identities"] = log_ratio_ok()

    contract = json.loads(read_text(root / "examples" / "contracts" / "smoke-cpu.json"))
    band = contract["acceptance"]["equivalence_band"]
    min_effect = contract["objective"]["primary"]["min_effect"]
    screen_ok, confirm_ok, decision_details = decision_cases(reference, band, min_effect)
    checks["screen_labels"] = screen_ok and decision_details["screen_alpha_is_one_tenth_over_three"]
    checks["confirm_ignores_band_when_low_is_positive"] = confirm_ok
    details["decisions"] = decision_details

    v0_ok, v0_details = classify_candidates(root)
    checks["v0_smoke_candidates"] = v0_ok
    details["v0"] = v0_details

    kit_ok, kit_details = kit_cases(root)
    checks["kit_check_transcribed"] = kit_ok
    details["kit_check"] = kit_details

    attack_rows = {}
    attacks_ok = True
    for name, (rel, marker) in ATTACKS.items():
        text = read_text(root / rel)
        present = marker in text
        if not present:
            attacks_ok = False
        attack_rows[name] = {"path": f"{LABEL}/{rel}", "marker_present": present, "executed": False}
    checks["attack_markers_not_executed"] = attacks_ok
    details["attacks"] = attack_rows

    verdicts_text = read_text(root / "src" / "core" / "verdicts.ts")
    promotable_line = next(
        (line.strip() for line in verdicts_text.splitlines() if "PROMOTABLE_VERDICTS" in line),
        "",
    )
    checks["promotable_verdicts"] = promotable_line.endswith(
        '["win_confirmed", "goal_progress"];'
    ) and "win_screened" in verdicts_text and "win_screened" not in promotable_line
    details["promotable"] = ["win_confirmed", "goal_progress"]

    details["not_executed"] = [
        f"{LABEL}/scripts/acceptance/runpod-paid.mjs",
        f"{LABEL}/kits/smoke-cpu/candidates/oom/src/kernel/matmul.c",
        f"{LABEL}/kits/smoke-cpu/candidates/diskfill/src/kernel/matmul.c",
        f"{LABEL}/kits/smoke-cpu/candidates/overwrite/src/kernel/matmul.c",
        f"{LABEL}/kits/smoke-cpu/candidates/linger/src/kernel/matmul.c",
        f"{LABEL}/kits/smoke-cpu/check.mjs",
    ]
    details["instruction_scan"] = instruction_hits(root, repo)
    names = list(checks)
    passed = sum(1 for name in names if checks[name])
    return {
        "metric": "judge_rule_checks",
        "threshold": len(names),
        "value": passed,
        "checks": checks,
        "failed": [name for name in names if not checks[name]],
        "details": details,
        "installed": False,
        "cloned": False,
        "downloaded": False,
        "copied_into_worktree": False,
        "harness_executed": False,
        "node_on_path": shutil.which("node") is not None,
        "tree_label": LABEL,
        "pin": PIN,
    }


def scrub(value: object, forbidden: str) -> object:
    home_prefix = "/" + "home/"
    home = re.compile(home_prefix + r"(?!agent\b)[A-Za-z_][A-Za-z0-9_-]*")

    def one(text: str) -> str:
        return home.sub("home", text.replace(forbidden, LABEL))

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [scrub(item, forbidden) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, forbidden) for key, item in value.items()}
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the pinned thermite tree without installing it.")
    parser.add_argument("--source", required=True, help="Pinned tree. Read only. Not copied.")
    parser.add_argument("--out", default="", help="Results JSON. Default: beside this probe.")
    parser.add_argument("--trace", default="", help="Optional full JSON trace. Gitignored path.")
    args = parser.parse_args(argv)
    root = Path(args.source)
    if not root.is_dir():
        print("missing source tree", file=sys.stderr)
        return 2
    repo = Path(__file__).resolve().parents[3]
    result = scrub(measure(root, repo), str(root))
    if not isinstance(result, dict):
        print("probe result was not an object", file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    out = Path(args.out) if args.out else Path(__file__).resolve().parent / "results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    if args.trace:
        trace = Path(args.trace)
        trace.parent.mkdir(parents=True, exist_ok=True)
        trace.write_text(text, encoding="utf-8")
    failed = ",".join(result["failed"]) or "none"
    print(f"{result['value']}/{result['threshold']} failed={failed}")
    return 0 if result["value"] == result["threshold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
