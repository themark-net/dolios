#!/usr/bin/env python3
"""Keyless local trial of tameru-compaction-system (Entry 243) on real Dolios tool output.

The pinned upstream checkout is read from --upstream (a git checkout of
https://github.com/0xWhiteMage/tameru-compaction-system at the card pin).
Nothing is installed: the checkout's src/ goes on sys.path of this process.
Every call uses strategy="extract", ccr=False, citations=False, and no
summary endpoint. Run it with an isolated HOME, for example:

  HOME=$DOLIOS_TMP/home PYTHONDONTWRITEBYTECODE=1 python3 \
    eval/evals/tameru-compaction-system/probe.py --upstream $DOLIOS_TMP/src

Inputs are the committed fixtures beside this script:
  fixtures/run_tests_b1c15f32.txt   scripts/run_tests.py -j 8 output from a
                                    clone of dolios at b1c15f32 (before the
                                    price-clock test fixes), paths sanitized
  fixtures/stage_cards_listing.json every data/stages/*.json at c1b21a50,
                                    keyed by slug
  fixtures/refresh_prices.diff      git diff 568b9532 c1b21a50

Writes results.json beside this script unless --out is given. Wall-clock
latency varies between runs; every other field is deterministic.
Exit 0 when the pin matches and every check passed. Exit 1 when the pin
matches but a check failed (results are still written). Exit 2 when the
upstream checkout is missing or is not at the pin.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PIN = "ae1a20820d14cdd7bef044172297d91ad36492f0"
SLUG = "tameru-compaction-system"
FIXTURES = HERE / "fixtures"

CASES = [
    {
        "name": "run_tests_log",
        "fixture": "run_tests_b1c15f32.txt",
        "query": "why did test_model_choice fail with stale price",
        "evidence": [
            "FAIL tests.test_model_choice",
            "stale price",
            "older than 45 days",
            "modules=535 failed=37",
        ],
        "evidence_all_fail_lines": True,
    },
    {
        "name": "stage_cards_listing",
        "fixture": "stage_cards_listing.json",
        "query": "what is the integration_stage and pin of tameru-compaction-system",
        "evidence": [
            '"tameru-compaction-system"',
            PIN,
        ],
    },
    {
        "name": "refresh_prices_diff",
        "fixture": "refresh_prices.diff",
        "query": "price_is_stale negative age DOLIOS_PRICE_TODAY",
        "evidence": [
            "price_is_stale",
            "DOLIOS_PRICE_TODAY",
            "diff --git a/dolioslib/model_choice.py",
        ],
    },
]

EDGE_CASES = [
    ("empty", ""),
    ("whitespace_only", "   \n\n"),
    ("tiny", "ok\n"),
    ("malformed_json", '{"a": [1, 2,,, "b": '),
    ("none_input", None),
]

MISS_QUERY = "kubernetes helm chart ingress"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()



def _entry_kind(e: os.DirEntry) -> str:
    """Metadata string for one directory entry; never reads file contents."""
    try:
        st = e.stat(follow_symlinks=False)
        if e.is_symlink():
            kind = "link:" + os.readlink(e.path)
        elif e.is_dir(follow_symlinks=False):
            return "dir"
        else:
            kind = "file"
        return "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
    except OSError:
        return "unreadable"


def _top_level(base: Path) -> dict[str, str]:
    try:
        entries = list(os.scandir(base))
    except OSError:
        return {}
    return {e.name: _entry_kind(e) for e in entries if e.name != "__pycache__"}


def snapshot(paths: list[Path], shallow_bases: list[Path] | None = None) -> dict[str, str]:
    """Metadata snapshot of each watched path, keyed by the path itself.

    The real HOME, the repository root, and the cwd are listed only one level
    deep (os.scandir): type, size, and mtime of each direct child, directories
    by kind only. File contents are never read and subdirectories are never
    recursed into, so a HOME that holds very large files cannot exhaust memory.
    The tool's own state directories are small and dedicated, so they are
    walked recursively with metadata only (never file contents).
    """
    out: dict[str, str] = {}
    shallow = {str(p) for p in (shallow_bases or [])}
    for base in paths:
        key = str(base)
        if not base.exists() and not base.is_symlink():
            out[key] = "absent"
            continue
        rows: list[str] = []
        if key in shallow or not base.is_dir() or base.is_symlink():
            if base.is_dir() and not base.is_symlink():
                for name, kind in sorted(_top_level(base).items()):
                    rows.append(name + " " + kind)
            else:
                try:
                    st = base.lstat()
                    rows.append("self %d:%d" % (st.st_size, st.st_mtime_ns))
                except OSError:
                    rows.append("unreadable")
        else:
            for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
                for name in dirnames + sorted(filenames):
                    p = Path(dirpath) / name
                    rel = p.relative_to(base).as_posix()
                    try:
                        st = p.lstat()
                        if p.is_symlink():
                            rows.append("%s link:%s:%d:%d" % (rel, os.readlink(p), st.st_size, st.st_mtime_ns))
                        elif p.is_dir():
                            rows.append(rel + " dir")
                        else:
                            rows.append("%s file:%d:%d" % (rel, st.st_size, st.st_mtime_ns))
                    except OSError:
                        rows.append(rel + " unreadable")
        out[key] = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
    return out

def label(path: Path, home: Path) -> str:
    try:
        rel = path.relative_to(home)
        return "$HOME" if str(rel) == "." else "$HOME/" + str(rel)
    except ValueError:
        pass
    try:
        rel = path.relative_to(ROOT)
        return "repo" if str(rel) == "." else "repo/" + str(rel)
    except ValueError:
        return "$DOLIOS_TMP/" + path.name


def measure(compress_context, text, query, **kw):
    t0 = time.perf_counter()
    result = compress_context(text, query, strategy="extract", ccr=False, citations=False, **kw)
    ms = (time.perf_counter() - t0) * 1000.0
    return result, round(ms, 3)


def sizes(text: str) -> dict:
    return {"chars": len(text), "lines": len(text.splitlines())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    src = up / "src"
    if not (src / "tameru" / "compress_context.py").is_file():
        print("upstream checkout missing", file=sys.stderr)
        return 2
    head = subprocess.run(
        ["git", "-C", str(up), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    if head != PIN:
        print("upstream HEAD %s is not the pin %s" % (head, PIN), file=sys.stderr)
        return 2
    dirty = subprocess.run(
        ["git", "-C", str(up), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True, text=True
    ).stdout.strip()

    sys.path.insert(0, str(src))
    sys.dont_write_bytecode = True
    import tameru  # noqa: E402
    from tameru.compress_context import compress_context  # noqa: E402

    pyproject = (up / "pyproject.toml").read_text(encoding="utf-8")
    deps_empty = "\ndependencies = []\n" in pyproject
    license_apache = "Apache License" in (up / "LICENSE").read_text(encoding="utf-8")[:200]

    home = Path(os.environ.get("HOME", "")).expanduser()
    watched = [
        home / ".tameru",
        home / ".cache" / "tameru",
        home / ".local" / "share" / "tameru",
        home,
        ROOT,
        Path.cwd(),
    ]
    shallow = [home, ROOT, Path.cwd()]
    before = snapshot(watched, shallow)

    cases = []
    for spec in CASES:
        path = FIXTURES / spec["fixture"]
        text = path.read_text(encoding="utf-8")
        result, ms = measure(compress_context, text, spec["query"])
        again, ms2 = measure(compress_context, text, spec["query"])
        out = result.compressed_text
        needles = list(spec["evidence"])
        if spec.get("evidence_all_fail_lines"):
            needles += sorted({l for l in text.splitlines() if l.startswith("FAIL tests.")})
        kept = [n for n in needles if n in out]
        miss, miss_ms = measure(compress_context, text, MISS_QUERY)
        miss_kept = [n for n in needles if n in miss.compressed_text]
        in_chars = len(text)
        cases.append({
            "name": spec["name"],
            "fixture": "eval/evals/%s/fixtures/%s" % (SLUG, spec["fixture"]),
            "fixture_sha256": sha256_file(path),
            "query": spec["query"],
            "input": {**sizes(text), "est_tokens": result.original_tokens},
            "output": {**sizes(out), "est_tokens": result.kept_tokens},
            "char_ratio": round(len(out) / max(1, in_chars), 4),
            "char_reduction_pct": round(100.0 * (1 - len(out) / max(1, in_chars)), 2),
            "tokens_saved_pct": result.tokens_saved_pct,
            "fail_open": bool(result.fail_open),
            "reasons": list(result.reasons),
            "stable_key": result.stable_key,
            "latency_ms_first": ms,
            "latency_ms_second": ms2,
            "deterministic_repeat": again.compressed_text == out,
            "evidence_kept": len(kept),
            "evidence_total": len(needles),
            "evidence_missing": [n for n in needles if n not in out],
            "query_miss": {
                "query": MISS_QUERY,
                "output": {**sizes(miss.compressed_text), "est_tokens": miss.kept_tokens},
                "char_ratio": round(len(miss.compressed_text) / max(1, in_chars), 4),
                "tokens_saved_pct": miss.tokens_saved_pct,
                "fail_open": bool(miss.fail_open),
                "latency_ms": miss_ms,
                "evidence_kept": len(miss_kept),
                "evidence_total": len(needles),
            },
        })

    edges = []
    for name, text in EDGE_CASES:
        result, ms = measure(compress_context, text, "anything")
        src_text = text or ""
        edges.append({
            "name": name,
            "input_repr": repr(text),
            "output_repr": repr(result.compressed_text),
            "output_equals_input": result.compressed_text == src_text,
            "output_not_longer": len(result.compressed_text) <= len(src_text),
            "fail_open": bool(result.fail_open),
            "reasons": list(result.reasons),
            "latency_ms": ms,
        })

    pins = []
    cards_text = (FIXTURES / "stage_cards_listing.json").read_text(encoding="utf-8")
    log_text = (FIXTURES / "run_tests_b1c15f32.txt").read_text(encoding="utf-8")
    for name, text, pats, needle in [
        ("cards_pin_slug", cards_text, ['"tameru-compaction-system"'], '"tameru-compaction-system"'),
        ("cards_pin_integration_stage_key", cards_text, ['"integration_stage"'], '"integration_stage"'),
        ("log_pin_model_choice_fail", log_text, [r"^FAIL tests\.test_model_choice"], "FAIL tests.test_model_choice"),
    ]:
        result, ms = measure(compress_context, text, MISS_QUERY, pin_patterns=pats)
        pins.append({
            "name": name,
            "pin_patterns": pats,
            "query": MISS_QUERY,
            "input_chars": len(text),
            "output_chars": len(result.compressed_text),
            "output_head": result.compressed_text[:80],
            "fail_open": bool(result.fail_open),
            "reasons": list(result.reasons),
            "pinned_text_kept": needle in result.compressed_text,
            "latency_ms": ms,
        })

    after = snapshot(watched, shallow)
    changed = sorted(label(Path(k), home) for k in before if before[k] != after.get(k))
    home_changed = [c for c in changed if c.startswith("$HOME")]

    checks = {
        "pin_matches": head == PIN,
        "upstream_tracked_files_clean": dirty == "",
        "dependencies_empty": deps_empty,
        "license_apache_2": license_apache,
        "all_cases_deterministic": all(c["deterministic_repeat"] for c in cases),
        "all_cases_not_longer": all(c["output"]["chars"] <= c["input"]["chars"] for c in cases),
        "matched_query_evidence_all_kept": all(c["evidence_kept"] == c["evidence_total"] for c in cases),
        "edges_not_longer": all(e["output_not_longer"] for e in edges),
        "malformed_json_preserved": next(e for e in edges if e["name"] == "malformed_json")["output_equals_input"],
        "ccr_off_no_home_writes": not home_changed,
        "ccr_off_no_watched_writes": not changed,
    }
    results = {
        "slug": SLUG,
        "pin": PIN,
        "upstream_head": head,
        "python": platform.python_version(),
        "package_version": getattr(tameru, "__version__", None),
        "call": {"strategy": "extract", "ccr": False, "citations": False, "summary_endpoint": None},
        "installed": False,
        "cases": cases,
        "edge_cases": edges,
        "pin_patterns_cases": pins,
        "filesystem": {
            "watched": [label(p, home) for p in watched],
            "changed": changed,
        },
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
    }
    out_path = Path(args.out)
    if out_path.is_file():
        # Keep the separately recorded upstream unit-test summary, if present.
        try:
            prior = json.loads(out_path.read_text(encoding="utf-8"))
        except ValueError:
            prior = {}
        if isinstance(prior, dict) and "upstream_unit_tests" in prior:
            results["upstream_unit_tests"] = prior["upstream_unit_tests"]
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks),
                      "failed": [k for k, v in checks.items() if not v]}))
    return 1 if any(not v for v in checks.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
