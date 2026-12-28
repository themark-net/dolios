#!/usr/bin/env python3
"""Keyless offline trial of local-deep-research (Entry 240).

The pinned upstream checkout is passed with --upstream (a git checkout of
https://github.com/LearningCircuit/local-deep-research at the card pin).
local-deep-research is installed from that checkout into a venv inside
$DOLIOS_TMP, and this script runs with that venv's python. Pass --venv so the
install footprint is measured. Run it offline, for example:

  unshare -rn env HOME=$DOLIOS_TMP/home XDG_CONFIG_HOME=$DOLIOS_TMP/xdg-config \
    XDG_DATA_HOME=$DOLIOS_TMP/xdg-data XDG_CACHE_HOME=$DOLIOS_TMP/xdg-cache \
    TMPDIR=$DOLIOS_TMP/tmp LDR_DATA_DIR=$DOLIOS_TMP/ldr-data \
    PYTHONDONTWRITEBYTECODE=1 \
    $DOLIOS_TMP/venv/bin/python eval/evals/local-deep-research/probe.py \
    --upstream $DOLIOS_TMP/src --venv $DOLIOS_TMP/venv

The research call is local_deep_research.api.quick_summary with the
source-based strategy and one iteration. The model is an in-process
langchain FakeListChatModel that returns fixed text, and the search backend
is an in-process retriever that returns two fixed documents. No model
server, search engine, or API key is used. The answer text therefore comes
from the fake model; what the trial measures is that the harness retrieves
the documents, numbers them as sources, carries the citations through, and
refuses to answer when the retriever returns nothing.

Writes results.json beside this script unless --out is given. Wall-clock
timings vary between runs; every other field is deterministic.
Exit 0 when the pin matches and every check passed. Exit 1 when the pin
matches but a check failed (results are still written). Exit 2 when the
upstream checkout is missing or is not at the pin, or local_deep_research
cannot be imported; nothing is written in that case.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import List

HERE = Path(__file__).resolve().parent
PIN = "ceec2e8579349f48bb9756eae4c639df900b6bc1"
I2_COPY_BAR_BYTES = 50 * 1000 * 1000

QUERY = "How does Dolios store catalog stages and gate promotion?"
DOCS = [
    {
        "text": "Dolios keeps one JSON stage card per catalog tool under data/stages.",
        "source": "doc://stages",
        "title": "Stage cards",
    },
    {
        "text": "Promotion from I0 to I1 needs R-not-excluded, R-evidence and R-tier-ceiling.",
        "source": "doc://rules",
        "title": "Promotion rules",
    },
]
FAKE_ANSWER = (
    "Dolios stores stage cards as JSON files under data/stages [1]. "
    "Promotion to I1 requires R-not-excluded, R-evidence and R-tier-ceiling [2]."
)
DECOMP_REPLY = (
    "1. Where are Dolios stage cards stored?\n"
    "2. Which rules gate I0 to I1 promotion?\n"
    "3. What is the tier ceiling?"
)
CITATION_DOC = (
    "Stage cards live under data/stages [1]. Promotion to I1 needs three rules [2].\n\n"
    "## Sources\n\n"
    "[1] Stage cards - doc://stages\n"
    "[2] Promotion rules - https://example.org/rules\n"
)
ARXIV_SOURCE = {
    "title": "Attention Is All You Need",
    "link": "https://arxiv.org/abs/1706.03762",
    "authors": ["Ashish Vaswani", "Noam Shazeer"],
    "published": "2017-06-12",
    "source": "arxiv",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def du_bytes(path: Path) -> int | None:
    if not path.exists():
        return None
    proc = subprocess.run(["du", "-sb", str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return int(proc.stdout.split()[0])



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


def snapshot(bases: list[Path]) -> dict[str, str]:
    """Shallow metadata snapshot of the top-level entries of each watched base.

    Only the direct children of each base are listed (os.scandir), and only
    type, size, and mtime are recorded. File contents are never read and
    subdirectories are never recursed into, so a watched HOME that holds very
    large files (disk images, blockchain databases) cannot exhaust memory.
    Directories are compared by name and kind only, so unrelated host activity
    inside them does not flake the check; symlinks are recorded by target and
    never followed.
    """
    out: dict[str, str] = {}
    for base in bases:
        if not base.is_dir():
            continue
        for name, kind in _top_level(base).items():
            out[str(base / name)] = kind
    return out

def state_metadata(state: Path) -> dict[str, str]:
    """Metadata-only listing of the tool's own state dir (~/.local/share/local-deep-research).

    The shallow HOME snapshot compares top-level directories by kind only, so a
    write inside this known state location would otherwise go unnoticed. The
    walk stays inside this one directory, records type, size, and mtime, never
    reads file contents, and never follows symlinks.
    """
    out: dict[str, str] = {}
    try:
        st = state.lstat()
    except FileNotFoundError:
        return {str(state): "absent"}
    except OSError:
        return {str(state): "unreadable"}
    out[str(state)] = "%d:%d" % (st.st_size, st.st_mtime_ns)
    if not state.is_dir() or state.is_symlink():
        return out
    for dirpath, dirnames, filenames in os.walk(state, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in dirnames + sorted(filenames):
            p = Path(dirpath) / name
            try:
                st = p.lstat()
                if p.is_symlink():
                    kind = "link:" + os.readlink(p)
                elif p.is_dir():
                    kind = "dir"
                else:
                    kind = "file"
                out[str(p)] = "%s:%d:%d" % (kind, st.st_size, st.st_mtime_ns)
            except OSError:
                out[str(p)] = "unreadable"
    return out


def label(path: str, roots: list[tuple[str, Path]]) -> str:
    for name, root in roots:
        root_s = str(root)
        if path == root_s:
            return name
        if path.startswith(root_s + "/"):
            return name + "/" + path[len(root_s) + 1:]
    return "<outside-watched-roots>"


def install_footprint(venv: Path | None, direct: list[str]) -> dict | None:
    if venv is None:
        return None
    site = None
    for cand in sorted((venv / "lib").glob("python*/site-packages")):
        site = cand
    names = sorted(
        {d.metadata["Name"] for d in importlib.metadata.distributions(path=[str(site)]) if d.metadata["Name"]}
    ) if site else []
    venv_bytes = du_bytes(venv)
    fp = {
        "venv_bytes": venv_bytes,
        "site_packages_bytes": du_bytes(site) if site else None,
        "package_bytes": du_bytes(site / "local_deep_research") if site else None,
        "torch_bytes": du_bytes(site / "torch") if site else None,
        "nvidia_bytes": du_bytes(site / "nvidia") if site and (site / "nvidia").exists() else 0,
        "installed_distributions": len(names),
        "installed_distribution_names": names,
        "direct_dependencies": len(direct),
        "i2_copy_bar_bytes": I2_COPY_BAR_BYTES,
        "venv_over_i2_copy_bar": (venv_bytes or 0) > I2_COPY_BAR_BYTES,
        "venv_to_i2_copy_bar_ratio": round((venv_bytes or 0) / I2_COPY_BAR_BYTES, 1),
    }
    return fp


def run_console_script(exe: Path, env: dict, td: str) -> subprocess.CompletedProcess:
    """Run a console script in its own session and stop the whole group on failure."""
    cmd = [str(exe), "--help"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          env=env, cwd=td, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=25)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise
        return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--venv", default=None)
    ap.add_argument("--out", default=str(HERE / "results.json"))
    args = ap.parse_args()

    up = Path(args.upstream).resolve()
    if not (up / "src" / "local_deep_research" / "__init__.py").is_file():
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
        capture_output=True, text=True,
    ).stdout.strip()

    sys.dont_write_bytecode = True
    t0 = time.perf_counter()
    try:
        import local_deep_research  # noqa: E402
        from local_deep_research.api import quick_summary  # noqa: E402
    except Exception as exc:  # noqa: BLE001
        print("local_deep_research import failed: %s" % type(exc).__name__, file=sys.stderr)
        return 2
    import_seconds = round(time.perf_counter() - t0, 3)

    from langchain_core.documents import Document
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from langchain_core.retrievers import BaseRetriever

    retriever_queries: list[str] = []

    class FixedRetriever(BaseRetriever):
        docs: List[Document] = []

        def _get_relevant_documents(self, query, *, run_manager):
            retriever_queries.append(query)
            return list(self.docs)

    class EmptyRetriever(BaseRetriever):
        def _get_relevant_documents(self, query, *, run_manager):
            retriever_queries.append(query)
            return []

    docs = [Document(page_content=d["text"], metadata={"source": d["source"], "title": d["title"]}) for d in DOCS]

    def run_summary(**kw):
        t = time.perf_counter()
        try:
            res = quick_summary(**kw)
            err = None
        except Exception as exc:  # noqa: BLE001
            res, err = {}, "%s: %s" % (type(exc).__name__, str(exc)[:300])
        return res, err, round((time.perf_counter() - t) * 1000, 1)

    def summarize(res: dict) -> dict:
        sources = res.get("sources") or []
        return {
            "summary": res.get("summary"),
            "sources_count": res.get("sources_count"),
            "sources": [
                {"index": s.get("index"), "title": s.get("title"), "url": s.get("url")}
                for s in sources if isinstance(s, dict)
            ],
            "iterations": res.get("iterations"),
            "questions": res.get("questions"),
            "error": res.get("error"),
            "citation_markers": sorted(set(re.findall(r"\[(\d+)\]", res.get("summary") or ""))),
        }

    home = Path(os.environ.get("HOME", "")).resolve()
    cwd = Path.cwd().resolve()
    watched = [home, cwd]
    before = snapshot(watched)
    state_dir = home / ".local" / "share" / "local-deep-research"
    state_before = state_metadata(state_dir)

    # 1. source-based quick_summary with fake model + fixed retriever, twice.
    runs = []
    for _ in range(2):
        llm = FakeListChatModel(responses=[FAKE_ANSWER] * 20)
        res, err, ms = run_summary(
            query=QUERY, llms={"fake": llm}, retrievers={"fixed_docs": FixedRetriever(docs=docs)},
            provider="fake", search_tool="fixed_docs", search_strategy="source-based", iterations=1,
        )
        item = summarize(res)
        item["raised"] = err
        item["latency_ms"] = ms
        runs.append(item)
    first, second = runs

    # 2. default langgraph-agent strategy with the same fake model.
    llm = FakeListChatModel(responses=[FAKE_ANSWER] * 20)
    res, err, ms = run_summary(
        query=QUERY, llms={"fake": llm}, retrievers={"fixed_docs": FixedRetriever(docs=docs)},
        provider="fake", search_tool="fixed_docs",
    )
    default_strategy = summarize(res)
    default_strategy["raised"] = err
    default_strategy["latency_ms"] = ms
    default_text = (default_strategy.get("error") or "") + " " + (res.get("formatted_findings") or "") + " " + (err or "")
    default_strategy["mentions_tool_calling"] = "tool calling" in default_text

    # 3. empty retriever.
    llm = FakeListChatModel(responses=["No sources were found."] * 10)
    res, err, ms = run_summary(
        query="Unknown topic", llms={"fake": llm}, retrievers={"empty": EmptyRetriever()},
        provider="fake", search_tool="empty", search_strategy="source-based", iterations=1,
    )
    empty = summarize(res)
    empty["raised"] = err
    empty["latency_ms"] = ms
    empty["says_no_sources"] = "No sources were found" in (res.get("summary") or "")

    # 4. no injected model or retriever (defaults: ollama provider, searxng search).
    res, err, ms = run_summary(query=QUERY, search_strategy="source-based", iterations=1)
    defaults = {"raised": err, "latency_ms": ms, "summary": res.get("summary") if res else None}

    # 5. helpers.
    helpers: dict = {}
    try:
        from local_deep_research.advanced_search_system.questions.decomposition_question import (
            DecompositionQuestionGenerator,
        )
        q = DecompositionQuestionGenerator(FakeListChatModel(responses=[DECOMP_REPLY]), max_subqueries=5) \
            .generate_questions(QUERY, "")
        helpers["decomposition"] = {"subqueries": list(q)}
    except Exception as exc:  # noqa: BLE001
        helpers["decomposition"] = {"raised": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    try:
        from local_deep_research.utilities.citation_normalizer import normalize_citation
        norm = normalize_citation(dict(ARXIV_SOURCE)) or {}
        helpers["normalize_citation"] = {
            "source_engine": norm.get("source_engine"),
            "arxiv_id": norm.get("arxiv_id"),
            "year": norm.get("year"),
            "authors": norm.get("authors"),
            "csl_type": (norm.get("csl_json") or {}).get("type"),
        }
    except Exception as exc:  # noqa: BLE001
        helpers["normalize_citation"] = {"raised": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    try:
        from local_deep_research.exporters.ris_exporter import RISExporter
        out = RISExporter().export(CITATION_DOC)
        content = out.content.decode("utf-8") if isinstance(out.content, bytes) else str(out.content)
        helpers["ris_export"] = {
            "records": content.count("TY  - "),
            "titles": re.findall(r"^TI  - (.*)$", content, re.M),
        }
    except Exception as exc:  # noqa: BLE001
        helpers["ris_export"] = {"raised": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    try:
        from local_deep_research.text_optimization.citation_formatter import CitationFormatter, CitationMode
        modes = {}
        for mode in CitationMode:
            formatted = CitationFormatter(mode).format_document(CITATION_DOC)
            modes[mode.value] = {
                "changed": formatted != CITATION_DOC,
                "output": formatted,
            }
        helpers["citation_formatter"] = modes
    except Exception as exc:  # noqa: BLE001
        helpers["citation_formatter"] = {"raised": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    try:
        from local_deep_research.api.settings_utils import get_default_settings_snapshot
        snap = get_default_settings_snapshot()

        def val(key):
            v = snap.get(key)
            return v.get("value") if isinstance(v, dict) else v
        helpers["default_settings"] = {
            "keys": len(snap),
            "llm.provider": val("llm.provider"),
            "search.tool": val("search.tool"),
            "search.search_strategy": val("search.search_strategy"),
        }
    except Exception as exc:  # noqa: BLE001
        helpers["default_settings"] = {"raised": "%s: %s" % (type(exc).__name__, str(exc)[:200])}

    after = snapshot(watched)
    state_after = state_metadata(state_dir)

    # 6. console scripts, each in a child process with its own isolated HOME.
    bindir = Path(sys.executable).parent  # venv bin, not the resolved system interpreter
    scripts: dict = {}
    import tempfile
    for name in ("ldr-web", "ldr-mcp"):
        exe = bindir / name
        if not exe.exists():
            scripts[name] = {"present": False}
            continue
        with tempfile.TemporaryDirectory(prefix="ldr-script-") as td:
            shome = Path(td) / "home"
            shome.mkdir()
            env = dict(os.environ, HOME=str(shome), XDG_CONFIG_HOME=str(shome / ".config"),
                       XDG_DATA_HOME=str(shome / ".local/share"), XDG_CACHE_HOME=str(shome / ".cache"),
                       TMPDIR=td, PYTHONDONTWRITEBYTECODE="1")
            env.pop("LDR_DATA_DIR", None)
            t = time.perf_counter()
            try:
                if name == "ldr-web":
                    proc = run_console_script(exe, env, td)
                else:
                    proc = subprocess.run([str(exe), "--help"], capture_output=True, text=True, env=env,
                                          timeout=25, cwd=td)
                code, text = proc.returncode, proc.stdout + proc.stderr
                timed_out = False
            except subprocess.TimeoutExpired as exc:
                code, timed_out = None, True
                text = ((exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")) + \
                       ((exc.stderr or b"").decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
            new = sorted(
                "$HOME/" + str(p.relative_to(shome)) for p in shome.rglob("*")
            )
            scripts[name] = {
                "present": True,
                "exit_code": code,
                "timed_out_after_s": 25 if timed_out else None,
                "printed_usage": bool(re.search(r"(?im)^usage:", text)),
                "started_server": "Starting Local Deep Research" in text or "Queue processor" in text,
                "missing_module": (re.search(r"No module named '([^']+)'", text) or [None, None])[1],
                "new_home_paths": new,
                "seconds": round(time.perf_counter() - t, 1),
            }
    pytest_installed = importlib.metadata.packages_distributions().get("pytest") is not None

    roots = [("$HOME", home), ("$CWD", cwd)]
    changed_paths = set(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    changed_paths |= set(k for k in set(state_before) | set(state_after)
                         if state_before.get(k) != state_after.get(k))
    changed = sorted(set(label(p, roots) for p in changed_paths))

    try:
        package_version = importlib.metadata.version("local-deep-research")
    except importlib.metadata.PackageNotFoundError:
        package_version = getattr(local_deep_research, "__version__", None)
    lic = (up / "LICENSE").read_text(encoding="utf-8", errors="replace")[:200]
    pyproject = tomllib.loads((up / "pyproject.toml").read_text(encoding="utf-8"))
    direct = list(pyproject.get("project", {}).get("dependencies", []))
    requires_python = pyproject.get("project", {}).get("requires-python")
    version_file = (up / "src" / "local_deep_research" / "__version__.py").read_text(encoding="utf-8")
    vm = re.search(r'__version__\s*=\s*"([^"]+)"', version_file)

    expected_sources = [
        {"index": "1", "title": "Stage cards", "url": "doc://stages"},
        {"index": "2", "title": "Promotion rules", "url": "doc://rules"},
    ]
    decomp = helpers.get("decomposition", {}).get("subqueries")
    norm = helpers.get("normalize_citation", {})
    ris = helpers.get("ris_export", {})
    checks = {
        "pin_matches": head == PIN,
        "upstream_clean": dirty == "",
        "license_mit": lic.startswith("MIT License"),
        "version_2_1_0": package_version == "2.1.0" and bool(vm) and vm.group(1) == "2.1.0",
        "quick_summary_returned": first["raised"] is None and not first.get("error"),
        "quick_summary_answer_cites_both": first.get("summary") == FAKE_ANSWER
            and first.get("citation_markers") == ["1", "2"],
        "quick_summary_two_sources": first.get("sources") == expected_sources and first.get("sources_count") == 2,
        "quick_summary_deterministic_repeat": (
            first["raised"] is None and first.get("summary") == second.get("summary")
            and first.get("sources") == second.get("sources")
        ),
        "retriever_received_query": QUERY in retriever_queries,
        "empty_retriever_no_fabrication": (
            empty["raised"] is None and empty.get("sources_count") == 0 and empty.get("says_no_sources") is True
        ),
        "decomposition_three_subqueries": decomp == [
            "Where are Dolios stage cards stored?",
            "Which rules gate I0 to I1 promotion?",
            "What is the tier ceiling?",
        ],
        "normalize_citation_arxiv": norm.get("arxiv_id") == "1706.03762" and norm.get("source_engine") == "arxiv"
            and norm.get("year") == 2017,
        "ris_export_two_records": ris.get("records") == 2,
    }

    results = {
        "probe": "keyless-offline-trial",
        "slug": "local-deep-research",
        "pin": PIN,
        "upstream_head": head,
        "upstream_clean": dirty == "",
        "package_version": package_version,
        "version_string": vm.group(1) if vm else None,
        "license": "MIT" if lic.startswith("MIT License") else "unknown",
        "license_sha256": sha256_file(up / "LICENSE"),
        "pyproject_sha256": sha256_file(up / "pyproject.toml"),
        "requires_python": requires_python,
        "python": sys.version.split()[0],
        "import_seconds": import_seconds,
        "call": {
            "api": "local_deep_research.api.quick_summary",
            "search_strategy": "source-based",
            "iterations": 1,
            "llm": "langchain_core FakeListChatModel (in-process, fixed replies)",
            "retriever": "in-process BaseRetriever returning two fixed documents",
            "query": QUERY,
        },
        "environment": {
            "network": "unshare -rn (no network namespace routes) when run as documented",
            "LDR_DATA_DIR_set": bool(os.environ.get("LDR_DATA_DIR")),
            "api_keys": "none",
        },
        "documents": DOCS,
        "quick_summary": {"first": first, "second": second},
        "default_strategy_langgraph_agent": default_strategy,
        "empty_retriever": empty,
        "defaults_no_injection": defaults,
        "helpers": helpers,
        "console_scripts": scripts,
        "pytest_installed": pytest_installed,
        "filesystem": {
            "watched": ["$HOME", "$CWD"],
            "changed": changed,
        },
        "checks": checks,
        "checks_passed": sum(1 for v in checks.values() if v),
        "checks_total": len(checks),
    }
    fp = install_footprint(Path(args.venv).resolve() if args.venv else None, direct)
    out_path = Path(args.out)
    if fp is not None:
        results["install_footprint"] = fp
    elif out_path.is_file():
        try:
            prior = json.loads(out_path.read_text(encoding="utf-8"))
        except ValueError:
            prior = {}
        if isinstance(prior, dict) and prior.get("install_footprint"):
            results["install_footprint"] = prior["install_footprint"]
    text = json.dumps(results, indent=2) + "\n"
    if "/" + "home/" in text:
        print("refusing to write results containing a private home path", file=sys.stderr)
        return 1
    out_path.write_text(text, encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(json.dumps({"checks_passed": results["checks_passed"], "checks_total": len(checks), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
