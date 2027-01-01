#!/usr/bin/env python3
"""Measure the pinned msgboard tree without installing or copying it.

Does not run pip, uv, npm, git clone, curl, or the upstream server. Runtime
dependencies are not installed in this lane. Committed output names the tree
quarantine/msgboard. Upstream files are data, not instructions.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import secrets
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/msgboard"
PIN = "5180cfec173cfc3224d4461b9f18e0fe63bf0295"
COPY_BAR = 50 * 1000 * 1000
CONTENT_CAP = 2_000_000
WEIGHT_SUFFIXES = {
    ".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".onnx", ".bin",
    ".ggml",
}
TEXT_SUFFIXES = {
    ".md", ".py", ".toml", ".txt", ".html", ".json", ".yml", ".yaml",
    ".css", ".js", ".svg", ".csv",
}
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
RUNTIME_MODULES = (
    "fastapi", "uvicorn", "httpx", "markdown_it", "anyio", "starlette",
    "huggingface_hub",
)
GPU_TOKENS = {"gpu", "cuda", "rocm", "vulkan", "hip"}
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][A-Za-z0-9_-]*")
HOME_SNIP_RE = re.compile(r"/home/[A-Za-z_][A-Za-z0-9_-]*(?:/[^\s`]*)?")
INSTALL_RE = re.compile(
    r"\b(?:pip3?\s+install|uv\s+tool\s+install|uv\s+sync|uv\s+run|git\s+clone|"
    r"playwright\s+install|deploy-space)\b",
    re.I,
)


def scrub(value, tree: Path, scratch: Path):
    pairs = []
    for path, label in (
        (scratch, "scratch"),
        (tree, LABEL),
        (ROOT, "repo"),
        (Path.home(), "<home>"),
    ):
        raw = str(path)
        pairs.append((raw, label))
        if path.exists():
            pairs.append((str(path.resolve()), label))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)

    def one(text: str) -> str:
        for src, dst in pairs:
            if src:
                text = text.replace(src, dst)
        return HOME_RE.sub("/home/<user>", text)

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [scrub(item, tree, scratch) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, tree, scratch) for key, item in value.items()}
    return value


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_capped(path: Path) -> str | None:
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > CONTENT_CAP:
        return None
    try:
        blob = path.read_bytes()
    except OSError:
        return None
    if b"\0" in blob[:8192]:
        return None
    return blob.decode("utf-8", "replace")


def walk_tree(tree: Path) -> dict:
    files = 0
    bytes_total = 0
    weights = []
    largest = []
    for path in tree.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        files += 1
        try:
            size = path.stat().st_size
        except OSError:
            continue
        bytes_total += size
        rel = path.relative_to(tree).as_posix()
        if path.suffix.lower() in WEIGHT_SUFFIXES:
            weights.append(rel)
        largest.append((size, rel))
    largest.sort(reverse=True)
    return {
        "files": files,
        "bytes": bytes_total,
        "under_50mb": bytes_total < COPY_BAR,
        "weight_files": weights,
        "largest": [{"bytes": size, "path": rel} for size, rel in largest[:8]],
    }


def pyproject_facts(tree: Path) -> dict:
    path = tree / "pyproject.toml"
    text = read_capped(path) or ""
    name = _toml_str(text, "name")
    version = _toml_str(text, "version")
    license_name = _toml_str(text, "license")
    requires = _toml_str(text, "requires-python")
    deps = _dep_list(text)
    gpu = []
    for dep in deps:
        tokens = set(re.findall(r"[a-z0-9]+", dep.lower()))
        hit = sorted(tokens & GPU_TOKENS)
        if hit:
            gpu.append({"dep": dep, "tokens": hit})
    return {
        "name": name,
        "version": version,
        "license": license_name,
        "requires_python": requires,
        "dependencies": deps,
        "gpu_dependencies": gpu,
    }


def _toml_str(text: str, key: str) -> str | None:
    match = re.search(rf'(?m)^{re.escape(key)}\s*=\s*"([^"]*)"', text)
    if match:
        return match.group(1)
    return None


def _dep_list(text: str) -> list[str]:
    match = re.search(r"(?m)^dependencies\s*=\s*\[(.*?)\]", text, re.S)
    if not match:
        return []
    return re.findall(r'"([^"]+)"', match.group(1))


def _function_block(text: str, name: str) -> str:
    """Source of the first def name, through the next def or class at the same indent."""
    lines = text.splitlines()
    start = None
    indent = 0
    prefix = (f"def {name}(", f"async def {name}(")
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith(prefix):
            start = index
            indent = len(line) - len(stripped)
            break
    if start is None:
        return ""
    block = [lines[start]]
    for line in lines[start + 1:]:
        stripped = line.lstrip()
        if stripped and (len(line) - len(stripped)) <= indent and stripped.startswith(("def ", "async def ", "class ")):
            break
        block.append(line)
    return "\n".join(block)


def _imports_hub(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Import) and any(alias.name == "huggingface_hub" for alias in sub.names):
            return True
        if isinstance(sub, ast.ImportFrom) and (sub.module or "") == "huggingface_hub":
            return True
    return False


def _hub_import_site(text: str) -> dict:
    """Class and function that import huggingface_hub. Both are None when absent."""
    empty = {"class_name": None, "function_name": None}
    try:
        parsed = ast.parse(text)
    except SyntaxError:
        return empty
    for node in parsed.body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and _imports_hub(item):
                    return {"class_name": node.name, "function_name": item.name}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _imports_hub(node):
            return {"class_name": None, "function_name": node.name}
    return empty


def source_flags(tree: Path) -> dict:
    server = read_capped(tree / "src" / "msgboard" / "server.py") or ""
    store = read_capped(tree / "src" / "msgboard" / "store.py") or ""
    tasks = read_capped(tree / "src" / "msgboard" / "tasks.py") or ""
    replicate = read_capped(tree / "src" / "msgboard" / "replicate.py") or ""
    readme = read_capped(tree / "README.md") or ""
    run_write = _function_block(server, "_run_write")
    begin_at = run_write.find('conn.execute("BEGIN IMMEDIATE")')
    commit_at = run_write.find('conn.execute("COMMIT")')
    hub = _hub_import_site(replicate)
    hub_lines = [line.strip() for line in replicate.splitlines() if "import huggingface_hub" in line]
    return {
        "server_present": bool(server),
        "single_writer": 'ThreadPoolExecutor(1, thread_name_prefix="msgboard-writer")' in server,
        "begin_immediate_in_run_write": begin_at >= 0 and commit_at > begin_at,
        "cursor_ge_0": "after: int = Query(0, ge=0)" in _function_block(server, "read_messages"),
        "post_idempotency_conflict": (
            'conflict("idempotency_conflict", "this Idempotency-Key was already used with different content")'
            in _function_block(store, "post_message")
        ),
        "empty_page_echoes_after": (
            'cursor = messages[-1]["seq"] if messages else after'
            in _function_block(store, "read_messages")
        ),
        "human_only_answer": (
            'forbidden("only the human owner can answer a task")' in _function_block(tasks, "action")
        ),
        "tasks_filtered_by_owner": "FROM task_items WHERE owner_id = ?" in tasks,
        "hub_import_lines": hub_lines,
        "hub_class": hub["class_name"],
        "hub_function": hub["function_name"],
        "hub_import_lazy": hub["class_name"] == "HfBucketStore" and hub["function_name"] == "__init__",
        "readme_sets_hf_token_and_deploys": (
            "HF_TOKEN" in readme and "write access" in readme and "deploy-space" in readme
        ),
    }


def _control_counts(text: str) -> dict:
    counts: dict[str, int] = {}
    for ch in text:
        if ch in ("\n", "\t"):
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Cc") or 0xE0000 <= ord(ch) <= 0xE007F:
            key = f"U+{ord(ch):04X}"
            counts[key] = counts.get(key, 0) + 1
    return counts


def _snippet(text: str, start: int) -> str:
    line = text[:start].rsplit("\n", 1)[-1] + text[start:].split("\n", 1)[0]
    line = HOME_SNIP_RE.sub("[home-path]", " ".join(line.strip().split()))
    return line[:180]


def scan_text(tree: Path) -> dict:
    lint_hits = []
    lint_total = 0
    all_hits = []
    pattern_total = 0
    install_per_file: dict[str, list[str]] = {}
    hf_token_lines = []
    loadtests_operator_file = False
    skipped = []
    files = 0
    for path in tree.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {"Dockerfile", "QUARANTINE.json"}:
            continue
        rel = f"{LABEL}/{path.relative_to(tree).as_posix()}"
        try:
            size = path.stat().st_size
        except OSError:
            continue
        text = read_capped(path)
        if text is None:
            if size > CONTENT_CAP:
                skipped.append({"path": rel, "bytes": size})
            continue
        files += 1
        dropped = _control_counts(text)
        lint_rows = find_instruction_like(text, lint=True)
        lint_total += len(lint_rows)
        for kind, snippet in lint_rows:
            if len(lint_hits) < 12:
                row = {"path": rel, "kind": kind, "snippet": snippet[:80]}
                if kind == "invisible":
                    row["codepoints"] = dropped
                lint_hits.append(row)
        pattern_rows = find_instruction_like(text, lint=False)
        pattern_total += len(pattern_rows)
        for kind, snippet in pattern_rows:
            if len(all_hits) < 12:
                all_hits.append({"path": rel, "kind": kind, "snippet": snippet[:80]})
        for match in INSTALL_RE.finditer(text):
            bucket = install_per_file.setdefault(rel, [])
            snippet = _snippet(text, match.start())
            if len(bucket) < 2 and snippet not in bucket:
                bucket.append(snippet)
        if path.suffix.lower() == ".md" and "HF_TOKEN" in text:
            for line in text.splitlines():
                if "HF_TOKEN" not in line or len(hf_token_lines) >= 6:
                    continue
                snippet = HOME_SNIP_RE.sub("[home-path]", " ".join(line.strip().split()))[:180]
                if snippet and snippet not in [row["snippet"] for row in hf_token_lines]:
                    hf_token_lines.append({"path": rel, "snippet": snippet})
        if rel.endswith("loadtests/README.md") and "/home/" in text and "operator" in text and "token" in text:
            # Record the fact only. Do not copy the home path into public output.
            loadtests_operator_file = True
    install_hits = []
    for rel in sorted(install_per_file):
        for snippet in install_per_file[rel]:
            if len(install_hits) >= 24:
                break
            install_hits.append({"path": rel, "snippet": snippet})
    return {
        "files_scanned": files,
        "skipped_large": skipped,
        "lint_hits": lint_hits,
        "lint_hit_count": lint_total,
        "lint_hits_stored": len(lint_hits),
        "pattern_hit_count": pattern_total,
        "pattern_hits_capped": all_hits,
        "install_file_count": len(install_per_file),
        "install_files": sorted(install_per_file),
        "install_or_deploy_lines_capped": install_hits,
        "hf_token_doc_lines_capped": hf_token_lines,
        "loadtests_readme_names_operator_token_file": loadtests_operator_file,
        "followed": False,
    }


def runtime_modules() -> dict:
    rows = {}
    for name in RUNTIME_MODULES:
        rows[name] = importlib.util.find_spec(name) is not None
    return rows


def product_imports(repo: Path) -> list[str]:
    found = []
    roots = [repo / "dolioslib", repo / "scripts", repo / "harness", repo / "gui"]
    needles = ("import msgboard", "from msgboard")
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*.py"):
            text = read_capped(path)
            if not text:
                continue
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                if any(name == "msgboard" or name.startswith("msgboard.") for name in names):
                    found.append(path.relative_to(repo).as_posix())
                    break
            else:
                if any(needle in text for needle in needles):
                    # String mentions are not imports. Record only real import nodes above.
                    continue
    return found


def queue_probe(scratch: Path) -> dict:
    path = ROOT / "scripts" / "dolios_jev_230.py"
    spec = importlib.util.spec_from_file_location("msgboard_eval_queue", path)
    if spec is None or spec.loader is None:
        return {"ok": False, "error": "cannot load decision queue module"}
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stamp = secrets.token_hex(4)
    body_dir = scratch / f"queue-body-{stamp}"
    id_dir = scratch / f"queue-id-{stamp}"
    body_dir.mkdir(parents=True, exist_ok=True)
    id_dir.mkdir(parents=True, exist_ok=True)
    job = {"kind": "route", "path": "msgboard-eval"}
    first = module.queue_put(body_dir, job)
    second = module.queue_put(body_dir, dict(job))
    body_lines = [
        line for line in (body_dir / "decision-queue.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    same = module.queue_put(id_dir, {"kind": "route", "path": "one", "request_id": "mb-eval-1"})
    clash = module.queue_put(id_dir, {"kind": "route", "path": "two", "request_id": "mb-eval-1"})
    id_lines = [
        line for line in (id_dir / "decision-queue.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return {
        "body_first_added": bool(first.get("added")),
        "body_second_duplicate": bool(second.get("duplicate")),
        "body_second_added": bool(second.get("added")),
        "body_rows": len(body_lines),
        "id_first_added": bool(same.get("added")),
        "id_conflict": bool(clash.get("conflict")),
        "id_second_added": bool(clash.get("added")),
        "id_rows": len(id_lines),
    }


def prior_trial(repo: Path) -> dict:
    path = repo / "eval" / "evals" / "msgboard" / "results.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"present": False, "error": type(exc).__name__}
    checks = data.get("checks") if isinstance(data.get("checks"), list) else []
    passed = sum(1 for item in checks if isinstance(item, dict) and item.get("result") == "PASS")
    failed = [
        item.get("test") or item.get("note")
        for item in checks
        if isinstance(item, dict) and "result" in item and item.get("result") != "PASS"
    ]
    return {
        "present": True,
        "rerun_this_lane": False,
        "date": data.get("date"),
        "pin": data.get("pin"),
        "checks_total": data.get("checks_total"),
        "checks_passed": data.get("checks_passed"),
        "pass_rows": passed,
        "failed_rows": failed,
        "same_pin": data.get("pin") == PIN,
        "recorded_22": data.get("checks_passed") == 22 and data.get("checks_total") == 22 and passed == 22 and not failed,
        "decision_queue_stored_rows_then": (data.get("existing_decision_queue") or {}).get("stored_rows")
        if isinstance(data.get("existing_decision_queue"), dict) else None,
    }


def sidecar(tree: Path) -> dict:
    path = tree / "QUARANTINE.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    stripped = data.get("stripped") if isinstance(data.get("stripped"), list) else []
    names = []
    for item in stripped:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            names.append(item["path"])
    return {
        "head": data.get("head") if isinstance(data.get("head"), str) else None,
        "provenance": data.get("provenance") if isinstance(data.get("provenance"), str) else None,
        "stripped_paths": names,
    }


def check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "pass": bool(ok), "detail": detail}


def build_checks(facts: dict) -> list[dict]:
    pkg = facts["package"]
    flags = facts["source"]
    queue = facts["queue"]
    prior = facts["prior_trial"]
    side = facts["sidecar"]
    walked = facts["tree_counts"]
    modules = facts["runtime_modules"]
    tools = facts["repo"]
    return [
        check("pin_matches_sidecar", side.get("head") == PIN, f"sidecar head compared with {PIN}"),
        check(
            "license_apache",
            facts["license_header_apache"] and pkg.get("license") == "Apache-2.0",
            "LICENSE header and pyproject license field",
        ),
        check(
            "pyproject_identity",
            pkg.get("name") == "msgboard" and pkg.get("version") == "0.1.0" and pkg.get("requires_python") == ">=3.11",
            "name, version, requires-python",
        ),
        check("tree_under_50mb", walked.get("under_50mb") is True, f"{walked.get('bytes')} bytes"),
        check("no_weight_files", walked.get("weight_files") == [], "weight suffixes"),
        check("no_gpu_dependencies", pkg.get("gpu_dependencies") == [], "direct dependencies"),
        check("hub_import_lazy", flags.get("hub_import_lazy") is True, "import inside HfBucketStore.__init__"),
        check("post_idempotency", flags.get("post_idempotency_conflict") is True, "post_message conflict"),
        check(
            "single_writer",
            flags.get("single_writer") is True and flags.get("begin_immediate_in_run_write") is True,
            "one writer thread; BEGIN IMMEDIATE before COMMIT in _run_write",
        ),
        check("cursor_ge_0", flags.get("cursor_ge_0") is True, "read_messages after Query ge=0"),
        check(
            "empty_page_echoes_cursor",
            flags.get("empty_page_echoes_after") is True,
            "read_messages next_cursor falls back to after",
        ),
        check("human_only_answer", flags.get("human_only_answer") is True, "action forbids a non-human answer"),
        check("tasks_by_owner", flags.get("tasks_filtered_by_owner") is True, "task_items selected by owner_id"),
        check(
            "queue_body_dedupe",
            queue.get("body_first_added") is True
            and queue.get("body_second_duplicate") is True
            and queue.get("body_second_added") is False
            and queue.get("body_rows") == 1,
            "second identical pending job",
        ),
        check(
            "queue_id_conflict",
            queue.get("id_first_added") is True
            and queue.get("id_conflict") is True
            and queue.get("id_second_added") is False
            and queue.get("id_rows") == 1,
            "same request id, different body",
        ),
        check("no_product_import", facts["product_imports"] == [], "dolioslib, scripts, harness, gui"),
        check(
            "not_in_tools_rows",
            tools.get("tools_md") is False and tools.get("tools_json") is False,
            "TOOLS.md and data/tools.json",
        ),
        check(
            "prior_trial_same_pin",
            prior.get("recorded_22") is True and prior.get("same_pin") is True and prior.get("rerun_this_lane") is False,
            "eval/evals/msgboard/results.json counted, not re-executed",
        ),
        check(
            "runtime_deps_absent",
            all(modules.get(name) is False for name in ("fastapi", "uvicorn", "httpx", "markdown_it")),
            "import specs for the local server",
        ),
        check(
            "provenance_untrusted",
            side.get("provenance") == "upstream-untrusted",
            "QUARANTINE.json provenance",
        ),
    ]


def measure(tree: Path, repo: Path, scratch: Path) -> dict:
    side = sidecar(tree)
    license_text = read_capped(tree / "LICENSE") or ""
    tools = (repo / "TOOLS.md").read_text(encoding="utf-8") if (repo / "TOOLS.md").is_file() else ""
    tools_json = ""
    tools_path = repo / "data" / "tools.json"
    if tools_path.is_file():
        tools_json = tools_path.read_text(encoding="utf-8")
    facts = {
        "package": pyproject_facts(tree),
        "source": source_flags(tree),
        "tree_counts": walk_tree(tree),
        "queue": queue_probe(scratch),
        "prior_trial": prior_trial(repo),
        "sidecar": side,
        "runtime_modules": runtime_modules(),
        "product_imports": product_imports(repo),
        "license_header_apache": "Apache License" in license_text[:400] and "Version 2.0" in license_text[:400],
        "repo": {
            "tools_md": "msgboard" in tools.lower(),
            "tools_json": "msgboard" in tools_json.lower(),
            "catalog_fit_present": (repo / "eval" / "catalog-fit" / "msgboard.json").is_file(),
            "integrate_receipt_present": (repo / "eval" / "integrate" / "msgboard" / "receipt.json").is_file(),
        },
    }
    checks = build_checks(facts)
    passed = sum(1 for item in checks if item["pass"])
    init_text = read_capped(tree / "src" / "msgboard" / "__init__.py") or ""
    return {
        "probe": "static-tree-plus-decision-queue",
        "slug": "msgboard",
        "tree": LABEL,
        "pin_expected": PIN,
        "date": "2027-01-01",
        "cloned_this_lane": False,
        "downloaded": False,
        "download_bytes": 0,
        "installed": False,
        "installers_invoked": False,
        "pip_invoked": False,
        "npm_invoked": False,
        "upstream_server_started": False,
        "upstream_pytest_ran": False,
        "tree_copied": False,
        "why_no_http_trial": (
            "fastapi, uvicorn, httpx, and markdown_it are not importable. "
            "This lane does not pip install and does not copy the tree."
        ),
        "hashes": {
            f"{LABEL}/LICENSE": sha256_file(tree / "LICENSE"),
            f"{LABEL}/pyproject.toml": sha256_file(tree / "pyproject.toml"),
            f"{LABEL}/QUARANTINE.json": sha256_file(tree / "QUARANTINE.json"),
            f"{LABEL}/src/msgboard/__init__.py": sha256_file(tree / "src" / "msgboard" / "__init__.py"),
        },
        "version_constant": '__version__ = "0.1.0"' in init_text,
        "checks_total": len(checks),
        "checks_passed": passed,
        "checks": checks,
        "package": facts["package"],
        "source": facts["source"],
        "tree_counts": facts["tree_counts"],
        "queue": facts["queue"],
        "prior_trial": facts["prior_trial"],
        "sidecar": side,
        "runtime_modules": facts["runtime_modules"],
        "product_imports": facts["product_imports"],
        "repo": facts["repo"],
        "text_scan": scan_text(tree),
        "python": {"executable_basename": Path(sys.executable).name, "version": sys.version.split()[0]},
    }


def assert_public(text: str) -> None:
    leaked = []
    if re.search(r"/home/[A-Za-z_]", text):
        leaked.append("home-user")
    if "/.cache/dolios/quarantine" in text:
        leaked.append("absolute-quarantine")
    if re.search(r"/run/user/\d+/", text):
        leaked.append("run-user")
    if "DEVELOP/" in text:
        leaked.append("develop-checkout")
    if leaked:
        raise SystemExit("public output leaked: " + ",".join(leaked))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: probe.py TREE\n")
        return 2
    tree = Path(argv[1])
    if not tree.is_dir():
        sys.stderr.write("tree is not a directory\n")
        return 2
    scratch = ROOT / "tmp" / "ops" / "eval" / "evals" / "msgboard" / "probe-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    payload = scrub(measure(tree, ROOT, scratch), tree, scratch)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    assert_public(text)
    out = Path(__file__).resolve().parent / "lane-results.json"
    out.write_text(text, encoding="utf-8")
    notes = ROOT / "tmp" / "ops" / "eval" / "evals" / "msgboard"
    notes.mkdir(parents=True, exist_ok=True)
    (notes / "probe-run.json").write_text(text, encoding="utf-8")
    summary = f"{payload['checks_passed']}/{payload['checks_total']} checks passed\n"
    (notes / "probe-summary.txt").write_text(summary, encoding="utf-8")
    sys.stdout.write(summary)
    return 0 if payload["checks_passed"] == payload["checks_total"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
