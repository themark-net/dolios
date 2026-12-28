#!/usr/bin/env python3
"""Keyless local trial of headroom (Entry 244) on real Dolios tool output.

The pinned upstream checkout is passed with --upstream (a git checkout of
https://github.com/headroomlabs-ai/headroom at the card pin). headroom-ai is
not a standard-library package: it is built from that checkout and installed
into a venv inside $DOLIOS_TMP, and this script runs with that venv's python.
Pass --venv so the install footprint is measured. Run it offline, for example:

  unshare -rn env -i PATH=/usr/bin:/bin HOME=$DOLIOS_TMP/home \
    HEADROOM_OFFLINE=1 HEADROOM_CCR_BACKEND=memory PYTHONDONTWRITEBYTECODE=1 \
    $DOLIOS_TMP/venv/bin/python eval/evals/headroom/probe.py \
    --upstream $DOLIOS_TMP/src --venv $DOLIOS_TMP/venv

Each fixture is sent as the tool message of a three-message exchange
(user query, assistant tool call, tool result), and headroom.compress is
called with its defaults. The inputs are the fixtures committed for the
tameru-compaction-system trial, reused in place so both trials see the same
bytes and the same evidence needles:
  ../tameru-compaction-system/fixtures/run_tests_b1c15f32.txt
  ../tameru-compaction-system/fixtures/stage_cards_listing.json
  ../tameru-compaction-system/fixtures/refresh_prices.diff

Writes results.json beside this script unless --out is given. Wall-clock
latency varies between runs; every other field is deterministic.
Exit 0 when the pin matches and every check passed. Exit 1 when the pin
matches but a check failed (results are still written). Exit 2 when the
upstream checkout is missing or is not at the pin, or headroom cannot be
imported; nothing is written in that case.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PIN = "28b03933cebde35596cd806410e61ea5d577f54a"
SLUG = "headroom"
FIXTURE_SLUG = "tameru-compaction-system"
FIXTURES = HERE.parent / FIXTURE_SLUG / "fixtures"
TAMERU_PIN = "ae1a20820d14cdd7bef044172297d91ad36492f0"
CCR_MARKER = re.compile(r"<<ccr:[^>]*>>")
I2_COPY_BAR_BYTES = 50 * 1000 * 1000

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
            TAMERU_PIN,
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
    ("empty_message_list", "EMPTY_LIST"),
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

def listing(base: Path) -> list[str]:
    """Names of the direct children of base (top level only, never recursive)."""
    if not base.is_dir():
        return []
    try:
        return sorted(e.name for e in os.scandir(base) if e.name != "__pycache__")
    except OSError:
        return []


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


def messages(text, query: str) -> list[dict]:
    return [
        {"role": "user", "content": query},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "run", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": text},
    ]


def tool_content(result):
    for m in reversed(result.messages):
        if m.get("role") == "tool":
            return m.get("content")
    return None


def as_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return json.dumps(content)


def measure(compress, msgs):
    t0 = time.perf_counter()
    result = compress(msgs)
    ms = (time.perf_counter() - t0) * 1000.0
    return result, round(ms, 3)


def sizes(text: str) -> dict:
    return {"chars": len(text), "lines": len(text.splitlines())}


def du_bytes(path: Path) -> int | None:
    if not path.exists():
        return None
    out = subprocess.run(["du", "-sb", str(path)], capture_output=True, text=True)
    try:
        return int(out.stdout.split()[0])
    except (ValueError, IndexError):
        return None


def install_footprint(venv: Path | None) -> dict | None:
    if venv is None:
        return None
    site = next(iter(sorted(venv.glob("lib/python*/site-packages"))), None)
    dists = sorted(
        {d.metadata["Name"] for d in importlib.metadata.distributions(path=[str(site)]) if d.metadata["Name"]},
        key=str.lower,
    ) if site else []
    direct = []
    try:
        from packaging.requirements import Requirement  # type: ignore
        for req in importlib.metadata.requires("headroom-ai") or []:
            r = Requirement(req)
            if r.marker is None or r.marker.evaluate({"extra": ""}):
                direct.append(r.name)
    except Exception:
        for req in importlib.metadata.requires("headroom-ai") or []:
            if "extra ==" in req:
                continue
            direct.append(re.split(r"[\s<>=!;\[\(]", req.strip(), 1)[0])
    venv_bytes = du_bytes(venv)
    return {
        "venv_bytes": venv_bytes,
        "site_packages_bytes": du_bytes(site) if site else None,
        "headroom_package_bytes": du_bytes(site / "headroom") if site else None,
        "installed_distributions": len(dists),
        "installed_distribution_names": dists,
        "direct_core_dependencies": len(direct),
        "direct_core_dependency_names": direct,
        "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
        "venv_over_i2_copy_bar": (venv_bytes > I2_COPY_BAR_BYTES) if venv_bytes is not None else None,
    }


DIAG_CHILD = r"""
import json, sys
from headroom import compress
text = open(sys.argv[1], encoding="utf-8").read()
msgs = [{"role": "user", "content": sys.argv[2]},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "run", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": text}]
r = compress(msgs, diagnostics=True)
print(json.dumps([{"role": getattr(d, "role", None), "action": getattr(d, "action", None)}
                  for d in (r.diagnostics or [])]))
"""


def diagnose_fresh(path: Path, query: str) -> list[dict]:
    """Per-message router actions from a fresh process, so the in-process
    compression cache of earlier calls cannot turn a first-call decision
    such as ratio_too_high into cache_skip."""
    proc = subprocess.run(
        [sys.executable, "-c", DIAG_CHILD, str(path), query],
        capture_output=True, text=True, timeout=300,
    )
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return []


DEFAULT_STORE_CHILD = r"""
import json, sys
from headroom import compress
text = json.dumps([{"id": i, "status": "ok" if i % 7 else "FAIL", "msg": "stale price older than 45 days" if i % 7 == 0 else "fine"} for i in range(400)])
msgs = [{"role": "user", "content": "summarize the tool output"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "run", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": text}]
r = compress(msgs)
print(json.dumps({"transforms": r.transforms_applied}))
"""


def default_store_probe(home: Path) -> dict:
    """Run one compress call in a child with the default CCR backend."""
    probe_home = home.parent / "home-default-ccr"
    probe_cwd = home.parent / "cwd-default-ccr"
    probe_home.mkdir(parents=True, exist_ok=True)
    probe_cwd.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["HOME"] = str(probe_home)
    env.pop("HEADROOM_CCR_BACKEND", None)
    env.pop("HEADROOM_STATELESS", None)
    before = listing(probe_home) + listing(probe_cwd)
    proc = subprocess.run(
        [sys.executable, "-c", DEFAULT_STORE_CHILD],
        cwd=str(probe_cwd), env=env, capture_output=True, text=True, timeout=300,
    )
    after = listing(probe_home) + listing(probe_cwd)
    new = sorted(set(after) - set(before))
    return {
        "env": {"HEADROOM_CCR_BACKEND": None, "HEADROOM_STATELESS": None},
        "exit_code": proc.returncode,
        "new_paths": ["$DOLIOS_TMP/home-default-ccr-or-cwd/" + p for p in new],
        "wrote_ccr_store": any(p.endswith("ccr_store.db") for p in new),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--venv", default=None)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    if not (up / "headroom" / "compress.py").is_file():
        print("upstream checkout missing", file=sys.stderr)
        return 2
    head = subprocess.run(
        ["git", "-C", str(up), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    if head != PIN:
        print("upstream HEAD %s is not the pin %s" % (head or "<none>", PIN), file=sys.stderr)
        return 2
    dirty = subprocess.run(
        ["git", "-C", str(up), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True, text=True
    ).stdout.strip()

    sys.dont_write_bytecode = True
    try:
        import headroom  # noqa: E402
        from headroom import compress  # noqa: E402
    except Exception as exc:  # noqa: BLE001
        print("headroom import failed: %s" % type(exc).__name__, file=sys.stderr)
        return 2

    try:
        package_version = importlib.metadata.version("headroom-ai")
    except importlib.metadata.PackageNotFoundError:
        package_version = getattr(headroom, "__version__", None)
    lic = (up / "LICENSE").read_text(encoding="utf-8")[:200]
    license_apache = "Apache License" in lic

    home = Path(os.environ.get("HOME", "")).expanduser()
    watched = [
        home / ".headroom",
        home / ".cache" / "headroom",
        home / ".local" / "share" / "headroom",
        home,
        ROOT,
        Path.cwd(),
    ]
    shallow = [home, ROOT, Path.cwd()]
    before = snapshot(watched, shallow)
    home_listing_before = listing(home)

    cases = []
    for spec in CASES:
        path = FIXTURES / spec["fixture"]
        text = path.read_text(encoding="utf-8")
        result, ms = measure(compress, messages(text, spec["query"]))
        again, ms2 = measure(compress, messages(text, spec["query"]))
        content = tool_content(result)
        out = as_text(content)
        needles = list(spec["evidence"])
        if spec.get("evidence_all_fail_lines"):
            needles += sorted({l for l in text.splitlines() if l.startswith("FAIL tests.")})
        kept = [n for n in needles if n in out]
        miss, miss_ms = measure(compress, messages(text, MISS_QUERY))
        miss_out = as_text(tool_content(miss))
        miss_kept = [n for n in needles if n in miss_out]
        in_chars = len(text)
        actions = diagnose_fresh(path, spec["query"])
        markers = CCR_MARKER.findall(out)
        valid_json = None
        if spec["fixture"].endswith(".json"):
            try:
                json.loads(out)
                valid_json = True
            except ValueError:
                valid_json = False
        cases.append({
            "name": spec["name"],
            "fixture": "eval/evals/%s/fixtures/%s" % (FIXTURE_SLUG, spec["fixture"]),
            "fixture_sha256": sha256_file(path),
            "query": spec["query"],
            "input": {**sizes(text), "reported_tokens": result.tokens_before},
            "output": {**sizes(out), "reported_tokens": result.tokens_after},
            "output_equals_input": out == text,
            "char_ratio": round(len(out) / max(1, in_chars), 4),
            "char_reduction_pct": round(100.0 * (1 - len(out) / max(1, in_chars)), 2),
            "tokens_saved": result.tokens_saved,
            "tokens_saved_pct": round(100.0 * result.compression_ratio, 2),
            "transforms_applied": list(result.transforms_applied),
            "diagnostics_actions": actions,
            "ccr_markers_in_output": len(markers),
            "output_valid_json": valid_json,
            "latency_ms_first": ms,
            "latency_ms_second": ms2,
            "deterministic_repeat": again.messages == result.messages,
            "evidence_kept": len(kept),
            "evidence_total": len(needles),
            "evidence_missing": [n for n in needles if n not in out],
            "query_miss": {
                "query": MISS_QUERY,
                "output": {**sizes(miss_out), "reported_tokens": miss.tokens_after},
                "char_ratio": round(len(miss_out) / max(1, in_chars), 4),
                "tokens_saved_pct": round(100.0 * miss.compression_ratio, 2),
                "latency_ms": miss_ms,
                "evidence_kept": len(miss_kept),
                "evidence_total": len(needles),
                "output_equals_matched_output": miss_out == out,
            },
        })

    edges = []
    for name, text in EDGE_CASES:
        try:
            if text == "EMPTY_LIST":
                result, ms = measure(compress, [])
                edges.append({
                    "name": name,
                    "input_repr": "[]",
                    "output_repr": repr(result.messages),
                    "raised": None,
                    "output_equals_input": result.messages == [],
                    "output_not_longer": True,
                    "latency_ms": ms,
                })
                continue
            result, ms = measure(compress, messages(text, "anything"))
            content = tool_content(result)
            src_text = text or ""
            out_len = len(content) if isinstance(content, str) else 0
            edges.append({
                "name": name,
                "input_repr": repr(text),
                "output_repr": repr(content),
                "raised": None,
                "output_equals_input": content == text,
                "output_not_longer": out_len <= len(src_text),
                "transforms_applied": list(result.transforms_applied),
                "latency_ms": ms,
            })
        except Exception as exc:  # noqa: BLE001
            edges.append({
                "name": name,
                "input_repr": repr(text),
                "output_repr": None,
                "raised": type(exc).__name__,
                "output_equals_input": False,
                "output_not_longer": False,
                "latency_ms": None,
            })

    # Tokenizer availability offline: the default model's tiktoken vocabulary.
    tokenizer = {}
    try:
        import tiktoken
        enc = tiktoken.get_encoding("o200k_base")
        tokenizer = {"o200k_base_loaded": True, "error": None}
        del enc
    except Exception as exc:  # noqa: BLE001
        tokenizer = {"o200k_base_loaded": False, "error": type(exc).__name__}

    default_store = default_store_probe(home)

    after = snapshot(watched, shallow)
    changed = sorted(label(Path(k), home) for k in before if before[k] != after.get(k))
    home_changed = [c for c in changed if c.startswith("$HOME")]
    home_listing_after = listing(home)

    footprint = install_footprint(Path(args.venv).resolve() if args.venv else None)

    checks = {
        "pin_matches": head == PIN,
        "upstream_tracked_files_clean": dirty == "",
        "license_apache_2": license_apache,
        "all_cases_returned": len(cases) == len(CASES),
        "all_cases_deterministic": all(c["deterministic_repeat"] for c in cases),
        "all_cases_not_longer": all(c["output"]["chars"] <= c["input"]["chars"] for c in cases),
        "matched_query_evidence_all_kept": all(c["evidence_kept"] == c["evidence_total"] for c in cases),
        "query_miss_evidence_all_kept": all(c["query_miss"]["evidence_kept"] == c["query_miss"]["evidence_total"] for c in cases),
        "edges_returned_without_raising": all(e["raised"] is None for e in edges),
        "edges_not_longer": all(e["output_not_longer"] for e in edges),
        "memory_backend_no_home_writes": not home_changed,
        "memory_backend_no_watched_writes": not changed,
    }
    results = {
        "slug": SLUG,
        "pin": PIN,
        "upstream_head": head,
        "python": platform.python_version(),
        "package_version": package_version,
        "call": {
            "api": "headroom.compress(messages)",
            "model": "default (claude-sonnet-4-5-20250929)",
            "message_format": "user query, assistant tool_call, tool result carrying the fixture",
            "optimize": True,
        },
        "environment": {
            "HEADROOM_OFFLINE": os.environ.get("HEADROOM_OFFLINE"),
            "HEADROOM_CCR_BACKEND": os.environ.get("HEADROOM_CCR_BACKEND"),
            "network": "unshare -rn (no network namespace routes) when run as documented",
        },
        "installed": True,
        "install_scope": "$DOLIOS_TMP/venv built from the pinned checkout",
        "install_footprint": footprint,
        "tokenizer_offline": tokenizer,
        "cases": cases,
        "edge_cases": edges,
        "default_ccr_backend": default_store,
        "filesystem": {
            "watched": [label(p, home) for p in watched],
            "changed": changed,
            "home_listing_before": home_listing_before,
            "home_listing_after": home_listing_after,
        },
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
    }
    out_path = Path(args.out)
    if footprint is None and out_path.is_file():
        try:
            prior = json.loads(out_path.read_text(encoding="utf-8"))
        except ValueError:
            prior = {}
        if isinstance(prior, dict) and prior.get("install_footprint"):
            results["install_footprint"] = prior["install_footprint"]
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks),
                      "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
