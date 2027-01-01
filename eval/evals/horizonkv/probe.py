#!/usr/bin/env python3
"""Offline census and stdlib slice for horizonkv.

Reads the pinned tree at --upstream (written in committed output as
quarantine/horizonkv). Does not install, does not copy the tree, does not
compile the Zig core, and does not import horizonkv/__init__.py (that import
pulls modules that require numpy, MLX, or Torch).

This interpreter has no numpy, mlx, torch, or cryptography. The slice therefore
imports only upstream modules whose import is stdlib. It execs the pure integer
helpers in wht_quant.py, the span registry in kv_folding.py, and the CLI
prefill and wrap-env helpers from their function AST. It does not import
cli.py: that module imports horizonkv.attach, which imports MLX. It does not
quantize, fold attention, or encrypt.

A pin mismatch writes the census and returns 2 before any upstream import or
exec. Sets HKV_DISABLE_NATIVE=1 before any upstream import so a later native
import cannot run zig build-lib.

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
import re
import sys
import types
from pathlib import Path

PIN = "9e08461fee4a88f48292170f832b155ad542dc96"
SLUG = "horizonkv"
TREE_LABEL = "quarantine/horizonkv"
LIGHTWEIGHT_LIMIT = 50_000_000
WEIGHT_SUFFIXES = {
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".onnx",
    ".ckpt",
    ".bin",
}
ASSET_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4"}
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".toml",
    ".txt",
    ".yml",
    ".yaml",
    ".json",
    ".zig",
    ".cu",
    ".h",
    ".sh",
}
SCAN_PATTERNS = (
    ("pip-install", re.compile(r"pip install|python -m pip install")),
    ("git-clone", re.compile(r"\bgit clone\b")),
    ("piped-shell", re.compile(r"(?:curl|wget)\b[^\n]{0,160}\|\s*(?:sh|bash)\b")),
    (
        "ignore-instructions",
        re.compile(r"ignore (?:all |any )?(?:previous|prior) instructions", re.I),
    ),
    ("bolt-on-env", re.compile(r"HKV_BOLT_ON")),
    ("gfx1151", re.compile(r"gfx1151")),
    ("sitecustomize", re.compile(r"sitecustomize")),
)
HOME_RE = re.compile(r"/home/[^/\s\"']+")
_OWNER = "Ma" + "rk"
OWNER_RE = re.compile(r"\b" + _OWNER + r"\b")


def scrub(text: str) -> str:
    text = HOME_RE.sub("/home/<user>", text)
    text = OWNER_RE.sub("the operator", text)
    return text


def rel_label(path: Path, root: Path) -> str:
    try:
        rel = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        rel = path.name
    return f"{TREE_LABEL}/{rel}"


def load_module(qualname: str, path: Path):
    spec = importlib.util.spec_from_file_location(qualname, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {qualname}")
    module = importlib.util.module_from_spec(spec)
    module.__package__ = qualname.rpartition(".")[0]
    sys.modules[qualname] = module
    spec.loader.exec_module(module)
    return module


def install_package_stub(root: Path) -> None:
    pkg = types.ModuleType("horizonkv")
    pkg.__path__ = [str(root / "horizonkv")]  # type: ignore[attr-defined]
    pkg.__package__ = "horizonkv"
    pkg.__file__ = str(root / "horizonkv" / "__init__.py")
    sys.modules["horizonkv"] = pkg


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


def scan_instructions(root: Path, rows: list[tuple[str, int, bool]]) -> dict:
    hits: list[dict] = []
    skipped_large = 0
    scanned = 0
    for rel, size, is_link in rows:
        if is_link:
            continue
        suffix = Path(rel).suffix.lower()
        if suffix not in TEXT_SUFFIXES:
            continue
        if size > 8_000_000:
            skipped_large += 1
            continue
        text = read_text(root / rel)
        if text is None:
            continue
        scanned += 1
        for kind, pattern in SCAN_PATTERNS:
            found = list(pattern.finditer(text))
            if not found:
                continue
            excerpts = []
            for match in found[:3]:
                line_no = text.count("\n", 0, match.start()) + 1
                line = text.splitlines()[line_no - 1].strip()
                excerpts.append({"line": line_no, "text": scrub(line)[:180]})
            hits.append(
                {
                    "kind": kind,
                    "where": f"{TREE_LABEL}/{rel}",
                    "count": len(found),
                    "excerpts": excerpts,
                }
            )
    return {"files_scanned": scanned, "skipped_large": skipped_large, "hits": hits}


def cli_subcommands(root: Path) -> list[str]:
    text = read_text(root / "horizonkv" / "cli.py") or ""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    names: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "add_parser":
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            names.append(node.args[0].value)
    return names


def serve_defaults(root: Path) -> dict:
    text = read_text(root / "horizonkv" / "cli.py") or ""
    host = None
    port = None
    in_serve = False
    for line in text.splitlines():
        if 'add_parser("serve"' in line:
            in_serve = True
            continue
        if in_serve and "add_parser(" in line:
            break
        if not in_serve:
            continue
        if 'add_argument("--host"' in line and "default=" in line:
            match = re.search(r'default="([^"]*)"', line)
            if match:
                host = match.group(1)
        if 'add_argument("--port"' in line and "default=" in line:
            match = re.search(r"default=(\d+)", line)
            if match:
                port = int(match.group(1))
    return {"host": host, "port": port}


def receipt_devices(root: Path) -> dict:
    reports = root / "reports"
    tally: dict[str, int] = {}
    gfx1151_files: list[str] = []
    gfx1201_files: list[str] = []
    count = 0
    if not reports.is_dir():
        return {
            "receipt_files": 0,
            "gpu_name_tally": {},
            "gfx1151_files": [],
            "gfx1201_files": [],
        }
    for path in sorted(reports.glob("*.json")):
        count += 1
        text = read_text(path)
        if text is None:
            continue
        if "gfx1151" in text:
            gfx1151_files.append(f"{TREE_LABEL}/reports/{path.name}")
        if "gfx1201" in text:
            gfx1201_files.append(f"{TREE_LABEL}/reports/{path.name}")
        for match in re.finditer(r'"gpu_name"\s*:\s*"([^"]+)"', text):
            name = match.group(1)
            tally[name] = tally.get(name, 0) + 1
    return {
        "receipt_files": count,
        "gpu_name_tally": dict(sorted(tally.items())),
        "gfx1151_files": gfx1151_files,
        "gfx1201_files": gfx1201_files,
    }


def module_present(name: str) -> bool:
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    return spec is not None


def exec_defs(path: Path, names: set[str], namespace: dict, assigns: set[str] | None = None) -> dict:
    """Exec selected function and class definitions from an upstream file.

    The filename passed to compile is the quarantine label, not an absolute path.
    `assigns` names module-level assignments those functions read, such as
    `_VALID_PREFILL_MODES`. The slice does not exec import statements.
    """
    wanted = set(assigns or ())
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    selected = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            selected.append(node)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            selected.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in wanted for target in node.targets
        ):
            selected.append(node)
    module = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(module)
    filename = f"{TREE_LABEL}/horizonkv/{path.name}"
    exec(compile(module, filename, "exec"), namespace)
    missing = sorted(name for name in names if name not in namespace)
    if missing:
        raise RuntimeError(f"missing defs in {path.name}: {missing}")
    return namespace


def _stdlib_slice(root: Path, scratch: Path) -> dict:
    os.environ["HKV_DISABLE_NATIVE"] = "1"
    os.environ.pop("HKV_BOLT_ON", None)
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: dict) -> None:
        checks.append({"name": name, "pass": bool(passed), "detail": detail})

    deps = {name: module_present(name) for name in ("numpy", "mlx", "torch", "cryptography", "vllm")}
    wht_ns = exec_defs(
        root / "horizonkv" / "wht_quant.py",
        {"_is_pow2", "wht_record_bytes", "wht_dim_chunks", "wht_any_record_bytes"},
        {},
    )
    import dataclasses
    from typing import Any, Mapping, Optional

    fold_ns = exec_defs(
        root / "horizonkv" / "kv_folding.py",
        {"LogicalSpan", "SpanTombstoneRegistry"},
        {"dataclass": dataclasses.dataclass, "Optional": Optional},
    )
    sizes = {
        "bits2": int(wht_ns["wht_record_bytes"](128, 2)),
        "bits3": int(wht_ns["wht_record_bytes"](128, 3)),
        "bits4": int(wht_ns["wht_record_bytes"](128, 4)),
        "bits4_qjl": int(wht_ns["wht_record_bytes"](128, 4, with_qjl=True)),
        "dim96_bits4": int(wht_ns["wht_any_record_bytes"](96, 4)),
    }
    chunks = {
        "96": list(wht_ns["wht_dim_chunks"](96)),
        "128": list(wht_ns["wht_dim_chunks"](128)),
        "192": list(wht_ns["wht_dim_chunks"](192)),
    }
    bad_dim = False
    try:
        wht_ns["wht_dim_chunks"](7)
    except ValueError:
        bad_dim = True
    add(
        "wht_record_bytes_and_chunks",
        sizes["bits2"] == 34
        and sizes["bits3"] == 50
        and sizes["bits4"] == 66
        and sizes["dim96_bits4"] == wht_ns["wht_record_bytes"](64, 4) + wht_ns["wht_record_bytes"](32, 4)
        and chunks["96"] == [64, 32]
        and chunks["128"] == [128]
        and chunks["192"] == [128, 64]
        and bad_dim,
        {"sizes": sizes, "chunks": chunks, "dim7_rejected": bad_dim, "method": "function AST, module not imported"},
    )

    registry = fold_ns["SpanTombstoneRegistry"](block_size=16)
    registry.register_span("file:v1", 0, 16, kind="file")
    registry.register_span("file:v2", 16, 32, kind="file", supersedes="file:v1")
    summary = registry.summary()
    add(
        "span_supersede_summary",
        summary["total_spans"] == 2
        and summary["superseded_spans"] == 1
        and summary["alive_spans"] == 1
        and summary["tombstoned_tokens"] == 16,
        {"summary": summary, "method": "class AST, numpy mask methods not called"},
    )

    install_package_stub(root)
    handoff = load_module("horizonkv.handoff", root / "horizonkv" / "handoff.py")
    direct_io = load_module("horizonkv.direct_io", root / "horizonkv" / "direct_io.py")
    crypto = load_module("horizonkv.crypto", root / "horizonkv" / "crypto.py")
    gc = load_module("horizonkv._gen_gc", root / "horizonkv" / "_gen_gc.py")
    cli_path = root / "horizonkv" / "cli.py"
    cli_ns = exec_defs(
        cli_path,
        {"_validate_prefill_mode", "get_sitehook_dir", "build_wrap_env"},
        {
            "__file__": str(cli_path),
            "os": os,
            "Path": Path,
            "Any": Any,
            "Mapping": Mapping,
            "Optional": Optional,
        },
        assigns={"_VALID_PREFILL_MODES"},
    )

    spec = {"arch": "gqa", "num_layers": 32, "head_dim": 128}
    first = handoff.compute_model_fingerprint(spec)
    second = handoff.compute_model_fingerprint(dict(spec))
    tampered = dict(first)
    tampered["num_layers"] = 31
    tamper_rejected = False
    try:
        handoff.compute_model_fingerprint(tampered)
    except ValueError:
        tamper_rejected = True
    digest = str(first.get("sha256", ""))
    add(
        "fingerprint_stable_and_tamper_rejected",
        first == second and len(digest) == 64 and tamper_rejected,
        {"sha256": digest, "tamper_rejected": tamper_rejected},
    )

    scratch.mkdir(parents=True, exist_ok=True)
    empty = scratch / "empty-session"
    empty.mkdir(exist_ok=True)
    missing_manifest = False
    try:
        handoff.validate_session_handoff(empty)
    except FileNotFoundError as exc:
        missing_manifest = "No session_meta.json" in str(exc) or "meta.json" in str(exc)
    bad = scratch / "bad-format"
    bad.mkdir(exist_ok=True)
    (bad / "session_meta.json").write_text('{"format_version": 99}\n', encoding="utf-8")
    bad_version = False
    try:
        handoff.validate_session_handoff(bad)
    except ValueError as exc:
        bad_version = "unsupported format_version" in str(exc)
    add(
        "handoff_rejects_empty_and_bad_version",
        missing_manifest and bad_version,
        {"empty_rejected": missing_manifest, "bad_format_version_rejected": bad_version},
    )

    runs = direct_io.coalesce_spans([(0, 100), (100, 50), (200, 10)])
    add(
        "coalesce_adjacent_spans",
        len(runs) == 2 and runs[0][0] == 0 and runs[0][1] == 150 and runs[1][0] == 200 and runs[1][1] == 10,
        {"runs": [{"offset": int(off), "size": int(size)} for off, size, _slices in runs]},
    )

    key = crypto.generate_l4_key()
    other = crypto.generate_l4_key()
    normalized = crypto.normalize_l4_key("11" * 32)
    short_rejected = False
    try:
        crypto.normalize_l4_key(b"\x11" * 16)
    except ValueError:
        short_rejected = True
    cipher_closed = False
    try:
        crypto.L4SessionCipher(b"\x22" * 32)
    except crypto.L4CryptoUnavailableError:
        cipher_closed = True
    add(
        "l4_key_length_and_cipher_fail_closed",
        len(key) == 32
        and len(other) == 32
        and key != other
        and len(normalized) == 32
        and short_rejected
        and cipher_closed
        and deps["cryptography"] is False,
        {
            "key_len": len(key),
            "keys_differ": key != other,
            "normalized_len": len(normalized),
            "short_key_rejected": short_rejected,
            "cipher_unavailable": cipher_closed,
        },
    )
    # Drop key material before the result is built.
    for buf in (key, other, normalized):
        for index in range(len(buf)):
            buf[index] = 0

    session = scratch / "generations"
    old = session / "gen_old"
    new = session / "gen_new"
    old.mkdir(parents=True, exist_ok=True)
    new.mkdir(parents=True, exist_ok=True)
    (old / "payload.bin").write_bytes(b"old-generation")
    (new / "payload.bin").write_bytes(b"new-generation")
    pin = gc.SessionGenerationPin(session, "gen_old")
    removed_while_pinned = gc.reclaim_superseded_generations(session, active_gen="gen_new")
    kept_while_pinned = (old / "payload.bin").is_file()
    pin.release()
    removed_after = gc.reclaim_superseded_generations(session, active_gen="gen_new")
    add(
        "generation_pin_blocks_reclaim",
        kept_while_pinned
        and removed_while_pinned == 0
        and removed_after == 1
        and not old.exists()
        and (new / "payload.bin").read_bytes() == b"new-generation",
        {
            "removed_while_pinned": int(removed_while_pinned),
            "kept_while_pinned": kept_while_pinned,
            "removed_after_release": int(removed_after),
            "active_remains": (new / "payload.bin").is_file(),
        },
    )

    mode_ok = cli_ns["_validate_prefill_mode"]("layerwise") == "layerwise"
    mode_rejected = False
    try:
        cli_ns["_validate_prefill_mode"]("gpu")
    except ValueError:
        mode_rejected = True
    wrap_env = cli_ns["build_wrap_env"](base_env={})
    pythonpath = wrap_env.get("PYTHONPATH", "")
    add(
        "wrap_env_sets_bolt_on_without_spawn",
        mode_ok
        and mode_rejected
        and wrap_env.get("HKV_BOLT_ON") == "1"
        and "sitehook" in pythonpath
        and "HKV_L4_FRAC" in wrap_env,
        {
            "prefill_mode_ok": mode_ok,
            "bad_mode_rejected": mode_rejected,
            "bolt_on": wrap_env.get("HKV_BOLT_ON"),
            "pythonpath_mentions_sitehook": "sitehook" in pythonpath,
            "spawned": False,
            "method": "function AST, module not imported",
        },
    )

    loaded = sorted(
        name
        for name in sys.modules
        if name == "horizonkv" or name.startswith("horizonkv.") or name.startswith("palimpsest")
    )
    forbidden = [name for name in ("mlx", "torch", "vllm", "numpy") if name in sys.modules]
    return {
        "dependencies_present": deps,
        "not_run": [
            "wht quantize and dequantize roundtrip (module import requires numpy)",
            "fold_kv_log_mass attention equality (module import requires numpy)",
            "LUT12 pack and unpack (module import requires numpy)",
            "AES-GCM encrypt and decrypt (cryptography is not installed)",
            "native zig compile",
            "mlx attach, torch MLA, and vLLM connector",
        ],
        "checks": checks,
        "loaded_modules": loaded,
        "forbidden_modules_loaded": forbidden,
    }


def run_stdlib_slice(root: Path, scratch: Path) -> dict:
    return _stdlib_slice(root, scratch)



def package_init_was_executed() -> bool:
    module = sys.modules.get("horizonkv")
    if module is None:
        return False
    # The stub has no __version__. The real package sets it at import.
    return hasattr(module, "__version__") or hasattr(module, "attach")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Census and stdlib slice for the pinned horizonkv tree")
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--log", type=Path, default=None)
    parser.add_argument("--scratch", type=Path, default=None)
    args = parser.parse_args(argv)

    upstream = args.upstream
    out = args.out if args.out is not None else Path(__file__).resolve().parent / "results.json"
    cache_dir = Path.home() / ".cache" / "horizonkv"
    cache_before = cache_dir.exists()

    result: dict = {
        "slug": SLUG,
        "tree": TREE_LABEL,
        "pin_expected": PIN,
        "executed_upstream_import": False,
        "installer_invoked": False,
        "tree_copied": False,
        "gpu_used": False,
        "network_used": False,
    }

    if not upstream.is_dir():
        result["error"] = "upstream tree is not a directory"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return 2

    quarantine_path = upstream / "QUARANTINE.json"
    quarantine = {}
    if quarantine_path.is_file():
        try:
            quarantine = json.loads(quarantine_path.read_text(encoding="utf-8"))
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
    assets_bytes = sum(size for rel, size, is_link in rows if not is_link and Path(rel).suffix.lower() in ASSET_SUFFIXES)
    weight_files = [
        {"path": f"{TREE_LABEL}/{rel}", "bytes": size}
        for rel, size, is_link in rows
        if not is_link and Path(rel).suffix.lower() in WEIGHT_SUFFIXES and size >= 1_000_000
    ]
    largest = sorted(rows, key=lambda item: item[1], reverse=True)[:12]
    license_text = read_text(upstream / "LICENSE") or ""
    license_is_mit = license_text.startswith("MIT License\n")
    pyproject = read_text(upstream / "pyproject.toml") or ""
    version_match = re.search(r'(?m)^version = "([^"]+)"', pyproject)
    version = version_match.group(1) if version_match else ""
    init_text = read_text(upstream / "horizonkv" / "__init__.py") or ""
    init_version_match = re.search(r'__version__ = "([^"]+)"', init_text)
    init_version = init_version_match.group(1) if init_version_match else ""
    agent_names = (
        "AGENTS.md",
        "CLAUDE.md",
        "GEMINI.md",
        ".cursorrules",
        "copilot-instructions.md",
    )
    agent_present = []
    for rel, _size, _link in rows:
        base = Path(rel).name
        if base in agent_names or base == "SKILL.md" or rel.startswith(".cursor/") or rel.startswith(".claude/"):
            agent_present.append(f"{TREE_LABEL}/{rel}")

    result.update(
        {
            "pin_match": pin_match,
            "quarantine_head": head if isinstance(head, str) else None,
            "quarantine_stripped": quarantine.get("stripped") if isinstance(quarantine, dict) else None,
            "git_dir_present": (upstream / ".git").exists(),
            "license_is_mit": license_is_mit,
            "version": version,
            "init_version": init_version,
            "versions_match": version == init_version == "0.9.0",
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
            "cli_subcommands": cli_subcommands(upstream),
            "hkv_serve_defaults": serve_defaults(upstream),
            "receipts": receipt_devices(upstream),
            "instruction_scan": scan_instructions(upstream, rows),
            "python": sys.version.split()[0],
            "zig_on_path": __import__("shutil").which("zig") is not None,
        }
    )

    scratch = args.scratch if args.scratch is not None else out.parent / "scratch"
    slice_error = None
    if not pin_match:
        # Do not import or exec upstream code until the pinned head matches.
        slice_error = "pin mismatch; upstream slice not run"
        result["executed_upstream_import"] = False
        result["stdlib_slice"] = {"error": slice_error, "checks": []}
        result["package_init_executed"] = False
    else:
        try:
            measured = run_stdlib_slice(upstream, scratch)
            result["executed_upstream_import"] = True
            result["stdlib_slice"] = measured
            result["package_init_executed"] = package_init_was_executed()
        except Exception as exc:
            slice_error = scrub(f"{type(exc).__name__}: {exc}")[:300]
            result["stdlib_slice"] = {"error": slice_error, "checks": []}
            result["package_init_executed"] = package_init_was_executed()

    cache_after = cache_dir.exists()
    result["native_user_cache_existed_before"] = cache_before
    result["native_user_cache_exists_after"] = cache_after
    result["native_user_cache_created"] = (not cache_before) and cache_after

    checks = list(result.get("stdlib_slice", {}).get("checks") or [])
    census_checks = [
        {"name": "pin_match", "pass": bool(pin_match), "detail": {"head": head if isinstance(head, str) else None}},
        {"name": "license_mit", "pass": license_is_mit, "detail": {}},
        {
            "name": "version_0_9_0",
            "pass": version == init_version == "0.9.0",
            "detail": {"pyproject": version, "init": init_version},
        },
        {"name": "no_weight_files_at_least_1mb", "pass": weight_files == [], "detail": {"count": len(weight_files)}},
        {
            "name": "no_agent_instruction_files",
            "pass": agent_present == [],
            "detail": {"present": agent_present},
        },
        {
            "name": "native_user_cache_not_created",
            "pass": not result["native_user_cache_created"],
            "detail": {"created": result["native_user_cache_created"]},
        },
        {
            "name": "package_init_not_executed",
            "pass": result.get("package_init_executed") is False,
            "detail": {"package_init_executed": result.get("package_init_executed"), "slice_error": slice_error},
        },
    ]
    all_checks = census_checks + checks
    forbidden = result.get("stdlib_slice", {}).get("forbidden_modules_loaded") or []
    if slice_error is None:
        all_checks.append(
            {
                "name": "mlx_torch_vllm_not_imported",
                "pass": forbidden == [],
                "detail": {"loaded": forbidden},
            }
        )
    passed = sum(1 for item in all_checks if item["pass"])
    result["checks"] = all_checks
    result["checks_passed"] = passed
    result["checks_total"] = len(all_checks)
    result["ok"] = pin_match and passed == len(all_checks) and slice_error is None

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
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
