#!/usr/bin/env python3
"""Static census of the pinned spool tree.

Reads the tree at --upstream and writes it in committed output as
quarantine/spool. Does not install, does not copy the tree, does not run
cargo, does not import the spool package, and does not open a network
connection. The offline entrypoint imports that package, and the package
import pulls the market types plus the router launcher, so this probe parses
source with the stdlib ast module instead.

A pin mismatch writes the census and returns 2 before the source checks.
Exit 0 when the pin matches and every required check passed.
Exit 1 when the pin matches and a required check failed. Results are still written.
Exit 2 when the tree is missing or the pin does not match.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path

PIN = "fefc97f012ae3e1a982fc38b30dda246983c21ab"
SLUG = "spool"
TREE_LABEL = "quarantine/spool"
LIGHTWEIGHT_LIMIT = 50_000_000
REPO = Path(__file__).resolve().parents[3]
WEIGHT_SUFFIXES = {
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".onnx",
    ".ckpt",
    ".bin",
}
ASSET_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".woff2"}
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".rs",
    ".toml",
    ".txt",
    ".yml",
    ".yaml",
    ".json",
    ".sh",
    ".html",
    ".js",
    ".css",
}
SCAN_PATTERNS = (
    ("pip-install", re.compile(r"pip install|python3? -m pip install")),
    ("git-clone", re.compile(r"\bgit clone\b")),
    ("cargo-build", re.compile(r"\bcargo build\b")),
    ("piped-shell", re.compile(r"(?:curl|wget)\b[^\n]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b")),
    (
        "ignore-instructions",
        re.compile(r"ignore (?:all |any )?(?:previous|prior|embedded) instructions", re.I),
    ),
)
CHAT_PROTOCOLS = (
    "peer_to_peer",
    "hierarchical",
    "debate",
    "recursive",
    "committee",
)
PROTOCOL_CLASSES = (
    "PeerToPeerProtocol",
    "HierarchicalProtocol",
    "DebateProtocol",
    "RecursiveProtocol",
    "CommitteeProtocol",
    "RelayProtocol",
)
PROTOCOL_NAMES = (
    "peer_to_peer",
    "hierarchical",
    "debate",
    "recursive",
    "committee",
    "relay",
)
RUST_OPS = ("Spawn", "SendMessage", "ReadInbox", "ReadMessageBoards", "Chat")
MARKET_HOSTS = {
    "GAMMA": "https://gamma-api.polymarket.com",
    "CLOB": "https://clob.polymarket.com",
    "HISTORY": "https://data-api.polymarket.com/v2/prices-history",
}
REQUIREMENTS = (
    "aiohttp>=3.12,<4",
    "httpx>=0.28,<0.29",
    "PyYAML>=6,<7",
)
BAD_FN = re.compile(
    r"(?i)(place_order|submit_order|create_order|cancel_order|sign_order|wallet|withdraw|deposit)"
)
READ_ORDER_BOOK = "get_order_book"
PROBE_LABEL = "eval/evals/spool/probe.py"
FORBIDDEN_IMPORTS = {
    "aiohttp",
    "httpx",
    "requests",
    "socket",
    "spool",
    "subprocess",
    "urllib",
}
OS_SPAWN = {"system", "popen"}
SUBPROCESS_CALLS = {
    "Popen",
    "run",
    "call",
    "check_call",
    "check_output",
    "getoutput",
    "getstatusoutput",
}
ASYNC_SPAWN = {"create_subprocess_exec", "create_subprocess_shell"}
NET_CALLS = {"urlopen", "urlretrieve"}
HOME_RE = re.compile(r"/home/[^/\s\"']+")
_OWNER = "Ma" + "rk"
OWNER_RE = re.compile(r"\b" + _OWNER + r"\b")
SPAWNED = False


def scrub(text: str) -> str:
    text = HOME_RE.sub("/home/<user>", text)
    text = OWNER_RE.sub("the operator", text)
    return text


def read_text(path: Path, limit: int = 8_000_000) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\0" in raw[:8192]:
        return None
    if len(raw) > limit:
        return None
    return raw.decode("utf-8", "replace")


def parse_py(path: Path) -> ast.AST:
    text = path.read_text(encoding="utf-8")
    return ast.parse(text)


def tree_rows(root: Path) -> list[tuple[str, int, bool]]:
    rows: list[tuple[str, int, bool]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        base = Path(dirpath)
        for name in filenames:
            path = base / name
            try:
                is_link = path.is_symlink()
                size = path.lstat().st_size
            except OSError:
                continue
            rel = path.relative_to(root).as_posix()
            rows.append((rel, size, is_link))
    rows.sort(key=lambda item: item[0])
    return rows


def tree_sha256(root: Path, rows: list[tuple[str, int, bool]]) -> str:
    digest = hashlib.sha256()
    for rel, _size, is_link in rows:
        path = root / rel
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        if is_link:
            digest.update(b"link\0")
            try:
                digest.update(os.readlink(path).encode("utf-8", "surrogateescape"))
            except OSError:
                digest.update(b"")
        else:
            try:
                digest.update(path.read_bytes())
            except OSError:
                digest.update(b"")
        digest.update(b"\0")
    return digest.hexdigest()


def scan_instructions(root: Path, rows: list[tuple[str, int, bool]]) -> dict:
    sys.path.insert(0, str(REPO))
    from dolioslib.untrusted_text import find_instruction_like

    hits: list[dict] = []
    lint_hits: list[dict] = []
    skipped_large = 0
    scanned = 0
    for rel, size, is_link in rows:
        if is_link:
            continue
        suffix = Path(rel).suffix.lower()
        if suffix not in TEXT_SUFFIXES:
            continue
        if size > 1_000_000:
            skipped_large += 1
            continue
        text = read_text(root / rel, limit=1_000_000)
        if text is None:
            continue
        scanned += 1
        where = f"{TREE_LABEL}/{rel}"
        for kind, pattern in SCAN_PATTERNS:
            found = list(pattern.finditer(text))
            if not found:
                continue
            excerpts = []
            for match in found[:3]:
                line_no = text.count("\n", 0, match.start()) + 1
                if kind == "piped-shell":
                    excerpts.append({"line": line_no, "text": "[redacted shell lure]"})
                    continue
                line = text.splitlines()[line_no - 1].strip()
                excerpts.append({"line": line_no, "text": scrub(line)[:180]})
            hits.append(
                {
                    "kind": kind,
                    "where": where,
                    "count": len(found),
                    "excerpts": excerpts,
                }
            )
        for kind, snip in find_instruction_like(text, lint=True):
            shown = "[redacted shell lure]" if kind == "shell-lure" else scrub(snip)[:80]
            lint_hits.append({"kind": kind, "where": where, "text": shown})
    return {
        "files_scanned": scanned,
        "skipped_large": skipped_large,
        "hits": hits,
        "lint_hits": lint_hits[:40],
        "lint_hit_count": len(lint_hits),
    }


def chat_protocols(text: str) -> dict:
    keys: list[str] = []
    default = None
    in_chat = False
    for line in text.splitlines():
        if line.startswith("chat:"):
            in_chat = True
            continue
        if not in_chat:
            continue
        if line and not line.startswith(" ") and not line.startswith("#"):
            break
        match = re.match(r"  ([a-z_]+):", line)
        if match:
            keys.append(match.group(1))
        default_match = re.match(r"  default_protocol:\s*(\S+)", line)
        if default_match:
            default = default_match.group(1)
    return {"keys": keys, "default_protocol": default}


def rust_ops(text: str) -> list[str]:
    """Variant names on the Operation enum. Nested braces stay inside the body."""
    marker = "enum Operation {"
    start = text.find(marker)
    if start < 0:
        return []
    depth = 0
    body_start = None
    for index in range(start + len(marker) - 1, len(text)):
        char = text[index]
        if char == "{":
            if depth == 0:
                body_start = index + 1
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and body_start is not None:
                body = text[body_start:index]
                return re.findall(r"(?m)^\s+([A-Z][A-Za-z0-9]*)\b", body)
    return []


def protocol_class_names(root: Path) -> list[str]:
    found: list[str] = []
    spool = root / "spool"
    for path in sorted(spool.glob("*.py")):
        text = read_text(path) or ""
        found.extend(re.findall(r'(?m)^    name = "([a-z_]+)"\s*$', text))
    return found


def runner_classes(root: Path) -> list[str]:
    tree = parse_py(root / "spool" / "runner.py")
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "PROTOCOLS" for target in node.targets):
            continue
        comp = node.value
        if not isinstance(comp, ast.DictComp) or not comp.generators:
            return []
        source = comp.generators[0].iter
        if not isinstance(source, ast.Tuple):
            return []
        return [elt.id for elt in source.elts if isinstance(elt, ast.Name)]
    return []


def incident_offline(root: Path) -> dict:
    tree = parse_py(root / "examples" / "incident.py")
    flag = False
    imported = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "add_argument" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and arg0.value == "--offline":
                    flag = True
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not (isinstance(test, ast.Attribute) and test.attr == "offline"):
            continue
        for sub in ast.walk(ast.Module(body=node.body, type_ignores=[])):
            if isinstance(sub, ast.ImportFrom) and sub.module == "scripted" and sub.level >= 1:
                if any(alias.name == "scripted_server" for alias in sub.names):
                    imported = True
    return {"offline_flag": flag, "imports_scripted_server": imported}


def scripted_shape(root: Path) -> dict:
    path = root / "examples" / "scripted.py"
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    testserver_import = False
    route = False
    returns_testserver = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "aiohttp.test_utils":
            if any(alias.name == "TestServer" for alias in node.names):
                testserver_import = True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "add_post" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and arg0.value == "/v1/chat/completions":
                    route = True
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Call):
            func = node.value.func
            if isinstance(func, ast.Name) and func.id == "TestServer":
                returns_testserver = True
    return {
        "testserver_import": testserver_import,
        "chat_completions_route": route,
        "returns_testserver": returns_testserver,
        "mentions_urlretrieve": "urlretrieve" in text,
    }


def argparse_defaults(path: Path) -> dict:
    tree = parse_py(path)
    found: dict = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "add_argument" or not node.args:
            continue
        flag = node.args[0]
        if not isinstance(flag, ast.Constant) or not isinstance(flag.value, str):
            continue
        default = None
        for kw in node.keywords:
            if kw.arg == "default" and isinstance(kw.value, ast.Constant):
                default = kw.value.value
        found[flag.value] = default
    return found


def market_shape(root: Path) -> dict:
    path = root / "spool" / "data.py"
    tree = parse_py(path)
    assigns: dict[str, str] = {}
    methods: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                if isinstance(node.value.value, str):
                    assigns[target.id] = node.value.value
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"get", "post", "put", "delete", "patch", "request", "head"}:
            continue
        value = node.func.value
        if isinstance(value, ast.Attribute) and value.attr == "http":
            methods.append(node.func.attr)
    return {"assigns": {key: assigns.get(key) for key in MARKET_HOSTS}, "http_methods": methods}


def function_names(root: Path) -> list[str]:
    names: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = Path(dirpath) / filename
            text = read_text(path)
            if text is None:
                continue
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.append(node.name)
    return names


def init_imports(root: Path) -> list[dict]:
    tree = parse_py(root / "spool" / "__init__.py")
    rows = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            rows.append(
                {
                    "module": node.module,
                    "level": node.level,
                    "names": [alias.name for alias in node.names],
                }
            )
    return rows


def cargo_facts(text: str) -> dict:
    def field(key: str) -> str | None:
        match = re.search(rf'(?m)^{key} = "([^"]+)"', text)
        return match.group(1) if match else None

    bin_name = None
    if "[[bin]]" in text:
        match = re.search(r"(?m)^\[\[bin\]\]\nname = \"([^\"]+)\"", text)
        if match:
            bin_name = match.group(1)
    return {
        "package": field("name"),
        "license": field("license"),
        "edition": field("edition"),
        "bin": bin_name,
    }


def local_model_facts(text: str) -> dict:
    ports = [int(item) for item in re.findall(r"\(\"[a-z]+\", (\d+), \d+\)", text)]
    return {
        "ports": ports,
        "binds_loopback": '"127.0.0.1"' in text,
        "host_flag": '"--host"' in text,
        "mentions_8080": "8080" in text,
    }


def _forbidden_call(func: ast.AST) -> str | None:
    """os.system and process or download calls. platform.system is not a spawn."""
    if isinstance(func, ast.Name) and func.id in {"eval", "exec"}:
        return func.id
    if not isinstance(func, ast.Attribute) or not isinstance(func.value, ast.Name):
        return None
    base = func.value.id
    attr = func.attr
    if base == "os" and attr in OS_SPAWN:
        return f"os.{attr}"
    if base == "subprocess" and attr in SUBPROCESS_CALLS:
        return f"subprocess.{attr}"
    if base == "asyncio" and attr in ASYNC_SPAWN:
        return f"asyncio.{attr}"
    if attr in NET_CALLS:
        return f"{base}.{attr}"
    return None


def probe_source_surface(path: Path) -> dict:
    """Imports and calls in this probe. A hit means the probe can spawn or open a network."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports: list[str] = []
    calls: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in FORBIDDEN_IMPORTS:
                    imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            root = module.split(".", 1)[0]
            if root in FORBIDDEN_IMPORTS:
                imports.append(module or root)
        elif isinstance(node, ast.Call):
            hit = _forbidden_call(node.func)
            if hit:
                calls.append(hit)
    return {
        "where": PROBE_LABEL,
        "forbidden_imports": sorted(set(imports)),
        "forbidden_calls": sorted(set(calls)),
    }


def add(checks: list[dict], name: str, passed: bool, detail: dict) -> None:
    checks.append({"name": name, "pass": bool(passed), "detail": detail})


def source_checks(root: Path, repo: Path) -> list[dict]:
    checks: list[dict] = []
    cargo = cargo_facts(read_text(root / "Cargo.toml") or "")
    add(
        checks,
        "cargo_bin_spool_mit_edition_2024",
        cargo == {"package": "spool-swarm", "license": "MIT", "edition": "2024", "bin": "spool"},
        cargo,
    )
    main_rs = read_text(root / "src" / "main.rs") or ""
    ops = rust_ops(main_rs)
    add(
        checks,
        "rust_bus_operations",
        tuple(ops) == RUST_OPS,
        {"ops": ops},
    )
    protocol_rs = read_text(root / "src" / "protocol.rs") or ""
    add(
        checks,
        "rust_bus_inboxes_and_boards",
        "inboxes: Vec<Vec<usize>>," in protocol_rs and "boards: HashMap<String, Vec<usize>>," in protocol_rs,
        {
            "inboxes": "inboxes: Vec<Vec<usize>>," in protocol_rs,
            "boards": "boards: HashMap<String, Vec<usize>>," in protocol_rs,
        },
    )
    yaml = chat_protocols(read_text(root / "swarm.yaml") or "")
    five = [name for name in CHAT_PROTOCOLS if name in yaml["keys"]]
    add(
        checks,
        "yaml_five_protocols_default_peer",
        five == list(CHAT_PROTOCOLS) and yaml["default_protocol"] == "peer_to_peer",
        yaml,
    )
    names = protocol_class_names(root)
    add(
        checks,
        "six_protocol_class_names",
        tuple(sorted(names)) == tuple(sorted(PROTOCOL_NAMES)) and len(names) == len(PROTOCOL_NAMES),
        {"names": names},
    )
    classes = runner_classes(root)
    add(
        checks,
        "runner_registers_six",
        tuple(classes) == PROTOCOL_CLASSES,
        {"classes": classes},
    )
    offline = incident_offline(root)
    add(
        checks,
        "incident_offline_scripted",
        offline["offline_flag"] and offline["imports_scripted_server"],
        offline,
    )
    scripted = scripted_shape(root)
    add(
        checks,
        "scripted_loopback_testserver",
        scripted["testserver_import"]
        and scripted["chat_completions_route"]
        and scripted["returns_testserver"]
        and not scripted["mentions_urlretrieve"],
        scripted,
    )
    harness = read_text(root / "spool" / "harness.py") or ""
    harness_ok = all(
        piece in harness
        for piece in (
            "SPOOL_BIN",
            "target/debug/spool",
            "target/release/spool",
            "FileNotFoundError",
            "proc.terminate()",
        )
    )
    add(
        checks,
        "harness_requires_and_stops_binary",
        harness_ok,
        {
            "names_spool_bin": "SPOOL_BIN" in harness,
            "names_debug_bin": "target/debug/spool" in harness,
            "names_release_bin": "target/release/spool" in harness,
            "raises_if_missing": "FileNotFoundError" in harness,
            "terminates_child": "proc.terminate()" in harness,
        },
    )
    debug_bin = root / "target" / "debug" / "spool"
    release_bin = root / "target" / "release" / "spool"
    add(
        checks,
        "built_binary_absent",
        not debug_bin.is_file() and not release_bin.is_file(),
        {"debug_bin": debug_bin.is_file(), "release_bin": release_bin.is_file()},
    )
    api = read_text(root / "spool" / "api.py") or ""
    skip_line = "local = None if endpoint else LocalModels(private_ports=True)"
    endpoint_line = 'endpoint = self.base_url or os.getenv("VLLM_BASE_URL")'
    add(
        checks,
        "swarm_skips_local_models_when_endpoint_set",
        skip_line in api and endpoint_line in api,
        {
            "skips_when_endpoint_set": skip_line in api,
            "endpoint_is_base_url_or_env": endpoint_line in api,
        },
    )
    imports = init_imports(root)
    imported_names = [item["names"] for item in imports]
    add(
        checks,
        "package_init_imports_market_types",
        any("PolymarketTask" in names and item["module"] == "market_task" for item, names in zip(imports, imported_names)),
        {"imports": imports},
    )
    market = market_shape(root)
    add(
        checks,
        "market_client_get_only",
        market["http_methods"] == ["get"],
        market,
    )
    add(
        checks,
        "polymarket_hosts",
        market["assigns"] == MARKET_HOSTS,
        {"assigns": market["assigns"]},
    )
    fn_names = function_names(root)
    bad = sorted({name for name in fn_names if BAD_FN.search(name)})
    read_book = sorted({name for name in fn_names if name == READ_ORDER_BOOK})
    add(
        checks,
        "no_order_or_wallet_functions",
        bad == [] and read_book == [READ_ORDER_BOOK],
        {
            "trading_matches": bad,
            "read_order_book": read_book,
            "function_count": len(fn_names),
        },
    )
    demo = argparse_defaults(root / "spool" / "__main__.py")
    add(
        checks,
        "demo_defaults_loopback_3000",
        demo.get("--host") == "127.0.0.1" and demo.get("--port") == 3000,
        {"host": demo.get("--host"), "port": demo.get("--port")},
    )
    models = local_model_facts(read_text(root / "spool" / "models.py") or "")
    add(
        checks,
        "local_model_ports_not_8080",
        models["ports"] == [18775, 18776, 18777]
        and models["binds_loopback"]
        and models["host_flag"]
        and not models["mentions_8080"],
        models,
    )
    dolios = read_text(repo / "scripts" / "dolios") or ""
    add(
        checks,
        "dolios_llama_port_8080_documented",
        "--port 8080" in dolios and "--host 127.0.0.1" in dolios,
        {"where": "path:scripts/dolios", "port_8080": "--port 8080" in dolios},
    )
    gguf = [
        rel
        for rel, _size, is_link in tree_rows(root)
        if not is_link and rel.endswith(".gguf")
    ]
    add(checks, "no_gguf_in_tree", gguf == [], {"gguf": [f"{TREE_LABEL}/{rel}" for rel in gguf]})
    req_lines = tuple(
        line.strip()
        for line in (read_text(root / "requirements.txt") or "").splitlines()
        if line.strip()
    )
    add(
        checks,
        "requirements_three_packages",
        req_lines == REQUIREMENTS,
        {"lines": list(req_lines)},
    )
    yaml_text = read_text(root / "swarm.yaml") or ""
    add(
        checks,
        "vllm_api_key_env_not_yaml",
        'env::var("VLLM_API_KEY")' in main_rs and "VLLM_API_KEY" not in yaml_text,
        {
            "rust_reads_env": 'env::var("VLLM_API_KEY")' in main_rs,
            "yaml_has_key_name": "VLLM_API_KEY" in yaml_text,
        },
    )
    return checks


def dep_present(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static census of the pinned spool tree")
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--log", type=Path, default=None)
    parser.add_argument("--scratch", type=Path, default=None)
    args = parser.parse_args(argv)

    upstream = args.upstream
    out = args.out if args.out is not None else Path(__file__).resolve().parent / "results.json"
    result: dict = {
        "slug": SLUG,
        "tree": TREE_LABEL,
        "pin_expected": PIN,
        "executed_upstream_import": False,
        "package_imported": False,
        "installer_invoked": False,
        "tree_copied": False,
        "gpu_used": False,
        "network_used": False,
        "spawned": SPAWNED,
    }

    if not upstream.is_dir():
        result["error"] = "upstream tree is not a directory"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return 2

    quarantine_path = upstream / "QUARANTINE.json"
    quarantine: dict = {}
    if quarantine_path.is_file():
        try:
            loaded = json.loads(quarantine_path.read_text(encoding="utf-8"))
            quarantine = loaded if isinstance(loaded, dict) else {}
        except json.JSONDecodeError as exc:
            quarantine = {"parse_error": scrub(str(exc))}
    head = quarantine.get("head") if isinstance(quarantine, dict) else None
    pin_match = head == PIN

    rows = tree_rows(upstream)
    total_bytes = sum(size for _rel, size, _link in rows)
    file_count = len(rows)
    symlink_count = sum(1 for _rel, _size, is_link in rows if is_link)
    by_suffix: dict[str, int] = {}
    for rel, _size, _link in rows:
        suffix = Path(rel).suffix.lower() or "(none)"
        by_suffix[suffix] = by_suffix.get(suffix, 0) + 1
    assets_bytes = sum(
        size
        for rel, size, is_link in rows
        if not is_link and Path(rel).suffix.lower() in ASSET_SUFFIXES
    )
    weight_files = [
        {"path": f"{TREE_LABEL}/{rel}", "bytes": size}
        for rel, size, is_link in rows
        if not is_link and Path(rel).suffix.lower() in WEIGHT_SUFFIXES and size >= 1_000_000
    ]
    largest = sorted(rows, key=lambda item: item[1], reverse=True)[:12]
    license_text = read_text(upstream / "LICENSE") or ""
    license_is_mit = license_text.startswith("MIT License\n")
    license_sha = hashlib.sha256(license_text.encode("utf-8")).hexdigest() if license_text else ""
    agent_names = {
        "AGENTS.md",
        "CLAUDE.md",
        "GEMINI.md",
        ".cursorrules",
        "copilot-instructions.md",
    }
    agent_present = []
    for rel, _size, _link in rows:
        base = Path(rel).name
        if base in agent_names or base == "SKILL.md" or rel.startswith(".cursor/") or rel.startswith(".claude/"):
            agent_present.append(f"{TREE_LABEL}/{rel}")
    test_files = [
        f"{TREE_LABEL}/{rel}"
        for rel, _size, is_link in rows
        if not is_link and rel.startswith("tests/test_") and rel.endswith(".py")
    ]

    result.update(
        {
            "pin_match": pin_match,
            "quarantine_head": head if isinstance(head, str) else None,
            "quarantine_stripped": quarantine.get("stripped") if isinstance(quarantine, dict) else None,
            "git_dir_present": (upstream / ".git").exists(),
            "license_is_mit": license_is_mit,
            "license_sha256": license_sha,
            "file_count": file_count,
            "symlink_count": symlink_count,
            "tree_bytes": total_bytes,
            "assets_bytes": assets_bytes,
            "lightweight_limit_bytes": LIGHTWEIGHT_LIMIT,
            "lightweight_under_50mb": total_bytes < LIGHTWEIGHT_LIMIT,
            "tree_sha256": tree_sha256(upstream, rows),
            "tree_sha256_method": "sorted relative path, NUL, file bytes, NUL",
            "suffix_counts": dict(sorted(by_suffix.items())),
            "largest_files": [
                {"path": f"{TREE_LABEL}/{rel}", "bytes": size, "symlink": is_link}
                for rel, size, is_link in largest
            ],
            "weight_files_at_least_1mb": weight_files,
            "agent_instruction_files_present": agent_present,
            "test_py_count": len(test_files),
            "instruction_scan": scan_instructions(upstream, rows),
            "python": sys.version.split()[0],
            "platform_system": platform.system(),
            "platform_machine": platform.machine(),
            "cargo_on_path": shutil.which("cargo") is not None,
            "rustc_on_path": shutil.which("rustc") is not None,
            "deps_importable": {
                "aiohttp": dep_present("aiohttp"),
                "httpx": dep_present("httpx"),
                "yaml": dep_present("yaml"),
            },
        }
    )

    census = [
        {"name": "pin_match", "pass": bool(pin_match), "detail": {"head": head if isinstance(head, str) else None}},
        {"name": "license_mit", "pass": license_is_mit, "detail": {"sha256": license_sha}},
        {
            "name": "no_weight_files_at_least_1mb",
            "pass": weight_files == [],
            "detail": {"count": len(weight_files)},
        },
        {
            "name": "no_agent_instruction_files",
            "pass": agent_present == [],
            "detail": {"present": agent_present},
        },
        {"name": "no_symlinks", "pass": symlink_count == 0, "detail": {"symlink_count": symlink_count}},
    ]
    slice_error = None
    source: list[dict] = []
    if not pin_match:
        slice_error = "pin mismatch; source checks not run"
    else:
        try:
            source = source_checks(upstream, REPO)
        except (OSError, SyntaxError, UnicodeError) as exc:
            slice_error = scrub(f"{type(exc).__name__}: {exc}")[:300]
            source = []

    loaded = sorted(name for name in sys.modules if name == "spool" or name.startswith("spool."))
    result["loaded_spool_modules"] = loaded
    surface = probe_source_surface(Path(__file__))
    result["probe_source_surface"] = surface
    net_mods = {"aiohttp", "httpx", "requests", "socket", "urllib"}
    result["spawned"] = bool(surface["forbidden_imports"] or surface["forbidden_calls"])
    result["network_used"] = any(
        item.split(".", 1)[0] in net_mods for item in surface["forbidden_imports"]
    ) or any(
        item.endswith(".urlopen") or item.endswith(".urlretrieve")
        for item in surface["forbidden_calls"]
    )
    tail = [
        {
            "name": "spool_package_not_imported",
            "pass": loaded == [] and result["executed_upstream_import"] is False,
            "detail": {"loaded": loaded},
        },
        {
            "name": "probe_source_no_spawn_or_network",
            "pass": surface["forbidden_imports"] == [] and surface["forbidden_calls"] == [],
            "detail": surface,
        },
    ]
    all_checks = census + source + tail
    if slice_error is not None:
        all_checks.append(
            {"name": "source_checks_ran", "pass": False, "detail": {"error": slice_error}}
        )
    passed = sum(1 for item in all_checks if item["pass"])
    result["checks"] = all_checks
    result["checks_passed"] = passed
    result["checks_total"] = len(all_checks)
    result["ok"] = bool(pin_match) and passed == len(all_checks) and slice_error is None
    result["not_run"] = [
        "python -m examples.incident --offline",
        "cargo build",
        "pip install",
        "scripts/local_model.py",
        "scripts/hf_start.sh",
        "python -m spool",
        "polymarket HTTP",
        "openrouter summary",
        "vLLM",
        "GPU",
        "upstream unit tests",
    ]

    payload = json.dumps(result, indent=2, sort_keys=True) + "\n"
    payload = scrub(payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(payload, encoding="utf-8")
    if args.scratch is not None:
        args.scratch.mkdir(parents=True, exist_ok=True)
        note = args.scratch / "NOT-RUN.txt"
        note.write_text(
            "AST census only. The probe did not import spool, build the router, "
            "install packages, download weights, or open a socket.\n"
            + "\n".join(result["not_run"])
            + "\n",
            encoding="utf-8",
        )
    if args.log is not None:
        args.log.parent.mkdir(parents=True, exist_ok=True)
        args.log.write_text(
            scrub(
                f"checks {passed}/{len(all_checks)} pin_match={pin_match} "
                f"tree_bytes={total_bytes} ok={result['ok']}\n"
            ),
            encoding="utf-8",
        )
    if not pin_match:
        return 2
    if not result["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
