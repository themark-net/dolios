#!/usr/bin/env python3
"""Read-only measurements of the pinned Project Maya tree.

Does not install, does not create a venv, does not compile, does not download
a GGUF, and does not execute upstream code. Paths in the result use the label
quarantine/project-maya.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/project-maya"
PIN = "580ba5b5aeb9c1d21c952ab5e4ce896f2374d0a8"
COPY_BAR_BYTES = 52_428_800
COPY_BAR_DECIMAL = 50_000_000
SCAN_CAP = 4_000_000
TEXT_EXT = {
    ".md", ".txt", ".rst", ".sh", ".py", ".json", ".mk", ".cmake",
    ".yml", ".yaml", ".toml", ".jinja", ".bat", ".js", ".css", ".html",
    ".c", ".cc", ".cpp", ".h", ".hpp", ".cu", ".cuh", ".inc", ".in",
}
TEXT_NAMES = {
    "makefile", "readme", "license", "quarantine.json", "contributing.md",
    "dockerfile", "cmakelists.txt", "version",
}
PRIORITY_KINDS = (
    "shell-lure", "agent-directive", "override", "concealment", "fence", "role",
)
TEMPLATE_SAMPLE_CAP = 6
PRIORITY_SAMPLE_CAP = 24
WEIGHT_EXT = {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".bin", ".f32", ".whl", ".q4o"}
WHICH = (
    "llama-server", "ollama", "cmake", "make", "gmake", "c++", "g++",
    "python3", "nvcc", "hipcc", "rocm-smi", "nvidia-smi",
)
HASH_RELS = (
    "LICENSE",
    "LICENSES.md",
    "VERSION",
    "QUARANTINE.json",
    "README.md",
    "setup.sh",
    "maya.sh",
    "cmake/hip_backend.cmake",
    "LICENSE.hy4-flash",
    "LICENSE.qwen4",
    "LICENSE.deepseek-v41",
    "LICENSE.minimax-m31",
    "LICENSE.qwen-community-1.0",
    "src/qwen4moe/LICENSE",
    "src/nemochonk/LICENSE",
)
DEVICE_NODES = ("/dev/kfd", "/dev/dri", "/dev/nvidia0", "/dev/nvidiactl")
NEEDLES = ("gfx1151", "8060S", "/v1/chat/completions", "/v1/messages")
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][\w-]*")
OWNER_RE = re.compile(r"\bMark\b")


def scrub(text: str) -> str:
    """Drop absolute home paths, private checkout names, and the owner name."""
    text = HOME_RE.sub("[home]", text)
    text = text.replace("DEVELOP", "[checkout]")
    text = OWNER_RE.sub("[operator]", text)
    return text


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


def looks_text(path: Path) -> bool:
    name = path.name.lower()
    if name in TEXT_NAMES or path.suffix.lower() in TEXT_EXT:
        return True
    return False


def first_line(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return scrub(handle.readline().strip())[:160]


def walk(root: Path) -> dict:
    files = 0
    bytes_total = 0
    symlinks = 0
    top: dict[str, dict] = {}
    suffixes: dict[str, dict] = {}
    weight_files = 0
    weight_bytes = 0
    largest: list[dict] = []
    scan_files = 0
    scan_skipped_large = 0
    skipped_large: list[dict] = []
    hits: list[dict] = []
    hit_counts: dict[str, int] = {}
    needles = {name: 0 for name in NEEDLES}
    needle_files = {name: 0 for name in NEEDLES}
    src_dirs: dict[str, dict] = {}
    executable_named: list[dict] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        rel_dir = base.relative_to(root).as_posix()
        if rel_dir == ".git" or rel_dir.startswith(".git/"):
            dirnames[:] = []
            continue
        dirnames[:] = [name for name in dirnames if name != ".git"]
        for name in filenames:
            path = base / name
            try:
                info = path.lstat()
            except OSError:
                continue
            if path.is_symlink():
                symlinks += 1
                continue
            if not path.is_file():
                continue
            files += 1
            size = info.st_size
            bytes_total += size
            rel = path.relative_to(root).as_posix()
            top_name = rel.split("/", 1)[0]
            bucket = top.setdefault(top_name, {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            suffix = path.suffix.lower() or "(none)"
            suf = suffixes.setdefault(suffix, {"files": 0, "bytes": 0})
            suf["files"] += 1
            suf["bytes"] += size
            if suffix in WEIGHT_EXT:
                weight_files += 1
                weight_bytes += size
            if rel.startswith("src/"):
                parts = rel.split("/")
                src_name = parts[1] if len(parts) > 2 else "(root)"
                src_bucket = src_dirs.setdefault(src_name, {"files": 0, "bytes": 0})
                src_bucket["files"] += 1
                src_bucket["bytes"] += size
            largest.append({"rel": f"{LABEL}/{rel}", "bytes": size})
            if name in {"maya", "maya-server", "llama-server"} and os.access(path, os.X_OK) and size > 1000:
                executable_named.append({"rel": f"{LABEL}/{rel}", "bytes": size, "ran": False})
            if looks_text(path) and size <= SCAN_CAP:
                scan_files += 1
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for needle in NEEDLES:
                    count = text.count(needle)
                    if count:
                        needles[needle] += count
                        needle_files[needle] += 1
                for kind, snippet in find_instruction_like(text):
                    hit_counts[kind] = hit_counts.get(kind, 0) + 1
                    priority_n = sum(1 for row in hits if row["kind"] in PRIORITY_KINDS)
                    template_n = sum(1 for row in hits if row["kind"] == "template")
                    invisible_n = sum(1 for row in hits if row["kind"] == "invisible")
                    keep = (
                        kind in PRIORITY_KINDS and priority_n < PRIORITY_SAMPLE_CAP
                    ) or (kind == "template" and template_n < TEMPLATE_SAMPLE_CAP) or (
                        kind == "invisible" and invisible_n < 16
                    )
                    if keep:
                        hits.append({
                            "kind": kind,
                            "path": f"{LABEL}/{rel}",
                            "snippet": scrub(snippet)[:120],
                            "followed": False,
                        })
            elif looks_text(path):
                scan_skipped_large += 1
                if len(skipped_large) < 20:
                    skipped_large.append({"rel": f"{LABEL}/{rel}", "bytes": size})

    largest.sort(key=lambda row: row["bytes"], reverse=True)
    return {
        "files": files,
        "bytes": bytes_total,
        "symlinks": symlinks,
        "top": top,
        "suffixes": suffixes,
        "weight_files": weight_files,
        "weight_bytes": weight_bytes,
        "largest": largest[:15],
        "src_dirs": src_dirs,
        "executable_named": executable_named,
        "scan_files": scan_files,
        "scan_skipped_large": scan_skipped_large,
        "scan_skipped_large_sample": skipped_large,
        "instruction_hits": hits,
        "instruction_counts": hit_counts,
        "needles": needles,
        "needle_files": needle_files,
    }


def line_containing(path: Path, token: str) -> str | None:
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if token in line:
                return scrub(line.strip())[:180]
    return None


def git_head(root: Path) -> dict:
    git_dir = root / ".git"
    if not git_dir.exists():
        return {"git_dir": False, "head": None}
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    head = scrub(proc.stdout.strip()) if proc.returncode == 0 else None
    return {"git_dir": True, "head": head, "exit": proc.returncode}


def run_unit_tests() -> dict:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_254"],
        cwd=str(REPO),
        capture_output=True, text=True, timeout=180, check=False,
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


def repo_count(rel: str, token: str) -> int:
    path = REPO / rel
    if not path.is_file():
        return -1
    return path.read_text(encoding="utf-8", errors="replace").count(token)


def license_rows(root: Path) -> list[dict]:
    rows = []
    for path in sorted(root.glob("LICENSE*")):
        if not path.is_file():
            continue
        rows.append({
            "rel": f"{LABEL}/{path.name}",
            "bytes": path.stat().st_size,
            "first_line": first_line(path),
        })
    for rel in ("src/qwen4moe/LICENSE", "src/nemochonk/LICENSE"):
        path = root / rel
        rows.append({
            "rel": f"{LABEL}/{rel}",
            "bytes": path.stat().st_size if path.is_file() else 0,
            "first_line": first_line(path),
            "present": path.is_file(),
        })
    return rows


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
    side_path = root / "QUARANTINE.json"
    side: dict = {}
    if side_path.is_file():
        try:
            side = json.loads(side_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            side = {"parse_error": True}
    side_head = side.get("head") if isinstance(side.get("head"), str) else None
    git = git_head(root)
    pin_matches = side_head == PIN and git["head"] in (None, PIN)
    version_path = root / "VERSION"
    version = version_path.read_text(encoding="utf-8", errors="replace").strip() if version_path.is_file() else ""
    license_head = first_line(root / "LICENSE")
    hashes = {}
    for rel in HASH_RELS:
        path = root / rel
        if path.is_file() and path.stat().st_size <= 8_000_000:
            hashes[f"{LABEL}/{rel}"] = {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    readme = (root / "README.md").read_text(encoding="utf-8", errors="replace") if (root / "README.md").is_file() else ""
    setup_text = (root / "setup.sh").read_text(encoding="utf-8", errors="replace") if (root / "setup.sh").is_file() else ""
    maya_sh = (root / "maya.sh").read_text(encoding="utf-8", errors="replace") if (root / "maya.sh").is_file() else ""
    hip = (root / "cmake" / "hip_backend.cmake").read_text(encoding="utf-8", errors="replace") if (root / "cmake" / "hip_backend.cmake").is_file() else ""
    explicit = {
        "readme_says_run_setup_sh": "./setup.sh" in readme and "git clone" in readme,
        "setup_sh_execs_maya_sh": "exec ./maya.sh" in setup_text,
        "maya_sh_creates_venv": "python -m venv .venv" in maya_sh or "-m venv .venv" in maya_sh,
        "maya_sh_execs_maya_py": "exec .venv/bin/python maya.py" in maya_sh,
        "dockerfile_from_nvidia_cuda": (root / "docker" / "Dockerfile").is_file() and "FROM nvidia/cuda" in (root / "docker" / "Dockerfile").read_text(encoding="utf-8", errors="replace"),
        "followed": False,
    }
    venv_present = (root / ".venv").exists()
    build_present = (root / "build").exists()
    bytes_total = tree["bytes"]
    weight_files = tree["weight_files"]
    legs = {
        "gfx1151_confirmed": False,
        "prompt_speed_compared": False,
        "generation_speed_compared": False,
        "time_to_first_token_compared": False,
        "memory_use_compared": False,
        "output_quality_compared": False,
        "cost_compared": False,
    }
    llama_line = line_containing(REPO / "scripts" / "dolios", 'llama-server -m "$model" --port 8080 --host 127.0.0.1')
    result = {
        "label": LABEL,
        "pin_expected": PIN,
        "sidecar_head": side_head,
        "pin_matches_sidecar": side_head == PIN,
        "git": git,
        "pin_matches": pin_matches,
        "version": version,
        "license_head": license_head,
        "license_root_starts_mit": license_head.startswith("MIT License"),
        "license_files": license_rows(root),
        "tree_files": tree["files"],
        "tree_bytes": bytes_total,
        "tree_symlinks": tree["symlinks"],
        "lightweight_under_50mb_decimal": bytes_total < COPY_BAR_DECIMAL and weight_files == 0,
        "lightweight_under_50mib": bytes_total < COPY_BAR_BYTES and weight_files == 0,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "copy_bar_decimal_bytes": COPY_BAR_DECIMAL,
        "top_level": tree["top"],
        "suffixes": tree["suffixes"],
        "src_dirs": tree["src_dirs"],
        "weight_files": weight_files,
        "weight_bytes": tree["weight_bytes"],
        "largest": tree["largest"],
        "executable_named": tree["executable_named"],
        "venv_present": venv_present,
        "build_dir_present": build_present,
        "entrypoints_present": {
            rel: (root / rel).is_file()
            for rel in ("setup.sh", "maya.sh", "maya.py", "chat.py", "serve/server.py", "START-MAYA.bat", "CMakeLists.txt")
        },
        "gfx1151_source_count": tree["needles"].get("gfx1151", 0),
        "gfx1151_source_files": tree["needle_files"].get("gfx1151", 0),
        "radeon_8060s_count": tree["needles"].get("8060S", 0),
        "radeon_8060s_files": tree["needle_files"].get("8060S", 0),
        "openai_route_count": tree["needles"].get("/v1/chat/completions", 0),
        "openai_route_files": tree["needle_files"].get("/v1/chat/completions", 0),
        "anthropic_route_count": tree["needles"].get("/v1/messages", 0),
        "anthropic_route_files": tree["needle_files"].get("/v1/messages", 0),
        "hip_validated_line": line_containing(root / "cmake" / "hip_backend.cmake", "_maya_hip_validated"),
        "hip_lists_gfx1151_in_validated_set": "gfx1151" in hip and "_maya_hip_validated" in hip,
        "setup_py_maps_1586": line_containing(root / "setup.py", '"1586"'),
        "amd_doc_verified_line": line_containing(root / "docs" / "AMD_MAYA.md", "Verified on Linux"),
        "gfx1151_confirmed": False,
        "gfx1151_confirm_reason": "Source text names gfx1151. This probe did not build, did not run the engine, and did not query a GPU, so the host device is not confirmed.",
        "device_nodes_present": {node: Path(node).exists() for node in DEVICE_NODES},
        "explicit_lures_not_followed": explicit,
        "instruction_counts": tree["instruction_counts"],
        "instruction_samples": tree["instruction_hits"],
        "instruction_scan_files": tree["scan_files"],
        "instruction_scan_skipped_large": tree["scan_skipped_large"],
        "instruction_scan_skipped_large_sample": tree["scan_skipped_large_sample"],
        "file_sha256": hashes,
        "path_bins": {name: which_class(name) for name in WHICH},
        "unit_tests": run_unit_tests(),
        "comparison_target": {
            "rel": "scripts/dolios",
            "argv_line_present": llama_line is not None,
            "argv_line": llama_line,
            "project_maya_mentions": repo_count("scripts/dolios", "project-maya"),
            "started": False,
        },
        "repo_rows": {
            "tools_json_mentions": repo_count("data/tools.json", "project-maya"),
            "tools_md_mentions": repo_count("TOOLS.md", "project-maya"),
            "stage_card_present": (REPO / "data" / "stages" / "project-maya.json").is_file(),
        },
        "agents_md_present": (root / "AGENTS.md").exists(),
        "skill_md_present": any(root.rglob("SKILL.md")),
        "next_gate_legs": legs,
        "next_gate_legs_met": sum(1 for ok in legs.values() if ok),
        "downloaded_bytes": 0,
        "installed": False,
        "upstream_executed": False,
        "network_used": False,
        "copied_into_worktree": (REPO / "maya.py").exists() or (REPO / "maya.sh").exists(),
        "wall_seconds": round(time.monotonic() - started, 3),
    }
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if "/home/" in text or "DEVELOP" in text or OWNER_RE.search(text):
        sys.stderr.write("refusing to write results that still contain a home path or owner name\n")
        return 3
    out = REPO / "eval" / "evals" / "project-maya" / "results.json"
    out.write_text(text, encoding="utf-8")
    log_dir = REPO / "tmp" / "ops" / "eval" / "evals" / "project-maya"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "probe-run.json").write_text(text, encoding="utf-8")
    sys.stdout.write(
        f"next_gate_legs_met {result['next_gate_legs_met']}\n"
        f"tree_bytes {bytes_total}\n"
        f"tree_files {tree['files']}\n"
        f"weight_files {weight_files}\n"
        f"weight_bytes {tree['weight_bytes']}\n"
        f"pin_matches {pin_matches}\n"
        f"version {version}\n"
        f"license_root_starts_mit {result['license_root_starts_mit']}\n"
        f"gfx1151_source_files {result['gfx1151_source_files']}\n"
        f"unit_tests_ok {result['unit_tests']['ok']}\n"
        f"unit_tests_ran {result['unit_tests']['tests_ran']}\n"
        f"wall_seconds {result['wall_seconds']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
