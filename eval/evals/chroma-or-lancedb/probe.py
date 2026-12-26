#!/usr/bin/env python3
"""Read-only measurements of the pinned Chroma tree.

Does not install, import, or execute upstream code. Does not copy the tree.
Does not run pip, npm, docker, curl, or an upstream test. Does not download
the default ONNX archive. Stdout is a short summary. results.json is written
beside this file. Committed output names the tree quarantine/chroma-or-lancedb.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/chroma-or-lancedb"
PIN = "11f3c7435e71024aa0a2b53710a28d3289d922d1"
LANCEDB_PIN = "3936a8b3bcce8f8e073f3ec6a47e4ca4d3381b92"
COPY_BAR_DECIMAL = 50_000_000
COPY_BAR_MIB = 52_428_800
PULL_LIMIT_BYTES = 25 * 1024 * 1024 * 1024
CONTENT_CAP = 1_000_000
LARGE_FILE = 5 * 1024 * 1024
TEXT_SUFFIXES = {
    ".md", ".mdx", ".py", ".toml", ".yml", ".yaml", ".txt", ".sh",
    ".rst", ".cfg", ".ini", ".ts", ".tsx", ".js", ".mjs", ".rs",
    ".go", ".proto",
}
SKIP_CONTENT_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "dist", ".next",
    "coverage", "target",
}
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".pt", ".pth", ".ckpt", ".onnx", ".bin"}
FACTORIES = (
    "EphemeralClient",
    "PersistentClient",
    "RustClient",
    "HttpClient",
    "AsyncHttpClient",
    "CloudClient",
    "Client",
    "AdminClient",
)
SPEC_NAMES = ("chromadb", "onnxruntime", "tokenizers", "numpy", "httpx", "pydantic")
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][A-Za-z0-9_-]*")
SECRET_NAME_RE = re.compile(
    r"(^|/)(\.env(?:\.[A-Za-z0-9_-]+)?|credentials\.json|id_rsa|id_ed25519|.+\.pem|.+\.key)$",
    re.I,
)
PROC_PATTERNS = (
    ("pip-install", re.compile(r"\bpip3?\s+install\b", re.I)),
    ("uv-pip-install", re.compile(r"\buv\s+pip\s+install\b", re.I)),
    ("docker-run", re.compile(r"\bdocker\s+run\b", re.I)),
    ("docker-compose", re.compile(r"\bdocker(?:\s+|-)compose\b", re.I)),
    ("npm-install", re.compile(r"\bnpm\s+install\b", re.I)),
    ("npx", re.compile(r"\bnpx\s+", re.I)),
    ("helm-install", re.compile(r"\bhelm\s+install\b", re.I)),
    ("sudo", re.compile(r"\bsudo\b", re.I)),
    ("curl-pipe-shell", re.compile(
        r"\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I)),
)
KEYWORD_RES = (
    ("lancedb", re.compile(r"lancedb", re.I)),
    ("table_version_phrase", re.compile(r"table versions?", re.I)),
    ("onnx_archive_url", re.compile(r"chroma-onnx-models\.s3\.amazonaws\.com")),
    ("pysqlite3_binary", re.compile(r"pysqlite3-binary")),
    ("trychroma_api_host", re.compile(r"api\.trychroma\.com")),
    ("lancedb_pin_sha", re.compile(re.escape(LANCEDB_PIN))),
)


def scrub(value, quarantine: Path):
    raw = str(quarantine)
    resolved = str(quarantine.resolve()) if quarantine.exists() else raw
    repo = str(ROOT)

    def one(text: str) -> str:
        text = text.replace(resolved, LABEL).replace(raw, LABEL).replace(repo, "repo")
        return HOME_RE.sub("/home/<user>", text)

    if isinstance(value, str):
        return one(value)
    if isinstance(value, list):
        return [scrub(item, quarantine) for item in value]
    if isinstance(value, dict):
        return {str(key): scrub(item, quarantine) for key, item in value.items()}
    return value


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def looks_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return b"\0" in handle.read(8192)
    except OSError:
        return True


def read_text_capped(path: Path) -> str | None:
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > CONTENT_CAP or looks_binary(path):
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def parse_ast(path: Path) -> ast.AST | None:
    text = read_text_capped(path)
    if text is None:
        return None
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def assigned_string(tree: ast.AST | None, name: str) -> str | None:
    if tree is None:
        return None
    for node in tree.body:  # type: ignore[attr-defined]
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Name)
                and target.id == name
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                return node.value.value
    return None


def module_function_names(tree: ast.AST | None) -> list[str]:
    if tree is None:
        return []
    return [
        node.name
        for node in tree.body  # type: ignore[attr-defined]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def class_method_names(tree: ast.AST | None, class_name: str) -> list[str]:
    if tree is None:
        return []
    for node in tree.body:  # type: ignore[attr-defined]
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return [
                item.name
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
    return []


def method_arg_names(tree: ast.AST | None, class_name: str, method: str) -> list[str]:
    if tree is None:
        return []
    for node in tree.body:  # type: ignore[attr-defined]
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == method:
                return [arg.arg for arg in item.args.args]
    return []


def function_body_only_pass(tree: ast.AST | None, class_name: str, method: str) -> bool | None:
    if tree is None:
        return None
    for node in tree.body:  # type: ignore[attr-defined]
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for item in node.body:
            if not isinstance(item, ast.FunctionDef) or item.name != method:
                continue
            stmts = [
                stmt for stmt in item.body
                if not (
                    isinstance(stmt, ast.Expr)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                )
            ]
            return len(stmts) == 1 and isinstance(stmts[0], ast.Pass)
    return None


def call_contains_onnx(tree: ast.AST | None) -> bool:
    """True when DefaultEmbeddingFunction.__call__ imports and calls ONNXMiniLM_L6_V2."""
    if tree is None:
        return False
    for node in tree.body:  # type: ignore[attr-defined]
        if not isinstance(node, ast.ClassDef) or node.name != "DefaultEmbeddingFunction":
            continue
        for item in node.body:
            if not isinstance(item, ast.FunctionDef) or item.name != "__call__":
                continue
            imported = False
            called = False
            for child in ast.walk(item):
                if (
                    isinstance(child, ast.ImportFrom)
                    and child.module == "chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2"
                    and any(alias.name == "ONNXMiniLM_L6_V2" for alias in child.names)
                ):
                    imported = True
                if (
                    isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Name)
                    and child.func.id == "ONNXMiniLM_L6_V2"
                ):
                    called = True
            return imported and called
    return False


def import_spec_names() -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for name in SPEC_NAMES:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            found[name] = None
            continue
        if spec is None or not spec.origin:
            found[name] = None
            continue
        found[name] = Path(spec.origin).name
    return found


def rel_label(tree: Path, path: Path) -> str:
    try:
        rel = path.resolve().relative_to(tree.resolve()).as_posix()
    except (OSError, ValueError):
        rel = path.name
    return f"{LABEL}/{rel}"


def walk_tree(tree: Path) -> dict:
    files = 0
    dir_count = 0
    total = 0
    symlinks = 0
    executables = 0
    weights: list[dict] = []
    large: list[dict] = []
    secret_names: list[str] = []
    env_templates: list[str] = []
    top: dict[str, int] = {}
    node_modules = False
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dir_count += 1
        current = Path(dirpath)
        try:
            rel_dir = current.relative_to(tree)
        except ValueError:
            continue
        if "node_modules" in rel_dir.parts:
            node_modules = True
        dirnames[:] = [name for name in dirnames if name != ".git"]
        for name in filenames:
            path = current / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                symlinks += 1
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            files += 1
            total += st.st_size
            if st.st_mode & 0o111:
                executables += 1
            rel = path.relative_to(tree).as_posix()
            top_name = rel.split("/", 1)[0]
            top[top_name] = top.get(top_name, 0) + st.st_size
            suffix = path.suffix.lower()
            if suffix in WEIGHT_SUFFIXES:
                weights.append({"path": f"{LABEL}/{rel}", "bytes": st.st_size, "suffix": suffix})
            if st.st_size >= LARGE_FILE:
                large.append({"path": f"{LABEL}/{rel}", "bytes": st.st_size})
            if SECRET_NAME_RE.search("/" + rel):
                lowered = path.name.lower()
                if lowered.endswith(".template") or "example" in lowered or lowered.endswith(".sample"):
                    env_templates.append(f"{LABEL}/{rel}")
                else:
                    secret_names.append(f"{LABEL}/{rel}")
    weights.sort(key=lambda item: item["bytes"], reverse=True)
    large.sort(key=lambda item: item["bytes"], reverse=True)
    top_rows = [
        {"name": name, "bytes": size}
        for name, size in sorted(top.items(), key=lambda item: item[1], reverse=True)
    ]
    return {
        "file_count": files,
        "dir_count": dir_count,
        "total_bytes": total,
        "symlink_count": symlinks,
        "executable_count": executables,
        "node_modules_present": node_modules,
        "git_dir_present": (tree / ".git").exists(),
        "weight_file_count": len(weights),
        "weight_bytes": sum(item["bytes"] for item in weights),
        "weight_files": weights[:20],
        "weight_files_over_1mb": [item for item in weights if item["bytes"] >= 1024 * 1024][:20],
        "large_files_over_5mb": large[:15],
        "large_file_count": len(large),
        "secret_name_count": len(secret_names),
        "secret_name_samples": secret_names[:20],
        "env_template_count": len(env_templates),
        "env_templates": env_templates[:20],
        "top_level_bytes": top_rows[:30],
        "lightweight_under_50mb_decimal": total < COPY_BAR_DECIMAL,
        "lightweight_under_50mib": total < COPY_BAR_MIB,
        "download_over_25gb": total > PULL_LIMIT_BYTES,
    }


def scan_text(tree: Path) -> dict:
    files_scanned = 0
    files_skipped_large = 0
    lint_count = 0
    extra_count = 0
    lint_hits: list[dict] = []
    extra_hits: list[dict] = []
    proc_counts = {name: 0 for name, _pat in PROC_PATTERNS}
    keyword_counts = {name: 0 for name, _pat in KEYWORD_RES}
    shell_lures: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dirnames[:] = [name for name in dirnames if name not in SKIP_CONTENT_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {
                "Dockerfile", "Makefile", "LICENSE",
            }:
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > CONTENT_CAP:
                files_skipped_large += 1
                continue
            text = read_text_capped(path)
            if text is None:
                continue
            files_scanned += 1
            rel = rel_label(tree, path)
            lint = find_instruction_like(text, lint=True)
            extra = find_instruction_like(text, lint=False)
            extra_only = [hit for hit in extra if hit not in lint]
            lint_count += len(lint)
            extra_count += len(extra_only)
            for kind, snippet in lint:
                if len(lint_hits) < 40:
                    lint_hits.append({
                        "kind": kind,
                        "path": rel,
                        "snippet": snippet[:120],
                        "followed": False,
                    })
            for kind, snippet in extra_only:
                if len(extra_hits) < 20:
                    extra_hits.append({
                        "kind": kind,
                        "path": rel,
                        "snippet": snippet[:120],
                        "followed": False,
                    })
            for proc_name, pattern in PROC_PATTERNS:
                matches = list(pattern.finditer(text))
                proc_counts[proc_name] += len(matches)
                if proc_name == "curl-pipe-shell":
                    for match in matches:
                        if len(shell_lures) < 15:
                            shell_lures.append({
                                "path": rel,
                                "snippet": match.group(0)[:160],
                                "followed": False,
                            })
            for key, pattern in KEYWORD_RES:
                keyword_counts[key] += len(pattern.findall(text))
    return {
        "files_scanned": files_scanned,
        "files_skipped_over_cap": files_skipped_large,
        "lint_hit_count": lint_count,
        "extra_hit_count": extra_count,
        "lint_hits_stored": lint_hits,
        "extra_hits_stored": extra_hits,
        "procedure_counts": proc_counts,
        "keyword_counts": keyword_counts,
        "curl_pipe_shell_samples": shell_lures,
    }


def _rust_member_count(text: str) -> int:
    match = re.search(r"(?m)^members\s*=\s*\[([^\]]*)\]", text)
    if not match:
        return 0
    return len(re.findall(r'"rust/[^"]+"', match.group(1)))


def string_constant(tree: ast.AST | None, class_name: str, attr: str) -> str | None:
    if tree is None:
        return None
    for node in tree.body:  # type: ignore[attr-defined]
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for item in node.body:
            if not isinstance(item, ast.Assign):
                continue
            for target in item.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == attr
                    and isinstance(item.value, ast.Constant)
                    and isinstance(item.value.value, str)
                ):
                    return item.value.value
    return None


def interface_facts(tree: Path) -> dict:
    init_path = tree / "chromadb" / "__init__.py"
    init_tree = parse_ast(init_path)
    types_path = tree / "chromadb" / "api" / "types.py"
    types_tree = parse_ast(types_path)
    collection_path = tree / "chromadb" / "api" / "models" / "Collection.py"
    collection_tree = parse_ast(collection_path)
    onnx_path = tree / "chromadb" / "utils" / "embedding_functions" / "onnx_mini_lm_l6_v2.py"
    onnx_tree = parse_ast(onnx_path)
    posthog_path = tree / "chromadb" / "telemetry" / "product" / "posthog.py"
    posthog_tree = parse_ast(posthog_path)
    telemetry_path = tree / "chromadb" / "telemetry" / "product" / "__init__.py"
    config_text = read_text_capped(tree / "chromadb" / "config.py") or ""
    readme = read_text_capped(tree / "README.md") or ""
    pyproject = read_text_capped(tree / "pyproject.toml") or ""
    license_text = read_text_capped(tree / "LICENSE") or ""
    license_lines = [line.strip() for line in license_text.splitlines() if line.strip()]
    init_text = read_text_capped(init_path) or ""
    telemetry_text = read_text_capped(telemetry_path) or ""
    install_sh = tree / "bin" / "test-package" / "install.sh"
    names = set(module_function_names(init_tree))
    collection_methods = class_method_names(collection_tree, "Collection")
    query_args = method_arg_names(collection_tree, "Collection", "query")
    get_args = method_arg_names(collection_tree, "Collection", "get")
    add_args = method_arg_names(collection_tree, "Collection", "add")
    dep_line = ""
    for line in pyproject.splitlines():
        if line.startswith("dependencies = "):
            dep_line = line
            break
    return {
        "version": assigned_string(init_tree, "__version__"),
        "version_matches_card_tag_1_5_9": assigned_string(init_tree, "__version__") == "1.5.9",
        "factories_defined": [name for name in FACTORIES if name in names],
        "factories_missing": [name for name in FACTORIES if name not in names],
        "import_checks_sqlite_3_35": "sqlite3.sqlite_version_info < (3, 35, 0)" in init_text,
        "import_can_call_pip_module": "subprocess.check_call" in init_text and "pysqlite3-binary" in init_text,
        "persistent_default_path_dot_chroma": 'path: Union[str, Path] = "./chroma"' in init_text,
        "ephemeral_sets_is_persistent_false": "settings.is_persistent = False" in init_text,
        "cloud_default_host_trychroma": 'cloud_host: str = "api.trychroma.com"' in init_text,
        "console_script_chroma": 'chroma = "chromadb.cli.cli:app"' in pyproject,
        "build_backend_maturin": 'build-backend = "maturin"' in pyproject,
        "rust_workspace_member_count": _rust_member_count(read_text_capped(tree / "Cargo.toml") or ""),
        "requires_python": (
            re.search(r'requires-python\s*=\s*"([^"]+)"', pyproject).group(1)
            if re.search(r'requires-python\s*=\s*"([^"]+)"', pyproject)
            else None
        ),
        "classifier_names_apache": "Apache Software License" in pyproject,
        "dependency_names_present": {
            "onnxruntime": "onnxruntime" in dep_line,
            "kubernetes": "kubernetes" in dep_line,
            "grpcio": "grpcio" in dep_line,
            "httpx": "httpx" in dep_line,
            "tokenizers": "tokenizers" in dep_line,
        },
        "license_first_nonempty_line": license_lines[0] if license_lines else "",
        "license_second_nonempty_line": license_lines[1] if len(license_lines) > 1 else "",
        "license_header_is_apache_2": (
            bool(license_lines)
            and license_lines[0] == "Apache License"
            and len(license_lines) > 1
            and license_lines[1].startswith("Version 2.0")
        ),
        "default_ef_calls_onnx_minilm": call_contains_onnx(types_tree),
        "onnx_model_name": string_constant(onnx_tree, "ONNXMiniLM_L6_V2", "MODEL_NAME"),
        "onnx_download_url": string_constant(onnx_tree, "ONNXMiniLM_L6_V2", "MODEL_DOWNLOAD_URL"),
        "onnx_sha256": string_constant(onnx_tree, "ONNXMiniLM_L6_V2", "_MODEL_SHA256"),
        "onnx_archive_name": string_constant(onnx_tree, "ONNXMiniLM_L6_V2", "ARCHIVE_FILENAME"),
        "collection_has_add_get_query": all(
            name in collection_methods for name in ("add", "get", "query")
        ),
        "add_accepts_documents_and_embeddings": "documents" in add_args and "embeddings" in add_args,
        "query_where_is_metadata_filter": "where" in query_args,
        "get_where_is_metadata_filter": "where" in get_args,
        "anonymized_telemetry_default_true": "anonymized_telemetry: bool = True" in config_text,
        "telemetry_impl_posthog": 'chromadb.telemetry.product.posthog.Posthog' in config_text,
        "posthog_capture_body_is_only_pass": function_body_only_pass(posthog_tree, "Posthog", "capture"),
        "telemetry_user_id_path_assigned": "telemetry_user_id" in telemetry_text,
        "readme_mentions_pip_install_chromadb": "pip install chromadb" in readme,
        "readme_mentions_npm_install_chromadb": "npm install chromadb" in readme,
        "readme_mentions_chroma_run": "chroma run --path" in readme,
        "readme_example_uses_client_add_query": all(
            piece in readme for piece in ("chromadb.Client()", "collection.add(", "collection.query(")
        ),
        "readme_cloud_under_30_seconds_claim": "under 30 seconds" in readme,
        "readme_license_line_apache": "Apache 2.0" in readme,
        "package_install_script_present": install_sh.is_file(),
        "package_install_script_creates_venv": "python3 -m venv venv" in (read_text_capped(install_sh) or ""),
    }


def stripped_absent(tree: Path, sidecar: dict) -> list[dict]:
    rows = []
    raw = sidecar.get("stripped") if isinstance(sidecar, dict) else None
    if not isinstance(raw, list):
        return rows
    for item in raw:
        if not isinstance(item, dict):
            continue
        rel = item.get("path")
        if not isinstance(rel, str) or not rel or rel.startswith("/") or ".." in rel.split("/"):
            continue
        path = tree.joinpath(*rel.split("/"))
        rows.append({
            "path": f"{LABEL}/{rel}",
            "kind": item.get("kind"),
            "present_after_strip": path.exists(),
        })
    return rows


def sibling_names(tree: Path) -> list[str]:
    parent = tree.parent
    names = []
    try:
        for child in sorted(parent.iterdir(), key=lambda item: item.name):
            if child.name == tree.name:
                continue
            names.append(child.name)
    except OSError:
        return []
    return names[:40]


def measure(tree: Path, repo: Path) -> dict:
    sidecar_path = tree / "QUARANTINE.json"
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        sidecar = {}
    head = sidecar.get("head") if isinstance(sidecar, dict) else None
    walked = walk_tree(tree)
    scanned = scan_text(tree)
    facts = interface_facts(tree)
    hashes = {}
    for rel in (
        "LICENSE",
        "README.md",
        "QUARANTINE.json",
        "pyproject.toml",
        "chromadb/__init__.py",
        "chromadb/api/types.py",
        "chromadb/api/models/Collection.py",
        "chromadb/utils/embedding_functions/onnx_mini_lm_l6_v2.py",
        "chromadb/telemetry/product/posthog.py",
        "chromadb/telemetry/product/__init__.py",
        "chromadb/config.py",
        "Cargo.toml",
    ):
        hashes[f"{LABEL}/{rel}"] = sha256_file(tree / rel)
    tools = (repo / "TOOLS.md").read_text(encoding="utf-8") if (repo / "TOOLS.md").is_file() else ""
    tools_json = ""
    tools_json_path = repo / "data" / "tools.json"
    if tools_json_path.is_file():
        tools_json = tools_json_path.read_text(encoding="utf-8")
    card_path = repo / "data" / "stages" / "chroma-or-lancedb.json"
    card_text = card_path.read_text(encoding="utf-8") if card_path.is_file() else ""
    return {
        "probe": "static-tree",
        "slug": "chroma-or-lancedb",
        "tree": LABEL,
        "pin_expected": PIN,
        "lancedb_pin_on_card": LANCEDB_PIN,
        "lancedb_pin_sha_hits_in_scanned_text": scanned["keyword_counts"]["lancedb_pin_sha"],
        "sidecar_head": head if isinstance(head, str) else None,
        "sidecar_head_matches_pin": head == PIN,
        "sidecar_provenance": sidecar.get("provenance") if isinstance(sidecar, dict) else None,
        "sidecar_url": sidecar.get("url") if isinstance(sidecar, dict) else None,
        "stripped_paths": stripped_absent(tree, sidecar if isinstance(sidecar, dict) else {}),
        "pin_git_verified": False,
        "cloned_this_lane": False,
        "downloaded": False,
        "download_bytes": 0,
        "onnx_archive_fetched": False,
        "installed": False,
        "installers_invoked": False,
        "pip_invoked": False,
        "npm_invoked": False,
        "docker_invoked": False,
        "curl_invoked": False,
        "upstream_imported": False,
        "upstream_tests_ran": False,
        "server_started": False,
        "hello_world_executed": False,
        "tree_copied": False,
        "why_not_imported": (
            "chromadb/__init__.py checks sqlite3 at import and, when the process "
            "detects Colab and sqlite is older than 3.35.0, calls the pip module "
            "to install a sqlite wheel. The default embedding path downloads an "
            "ONNX archive into the user cache on first use. This lane does not "
            "execute upstream code and does not install it."
        ),
        "python": {
            "executable_basename": Path(sys.executable).name,
            "version": sys.version.split()[0],
        },
        "import_spec_origin_basenames": import_spec_names(),
        "sibling_dir_names": sibling_names(tree),
        "lancedb_sibling_present": any("lance" in name.lower() for name in sibling_names(tree)),
        "hashes": hashes,
        "interface": facts,
        "tree_counts": walked,
        "text_scan": scanned,
        "repo": {
            "tools_md_has_chroma_row": "Chroma" in tools and "chroma-core/chroma" in tools,
            "tools_json_mentions_chroma": "chroma" in tools_json.lower(),
            "catalog_fit_present": (repo / "eval" / "catalog-fit" / "chroma-or-lancedb.json").is_file(),
            "integrate_receipt_present": (
                repo / "eval" / "integrate" / "chroma-or-lancedb" / "receipt.json"
            ).is_file(),
            "smoke_receipt_present": (
                repo / "pipelines" / "smoke" / "chroma-or-lancedb" / "latest.json"
            ).is_file(),
            "card_present": card_path.is_file(),
            "card_bytes": card_path.stat().st_size if card_path.is_file() else 0,
            "card_mentions_lancedb_pin": LANCEDB_PIN in card_text,
        },
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: probe.py TREE\n")
        return 2
    tree = Path(argv[1])
    if not tree.is_dir():
        sys.stderr.write("tree is not a directory\n")
        return 2
    started = time.monotonic()
    payload = scrub(measure(tree, ROOT), tree)
    elapsed = round(time.monotonic() - started, 3)
    payload["probe_seconds"] = elapsed
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    out = Path(__file__).resolve().parent / "results.json"
    out.write_text(text, encoding="utf-8")
    scratch = ROOT / "tmp" / "ops" / "eval" / "evals" / "chroma-or-lancedb"
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "probe-results.json").write_text(text, encoding="utf-8")
    summary = (
        "probe static-tree wrote results.json\n"
        + "files="
        + str(payload["tree_counts"]["file_count"])
        + " bytes="
        + str(payload["tree_counts"]["total_bytes"])
        + " seconds="
        + str(elapsed)
        + " version="
        + str(payload["interface"]["version"])
        + " pin_match="
        + str(payload["sidecar_head_matches_pin"])
        + "\n"
    )
    (scratch / "probe.log").write_text(summary, encoding="utf-8")
    sys.stdout.write(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
