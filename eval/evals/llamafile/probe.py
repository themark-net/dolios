#!/usr/bin/env python3
"""Read-only measurements of the pinned llamafile tree.

Does not install, does not run make, does not download cosmocc, and does not
execute an upstream installer. A binary is invoked only when one is already
present, and only with --version. Paths in the result use the label
quarantine/llamafile.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/llamafile"
PIN = "334e66444a96d5429fd2d667301bd067029b1eb5"
COPY_BAR_BYTES = 52_428_800
COPY_BAR_DECIMAL = 50_000_000
TEXT_EXT = {
    ".md", ".txt", ".rst", ".sh", ".py", ".json", ".mk", ".1",
    ".yml", ".yaml", ".patch", ".toml",
}
TEXT_NAMES = {"makefile", "readme", "license", "quarantine.json", "contributing.md"}
SCAN_CAP = 400_000
KEEP_KINDS = (
    "shell-lure", "agent-directive", "override", "concealment",
    "fence", "role", "template",
)
INTERESTING_KEYS = {
    "general.architecture",
    "general.name",
    "general.basename",
    "general.size_label",
    "general.finetune",
    "general.file_type",
}
WHICH = (
    "llamafile", "ollama", "cosmocc", "make", "gmake", "cc", "gcc",
    "wget", "curl", "unzip", "python3", "nvcc", "hipcc", "glslc",
)
HASH_RELS = (
    "LICENSE",
    "README.md",
    "QUARANTINE.json",
    "llamafile/version.h",
    "llamafile/decision.h",
    "llamafile/decision.cpp",
    "Makefile",
    "docs/security.md",
    "docs/source_installation.md",
    "docs/skills/llamafile/building.md",
    "build/download-cosmocc.sh",
    "build/config.mk",
    ".gitmodules",
)
ENGINE_DIRS = (
    "llama.cpp",
    "whisper.cpp",
    "stable-diffusion.cpp",
    "transcribe.cpp",
    "agent.cpp",
    "third_party/zipalign",
)
SOURCE_HITS = (
    "llamafile/decision.cpp",
    "llamafile/decision.h",
    "llamafile/chatbot_cli.cpp",
    "llamafile/chatbot_api.cpp",
    "llamafile/main.cpp",
)
GPU_SCRIPTS = (
    "llamafile/cuda.sh",
    "llamafile/rocm.sh",
    "llamafile/vulkan.sh",
    "llamafile/metal.c",
    "llamafile/sandbox.c",
)


def scrub(text: str) -> str:
    """Drop absolute home paths and private checkout paths from stored text."""
    out = []
    for line in text.splitlines():
        if "/home/" in line or "DEVELOP" in line:
            continue
        out.append(line)
    return "\n".join(out)


def which_class(name: str) -> str:
    found = shutil.which(name)
    if not found:
        return "absent"
    if found.startswith("/usr/local/"):
        return "usr-local"
    if found.startswith("/usr/bin/") or found.startswith("/bin/"):
        return "usr-bin"
    if "/home/" in found or found.startswith("/root/"):
        return "home-omitted"
    return "other-nonhome"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def read_version(text: str) -> dict:
    majors = minors = patches = None
    for line in text.splitlines():
        if line.startswith("#define LLAMAFILE_MAJOR "):
            majors = int(line.split()[-1])
        elif line.startswith("#define LLAMAFILE_MINOR "):
            minors = int(line.split()[-1])
        elif line.startswith("#define LLAMAFILE_PATCH "):
            patches = int(line.split()[-1])
    if None in (majors, minors, patches):
        return {"parsed": False}
    return {
        "parsed": True,
        "major": majors,
        "minor": minors,
        "patch": patches,
        "string": f"{majors}.{minors}.{patches}",
    }


def u32(data: bytes, index: int) -> tuple[int, int]:
    return struct.unpack_from("<I", data, index)[0], index + 4


def u64(data: bytes, index: int) -> tuple[int, int]:
    return struct.unpack_from("<Q", data, index)[0], index + 8


def read_string(data: bytes, index: int) -> tuple[str, int]:
    length, index = u64(data, index)
    if length > 1_000_000 or index + length > len(data):
        raise ValueError("string out of range")
    raw = data[index:index + length]
    index += length
    return raw.decode("utf-8", "replace"), index


_SCALAR = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}


def skip_value(data: bytes, index: int, value_type: int) -> int:
    if value_type in _SCALAR:
        return index + _SCALAR[value_type]
    if value_type == 8:
        _text, index = read_string(data, index)
        return index
    if value_type == 9:
        elem, index = u32(data, index)
        count, index = u64(data, index)
        if count > 1_000_000:
            raise ValueError("array too long")
        if elem == 8:
            for _ in range(count):
                _text, index = read_string(data, index)
            return index
        if elem == 9:
            raise ValueError("nested array")
        size = _SCALAR.get(elem)
        if size is None:
            raise ValueError("unknown array element")
        return index + count * size
    raise ValueError(f"unknown type {value_type}")


def scalar_value(data: bytes, index: int, value_type: int) -> tuple[object, int]:
    if value_type == 8:
        return read_string(data, index)
    if value_type == 7:
        return bool(data[index]), index + 1
    if value_type in (4, 5):
        number, index = u32(data, index)
        if value_type == 5 and number >= 0x80000000:
            number -= 0x100000000
        return number, index
    if value_type in (10, 11):
        number, index = u64(data, index)
        return number, index
    if value_type == 0:
        return data[index], index + 1
    raise ValueError("not a kept scalar")


def parse_gguf(path: Path) -> dict:
    size = path.stat().st_size
    with path.open("rb") as handle:
        blob = handle.read(min(size, 2_000_000))
    out: dict = {
        "bytes": size,
        "magic_ok": blob[:4] == b"GGUF",
        "parsed": False,
    }
    if not out["magic_ok"] or len(blob) < 24:
        return out
    version, index = u32(blob, 4)
    tensors, index = u64(blob, index)
    pairs, index = u64(blob, index)
    out.update({"version": version, "tensor_count": tensors, "metadata_pairs": pairs})
    kept: dict = {}
    decision_keys: list[str] = []
    limit = min(int(pairs), 200)
    try:
        for _ in range(limit):
            key, index = read_string(blob, index)
            value_type, index = u32(blob, index)
            want = key in INTERESTING_KEYS or key.endswith(".decision.type")
            if want and value_type != 9:
                try:
                    value, index = scalar_value(blob, index, value_type)
                except ValueError:
                    index = skip_value(blob, index, value_type)
                    continue
                kept[key] = value
                if key.endswith(".decision.type"):
                    decision_keys.append(key)
            else:
                index = skip_value(blob, index, value_type)
        out["parsed"] = True
    except (ValueError, struct.error):
        out["parse_error"] = True
    out["metadata"] = kept
    out["decision_type_keys"] = decision_keys
    out["metadata_truncated"] = pairs > limit or index >= len(blob) - 1
    return out


def looks_text(path: Path) -> bool:
    name = path.name.lower()
    if name in TEXT_NAMES or path.suffix.lower() in TEXT_EXT:
        return True
    return False


def walk(root: Path) -> dict:
    files = 0
    bytes_total = 0
    symlinks = 0
    dirs = 0
    top: dict[str, dict] = {}
    gguf: list[Path] = []
    weight_ext = {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".bin"}
    weight_files = 0
    weight_bytes = 0
    weight_rels: list[str] = []
    llamafile_bins: list[dict] = []
    scan_files = 0
    scan_skipped_large = 0
    hits: list[dict] = []
    hit_counts: dict[str, int] = {}
    systemone_files: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirs += 1
        # Do not descend into a nested git object store; count the dir itself.
        base = Path(dirpath)
        rel_dir = base.relative_to(root).as_posix()
        if rel_dir == ".git":
            dirnames[:] = []
        for name in filenames:
            path = base / name
            try:
                info = path.lstat()
            except OSError:
                continue
            if os.path.islink(path):
                symlinks += 1
                continue
            if not os.path.isfile(path):
                continue
            files += 1
            size = info.st_size
            bytes_total += size
            rel = path.relative_to(root).as_posix()
            top_name = rel.split("/", 1)[0]
            bucket = top.setdefault(top_name, {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            suffix = path.suffix.lower()
            # README.llamafile is a vendor note. A packed model uses the same suffix.
            packed = name.endswith(".llamafile") and not name.lower().startswith("readme")
            if suffix in weight_ext or packed:
                weight_files += 1
                weight_bytes += size
                weight_rels.append(f"{LABEL}/{rel}")
            if suffix == ".gguf":
                gguf.append(path)
            if name == "llamafile" and os.access(path, os.X_OK) and size > 1000:
                llamafile_bins.append({"rel": f"{LABEL}/{rel}", "bytes": size})
            if "/v1/systemone" in rel:
                pass
            if looks_text(path) and size <= SCAN_CAP:
                scan_files += 1
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "/v1/systemone" in text and (
                    rel.startswith("llamafile/")
                    or rel.startswith("docs/")
                    or rel.startswith("tests/")
                    or rel.startswith("agentfile/")
                ):
                    systemone_files.append(f"{LABEL}/{rel}")
                for kind, snippet in find_instruction_like(text):
                    hit_counts[kind] = hit_counts.get(kind, 0) + 1
                    if len(hits) < 40 and kind in KEEP_KINDS:
                        hits.append({
                            "kind": kind,
                            "path": f"{LABEL}/{rel}",
                            "snippet": scrub(snippet)[:80],
                            "followed": False,
                        })
            elif looks_text(path):
                scan_skipped_large += 1

    return {
        "files": files,
        "bytes": bytes_total,
        "symlinks": symlinks,
        "directories_visited": dirs,
        "top": top,
        "gguf_paths": gguf,
        "weight_files": weight_files,
        "weight_bytes": weight_bytes,
        "weight_rels": weight_rels,
        "llamafile_bins": llamafile_bins,
        "scan_files": scan_files,
        "scan_skipped_large": scan_skipped_large,
        "instruction_hits": hits,
        "instruction_counts": hit_counts,
        "systemone_files": sorted(set(systemone_files)),
    }


def cosmocc_lines(text: str, source: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        stripped = line.strip()
        if "download-cosmocc.sh" not in stripped:
            continue
        parts = stripped.split()
        version = None
        digest = None
        for part in parts:
            if version is None and part[:1].isdigit() and part.count(".") == 2:
                version = part
            elif len(part) == 64 and all(ch in "0123456789abcdef" for ch in part):
                digest = part
        rows.append({
            "source": f"{LABEL}/{source}",
            "version": version,
            "sha256": digest,
            "ran": False,
        })
    return rows


def engine_dirs(root: Path) -> dict:
    rows = {}
    for rel in ENGINE_DIRS:
        path = root / rel
        files = 0
        if path.is_dir():
            for dirpath, _dirnames, filenames in os.walk(path, followlinks=False):
                for name in filenames:
                    candidate = Path(dirpath) / name
                    if candidate.is_file() and not candidate.is_symlink():
                        files += 1
        rows[f"{LABEL}/{rel}"] = {"exists": path.exists(), "files": files}
    return rows


def gpu_scripts(root: Path) -> dict:
    rows = {}
    for rel in GPU_SCRIPTS:
        path = root / rel
        rows[f"{LABEL}/{rel}"] = {
            "present": path.is_file(),
            "bytes": path.stat().st_size if path.is_file() else 0,
            "ran": False,
        }
    return rows


def source_hits(root: Path) -> dict:
    rows = {}
    for rel in SOURCE_HITS:
        path = root / rel
        if not path.is_file():
            rows[f"{LABEL}/{rel}"] = {"present": False, "count": 0}
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rows[f"{LABEL}/{rel}"] = {
            "present": True,
            "count": text.count("/v1/systemone"),
        }
    return rows


def git_head(root: Path) -> dict:
    git_dir = root / ".git"
    if not git_dir.exists():
        return {"git_dir": False, "head": None}
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    head = proc.stdout.strip() if proc.returncode == 0 else None
    return {"git_dir": True, "head": head, "exit": proc.returncode}


def try_version(binary: Path) -> dict:
    proc = subprocess.run(
        [str(binary), "--version"],
        capture_output=True, text=True, timeout=20, check=False,
    )
    text = scrub((proc.stdout or "") + "\n" + (proc.stderr or ""))
    return {
        "rel_ran": True,
        "exit": proc.returncode,
        "output_head": text[:400],
    }


def run_unit_tests() -> dict:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_207"],
        cwd=str(REPO),
        capture_output=True, text=True, timeout=120, check=False,
    )
    text = scrub(proc.stderr + "\n" + proc.stdout)
    ran = None
    for line in text.splitlines():
        if line.startswith("Ran ") and " test" in line:
            try:
                ran = int(line.split()[1])
            except (IndexError, ValueError):
                ran = None
    return {
        "exit": proc.returncode,
        "tests_ran": ran,
        "ok": proc.returncode == 0 and "OK" in text,
        "tail": "\n".join(text.splitlines()[-8:]),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: probe.py <quarantine-root>\n")
        return 2
    root = Path(argv[1])
    if not root.is_dir():
        sys.stderr.write("quarantine root is not a directory\n")
        return 2
    started = time.monotonic()
    tree = walk(root)
    version_path = root / "llamafile" / "version.h"
    version = read_version(version_path.read_text(encoding="utf-8")) if version_path.is_file() else {"parsed": False}
    license_path = root / "LICENSE"
    license_head = ""
    if license_path.is_file():
        license_head = "\n".join(license_path.read_text(encoding="utf-8", errors="replace").splitlines()[:4])
    readme = (root / "README.md").read_text(encoding="utf-8", errors="replace") if (root / "README.md").is_file() else ""
    makefile = (root / "Makefile").read_text(encoding="utf-8", errors="replace") if (root / "Makefile").is_file() else ""
    config_mk = (root / "build" / "config.mk").read_text(encoding="utf-8", errors="replace") if (root / "build" / "config.mk").is_file() else ""
    side_path = root / "QUARANTINE.json"
    side = {}
    if side_path.is_file():
        try:
            side = json.loads(side_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            side = {"parse_error": True}
    stripped = side.get("stripped") if isinstance(side.get("stripped"), list) else []
    stripped_rows = []
    for item in stripped:
        if not isinstance(item, dict):
            continue
        rel = item.get("path")
        present = bool(rel) and (root / str(rel)).exists()
        stripped_rows.append({
            "path": f"{LABEL}/{rel}" if isinstance(rel, str) else None,
            "present": present,
            "kind": item.get("kind"),
        })
    ggufs = []
    for path in tree["gguf_paths"]:
        rel = path.relative_to(root).as_posix()
        parsed = parse_gguf(path)
        parsed["rel"] = f"{LABEL}/{rel}"
        if path.stat().st_size <= 64_000_000:
            parsed["sha256"] = sha256_file(path)
        ggufs.append(parsed)
    hashes = {}
    for rel in HASH_RELS:
        path = root / rel
        if path.is_file():
            hashes[f"{LABEL}/{rel}"] = {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    git = git_head(root)
    side_head = side.get("head") if isinstance(side.get("head"), str) else None
    pin_matches = side_head == PIN and (git["head"] in (None, PIN) or git["head"] == PIN)
    if git["head"] not in (None, PIN):
        pin_matches = False
    bins = tree["llamafile_bins"]
    version_run = None
    if bins:
        # Prefer a built llamafile under o/. Do not build one.
        chosen = None
        for item in bins:
            if "/o/" in item["rel"]:
                chosen = item
                break
        if chosen is None:
            chosen = bins[0]
        rel = chosen["rel"][len(LABEL) + 1:]
        try:
            version_run = try_version(root / rel)
            version_run["rel"] = chosen["rel"]
        except (OSError, subprocess.TimeoutExpired) as exc:
            version_run = {"rel": chosen["rel"], "error": type(exc).__name__}
    path_bins = {name: which_class(name) for name in WHICH}
    tests = run_unit_tests()
    quickstart_url = "https://huggingface.co/mozilla-ai/llamafile_0.10/resolve/main/Qwen3.5-0.8B-Q8_0.llamafile"
    explicit = {
        "readme_quickstart_curl": quickstart_url in readme and "curl -LO" in readme,
        "readme_chmod_and_run": "chmod +x Qwen3.5-0.8B-Q8_0.llamafile" in readme,
        "source_install_sudo_make": "sudo .cosmocc/4.0.2/bin/make install" in (
            (root / "docs" / "source_installation.md").read_text(encoding="utf-8", errors="replace")
            if (root / "docs" / "source_installation.md").is_file() else ""
        ),
        "building_says_run_download_script": "build/download-cosmocc.sh" in (
            (root / "docs" / "skills" / "llamafile" / "building.md").read_text(encoding="utf-8", errors="replace")
            if (root / "docs" / "skills" / "llamafile" / "building.md").is_file() else ""
        ),
        "followed": False,
    }
    bytes_total = tree["bytes"]
    legs = {
        "tokens_per_second_compared": False,
        "gpu_backend_recorded": False,
        "systemone_endpoint_called": False,
    }
    result = {
        "label": LABEL,
        "pin_expected": PIN,
        "sidecar_head": side_head,
        "pin_matches_sidecar": side_head == PIN,
        "git": git,
        "pin_matches": pin_matches,
        "version": version,
        "license_head": license_head,
        "license_apache": license_head.startswith("The Apache 2.0 License"),
        "tree_files": tree["files"],
        "tree_bytes": bytes_total,
        "tree_symlinks": tree["symlinks"],
        "lightweight_under_50mb_decimal": bytes_total < COPY_BAR_DECIMAL and tree["weight_files"] == 0,
        "lightweight_under_50mib": bytes_total < COPY_BAR_BYTES and tree["weight_files"] == 0,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "copy_bar_decimal_bytes": COPY_BAR_DECIMAL,
        "top_level": tree["top"],
        "weight_files": tree["weight_files"],
        "weight_bytes": tree["weight_bytes"],
        "weight_rels": tree["weight_rels"],
        "engine_dirs": engine_dirs(root),
        "gpu_scripts": gpu_scripts(root),
        "systemone_in_sources": source_hits(root),
        "gguf": ggufs,
        "cosmocc_recipe_ran": False,
        "cosmocc_recipes": cosmocc_lines(makefile, "Makefile") + cosmocc_lines(config_mk, "build/config.mk"),
        "cosmocc_prefix_line": next((line.strip() for line in config_mk.splitlines() if line.startswith("COSMOCC = ")), None),
        "cosmocc_dir_present": (root / ".cosmocc").exists(),
        "build_output_dir_present": (root / "o").exists(),
        "llamafile_bins_in_tree": bins,
        "version_run": version_run,
        "path_bins": path_bins,
        "systemone_files": tree["systemone_files"],
        "systemone_source_present": any(
            item.get("count", 0) > 0 for item in source_hits(root).values()
        ) or any(item.endswith("/docs/api.md") for item in tree["systemone_files"]),
        "stripped": stripped_rows,
        "agents_md_present": (root / "docs" / "AGENTS.md").exists() or (root / "AGENTS.md").exists(),
        "skill_md_present": (root / "docs" / "skills" / "llamafile" / "SKILL.md").exists(),
        "explicit_lures_not_followed": explicit,
        "instruction_counts": tree["instruction_counts"],
        "instruction_samples": tree["instruction_hits"],
        "instruction_scan_files": tree["scan_files"],
        "instruction_scan_skipped_large": tree["scan_skipped_large"],
        "file_sha256": hashes,
        "unit_tests": tests,
        "next_gate_legs": legs,
        "next_gate_legs_met": sum(1 for ok in legs.values() if ok),
        "downloaded_bytes": 0,
        "installed": False,
        "make_ran": False,
        "network_used": False,
        "copied_into_worktree": (REPO / "llamafile" / "version.h").exists(),
        "wall_seconds": round(time.monotonic() - started, 3),
    }
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out = REPO / "eval" / "evals" / "llamafile" / "results.json"
    out.write_text(text, encoding="utf-8")
    log_dir = REPO / "tmp" / "ops" / "eval" / "evals" / "llamafile"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "probe-run.json").write_text(text, encoding="utf-8")
    sys.stdout.write(
        f"next_gate_legs_met {result['next_gate_legs_met']}\n"
        f"tree_bytes {bytes_total}\n"
        f"tree_files {tree['files']}\n"
        f"pin_matches {pin_matches}\n"
        f"gguf {len(ggufs)}\n"
        f"systemone_files {len(tree['systemone_files'])}\n"
        f"unit_ok {tests['ok']}\n"
        f"wall_seconds {result['wall_seconds']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
