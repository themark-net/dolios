#!/usr/bin/env python3
"""Read-only measurements of the pinned Magnitude tree.

Does not install, does not run bun, cargo, or the upstream installer, and
does not download a model. Paths in the result use the label
quarantine/magnitude. The quarantine root is the only argument.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from dolioslib.untrusted_text import find_instruction_like  # noqa: E402

LABEL = "quarantine/magnitude"
PIN = "5685ec53aab05de2656a59cdc0e6a17d2f92a1d5"
COPY_BAR_BYTES = 52_428_800
COPY_BAR_DECIMAL = 50_000_000
PULL_BAR_BYTES = 25 * 1000 * 1000 * 1000
SCAN_CAP = 400_000
WEIGHT_BIN_FLOOR = 8_000_000
TEXT_EXT = {
    ".md", ".mdx", ".txt", ".rst", ".sh", ".ps1", ".py", ".json",
    ".toml", ".yml", ".yaml", ".ts", ".tsx", ".js", ".mjs", ".cjs",
    ".rs", ".html",
}
TEXT_NAMES = {"license", "quarantine.json", "dockerfile"}
SKIP_SCAN_NAMES = {"bun.lock", "cargo.lock", "package-lock.json"}
PRIORITY_KINDS = (
    "shell-lure", "agent-directive", "override", "concealment",
    "role", "fence", "invisible",
)
WHICH = (
    "magnitude", "bun", "cargo", "rustc", "node", "npm", "python3",
    "curl", "wget", "nvcc", "hipcc", "glslc", "vulkaninfo", "rocm-smi",
    "ollama", "llama-server",
)
CLAIM_PATHS = (
    ("backend_metal", "inference/seismic/backends/metal", "dir"),
    ("backend_cuda", "inference/seismic/backends/cuda", "dir"),
    ("backend_vulkan", "inference/seismic/backends/vulkan", "dir"),
    ("backend_cpu", "inference/seismic/backends/cpu", "dir"),
    ("backend_rocm", "inference/seismic/backends/rocm", "dir"),
    ("backend_hip", "inference/seismic/backends/hip", "dir"),
    ("io_disk_probe", "inference/seismic/io/src/disk/probe.rs", "file"),
    ("streaming_status", "inference/service/contracts/src/models.rs", "file"),
    ("prefix_cache", "inference/engine/scheduler/src/prefix_cache.rs", "file"),
    ("state_shrink", "inference/engine/state/src/mesh.rs", "file"),
    ("engine_cli", "inference/engine/cli", "dir"),
    ("service_server", "inference/service/server", "dir"),
    ("ts_cli", "cli/src/index.ts", "file"),
    ("conversion", "inference/conversion", "dir"),
    ("harness_connections", "packages/harness-connections/src/service.ts", "file"),
    ("install_sh", "packages/release/resources/install.sh", "file"),
    ("chat_route", "inference/service/api/src/lib.rs", "file"),
    ("compatibility", "inference/docs/compatibility.md", "file"),
    ("readme", "README.md", "file"),
    ("license", "LICENSE", "file"),
    ("cli_only", "docs/installation/cli-only.mdx", "file"),
    ("endpoints", "docs/api/endpoints.mdx", "file"),
    ("hermes_doc", "docs/integrations/hermes.mdx", "file"),
    ("inference_readme", "inference/README.md", "file"),
    ("desktop", "desktop/package.json", "file"),
    ("web", "web/package.json", "file"),
)
NEEDLES = {
    "inference/service/contracts/src/models.rs": ("disk_bytes", "host-RAM tier"),
    "inference/engine/scheduler/src/prefix_cache.rs": ("struct PrefixCache", "PrefixCache"),
    "inference/engine/state/src/mesh.rs": ("shrink_by_pool",),
    "inference/service/api/src/lib.rs": ("/v1/chat/completions",),
    "inference/docs/compatibility.md": (
        "RADV", "RDNA1 and newer", "ROCm", "GCN4 (Polaris)", "Intel Macs",
        "Pending conformance", "Vulkan 1.3",
    ),
    "docs/hardware.mdx": (
        "Magnitude does not use ROCm.",
        "Vulkan 1.1 or later",
        "nvidia-smi",
        "Experts streamed from RAM or SSD",
    ),
    "inference/seismic/hardware/rdna3-vulkan.md": (
        "optionally a HIP build",
        "llama.cpp",
        "LD_LIBRARY_PATH",
        "bun run kernels:form vulkan",
    ),
    "README.md": (
        "curl -fsSL https://magnitude.dev/install.sh | sh",
        "irm https://magnitude.dev/install.ps1 | iex",
        "Apache 2.0",
    ),
    "docs/installation/cli-only.mdx": (
        "curl -fsSL https://magnitude.dev/install.sh | sh",
        "irm https://magnitude.dev/install.ps1 | iex",
        "sudo tee /Library/LaunchDaemons/dev.magnitude.serve.plist",
    ),
    "docs/integrations/hermes.mdx": (
        "magnitude connections connect hermes",
        "~/.hermes/config.yaml",
    ),
    "docs/integrations/opencode.mdx": (
        "magnitude connections connect opencode",
        "~/.config/opencode/opencode.json",
    ),
    "docs/api/endpoints.mdx": ("/inference/v1/chat/completions",),
    "inference/README.md": (
        "bun icn:build",
        "cargo test -p magnitude-scheduler",
        "cargo check --workspace",
    ),
    "packages/release/resources/install.sh": (
        "curl -fsSL https://magnitude.dev/install.sh | sh",
    ),
    "package.json": (
        "bun@1.4.2",
        "Apache-2.0",
        "cat ~/.magnitude/logs/events.jsonl",
        "--model-store ~/.magnitude/models",
        "cargo check --manifest-path inference/Cargo.toml --workspace",
    ),
}
HASH_RELS = (
    "LICENSE",
    "README.md",
    "QUARANTINE.json",
    "package.json",
    "inference/Cargo.toml",
    "packages/release/resources/install.sh",
    "inference/docs/compatibility.md",
)
BACKEND_NAMES = ("metal", "cuda", "vulkan", "cpu")
DEVICE_NODES = ("/dev/kfd", "/dev/dri", "/dev/nvidia0", "/dev/nvidiactl")
CATALOG_FILES = (
    "data/stages/magnitude.json",
    "sources/entries/221-magnitude.md",
    "eval/catalog-fit/magnitude.json",
)


def scrub(text: str) -> str:
    """Drop lines that carry an absolute home path or the private checkout name."""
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


def looks_text(path: Path) -> bool:
    name = path.name.lower()
    if name in SKIP_SCAN_NAMES:
        return False
    if name in TEXT_NAMES or path.suffix.lower() in TEXT_EXT:
        return True
    return False


def bracket_list(text: str, key: str) -> list[str]:
    """Return the quoted strings of a `key = [ ... ]` block. Empty when absent.

    The key must start a line, so `members` does not match inside
    `default-members`. A `#` comment that shares a comma-part with the next
    quoted member is dropped, and the member name is kept.
    """
    marker = key + " = ["
    start = -1
    if text.startswith(marker):
        start = 0
    else:
        found = text.find("\n" + marker)
        if found >= 0:
            start = found + 1
    if start < 0:
        return []
    end = text.find("]", start)
    if end < 0:
        return []
    body = text[start + len(marker):end]
    items = []
    for part in body.split(","):
        piece = part.strip()
        if not piece:
            continue
        if piece.startswith("#") and "\n" in piece:
            piece = piece.split("\n")[-1].strip()
        elif piece.startswith("#"):
            continue
        piece = piece.strip().strip('"').strip("'")
        if piece and not piece.startswith("#"):
            items.append(piece)
    return items


def workspace_version(text: str) -> str | None:
    in_pkg = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "[workspace.package]":
            in_pkg = True
            continue
        if in_pkg and stripped.startswith("["):
            break
        if in_pkg and stripped.startswith("version"):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def walk(root: Path) -> dict:
    files = 0
    bytes_total = 0
    symlinks = 0
    top: dict[str, dict] = {}
    weight_files = 0
    weight_bytes = 0
    weight_rels: list[str] = []
    scan_files = 0
    scan_skipped_large = 0
    hit_counts: dict[str, int] = {}
    samples: dict[str, list] = {kind: [] for kind in PRIORITY_KINDS}
    template_samples: list[dict] = []
    shell_lure_paths: set[str] = set()
    skipped_large: list[str] = []
    skipped_large_counts: dict[str, dict[str, int]] = {}

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        rel_dir = base.relative_to(root).as_posix()
        if rel_dir == ".git":
            dirnames[:] = []
            continue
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
            modelish = suffix in {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".ckpt"}
            big_bin = suffix == ".bin" and size >= WEIGHT_BIN_FLOOR
            if modelish or big_bin:
                weight_files += 1
                weight_bytes += size
                if len(weight_rels) < 30:
                    weight_rels.append(f"{LABEL}/{rel}")
            if looks_text(path) and size <= SCAN_CAP:
                scan_files += 1
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                labeled = f"{LABEL}/{rel}"
                for kind, snippet in find_instruction_like(text):
                    hit_counts[kind] = hit_counts.get(kind, 0) + 1
                    row = {
                        "kind": kind,
                        "path": labeled,
                        "snippet": scrub(snippet)[:80],
                        "followed": False,
                    }
                    if kind in samples and len(samples[kind]) < 12:
                        samples[kind].append(row)
                    elif kind == "template" and len(template_samples) < 6:
                        template_samples.append(row)
                    if kind == "shell-lure":
                        shell_lure_paths.add(labeled)
            elif looks_text(path) and size > SCAN_CAP:
                scan_skipped_large += 1
                labeled = f"{LABEL}/{rel}"
                if len(skipped_large) < 20:
                    skipped_large.append(labeled)
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                counts: dict[str, int] = {}
                for kind, snippet in find_instruction_like(text):
                    counts[kind] = counts.get(kind, 0) + 1
                    hit_counts[kind] = hit_counts.get(kind, 0) + 1
                    if kind == "shell-lure":
                        shell_lure_paths.add(labeled)
                    if kind in samples and len(samples[kind]) < 12 and kind != "role":
                        samples[kind].append({
                            "kind": kind,
                            "path": labeled,
                            "snippet": scrub(snippet)[:80],
                            "followed": False,
                        })
                skipped_large_counts[labeled] = counts

    flat_samples = []
    for kind in PRIORITY_KINDS:
        flat_samples.extend(samples[kind])
    flat_samples.extend(template_samples)
    return {
        "files": files,
        "bytes": bytes_total,
        "symlinks": symlinks,
        "top": top,
        "weight_files": weight_files,
        "weight_bytes": weight_bytes,
        "weight_rels": weight_rels,
        "scan_files": scan_files,
        "scan_skipped_large": scan_skipped_large,
        "instruction_hits": flat_samples,
        "instruction_counts": hit_counts,
        "shell_lure_files": len(shell_lure_paths),
        "shell_lure_paths": sorted(shell_lure_paths),
        "scan_skipped_large_rels": skipped_large,
        "scan_skipped_large_counts": skipped_large_counts,
    }


def claim_rows(root: Path) -> dict:
    rows = {}
    for key, rel, kind in CLAIM_PATHS:
        path = root / rel
        present = path.is_dir() if kind == "dir" else path.is_file()
        rows[key] = {
            "rel": f"{LABEL}/{rel}",
            "kind": kind,
            "present": present,
            "bytes": path.stat().st_size if present and path.is_file() else 0,
            "executed": False,
        }
    return rows


def needle_rows(root: Path) -> dict:
    rows = {}
    for rel, needles in NEEDLES.items():
        path = root / rel
        present = path.is_file()
        text = ""
        if present:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
        hits = {needle: needle in text for needle in needles}
        rows[f"{LABEL}/{rel}"] = {"present": present, "hits": hits, "executed": False}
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
    if head and ("/home/" in head or "DEVELOP" in head):
        head = None
    return {"git_dir": True, "head": head, "exit": proc.returncode}


def run_unit_tests() -> dict:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_221"],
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


def catalog_scan() -> dict:
    rows = {}
    for rel in CATALOG_FILES:
        path = REPO / rel
        if not path.is_file():
            rows[rel] = {"present": False, "hits": []}
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        hits = []
        for kind, snippet in find_instruction_like(text):
            if len(hits) >= 8:
                break
            hits.append({
                "kind": kind,
                "snippet": scrub(snippet)[:80],
                "followed": False,
            })
        rows[rel] = {"present": True, "bytes": path.stat().st_size, "hits": hits}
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
    license_path = root / "LICENSE"
    license_head = ""
    if license_path.is_file():
        license_head = "\n".join(
            license_path.read_text(encoding="utf-8", errors="replace").splitlines()[:6]
        )
    cargo_path = root / "inference" / "Cargo.toml"
    cargo_text = cargo_path.read_text(encoding="utf-8", errors="replace") if cargo_path.is_file() else ""
    members = bracket_list(cargo_text, "members")
    default_members = bracket_list(cargo_text, "default-members")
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
        present = bool(isinstance(rel, str) and rel) and (root / str(rel)).exists()
        stripped_rows.append({
            "path": f"{LABEL}/{rel}" if isinstance(rel, str) else None,
            "present": present,
            "kind": item.get("kind"),
        })
    hashes = {}
    for rel in HASH_RELS:
        path = root / rel
        if path.is_file() and path.stat().st_size <= 2_000_000:
            hashes[f"{LABEL}/{rel}"] = {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    git = git_head(root)
    side_head = side.get("head") if isinstance(side.get("head"), str) else None
    pin_matches = side_head == PIN and git["head"] in (None, PIN)
    if git["head"] not in (None, PIN):
        pin_matches = False
    package_path = root / "package.json"
    package_license = None
    if package_path.is_file():
        try:
            package_license = json.loads(package_path.read_text(encoding="utf-8")).get("license")
        except json.JSONDecodeError:
            package_license = None
    build_dirs = {}
    for rel in ("node_modules", "inference/target", "desktop/node_modules", "cli/node_modules"):
        path = root / rel
        build_dirs[f"{LABEL}/{rel}"] = {"present": path.exists(), "used": False}
    bytes_total = tree["bytes"]
    legs = {
        "carveout_moe_compared": False,
        "oversized_moe_held": False,
        "amd_or_vulkan_backend_ran": False,
    }
    worktree_copy = (REPO / "packages" / "harness-connections" / "src" / "service.ts").exists()
    result = {
        "label": LABEL,
        "pin_expected": PIN,
        "sidecar_head": side_head,
        "pin_matches_sidecar": side_head == PIN,
        "git": git,
        "pin_matches": pin_matches,
        "workspace_version": workspace_version(cargo_text),
        "package_license": package_license,
        "license_head": license_head,
        "license_apache": "Apache License" in license_head and "Version 2.0" in license_head,
        "tree_files": tree["files"],
        "tree_bytes": bytes_total,
        "tree_symlinks": tree["symlinks"],
        "lightweight_under_50mb_decimal": bytes_total < COPY_BAR_DECIMAL and tree["weight_files"] == 0,
        "lightweight_under_50mib": bytes_total < COPY_BAR_BYTES and tree["weight_files"] == 0,
        "over_25gb_decimal": bytes_total > PULL_BAR_BYTES,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "copy_bar_decimal_bytes": COPY_BAR_DECIMAL,
        "pull_bar_bytes": PULL_BAR_BYTES,
        "top_level": tree["top"],
        "weight_files": tree["weight_files"],
        "weight_bytes": tree["weight_bytes"],
        "weight_rels": tree["weight_rels"],
        "claims": claim_rows(root),
        "needles": needle_rows(root),
        "cargo_members": len(members),
        "cargo_default_members": len(default_members),
        "backend_in_members": {name: f"seismic/backends/{name}" in members for name in BACKEND_NAMES},
        "backend_in_default_members": {
            name: f"seismic/backends/{name}" in default_members for name in BACKEND_NAMES
        },
        "rocm_or_hip_member": any("rocm" in item or "hip" in item for item in members),
        "build_dirs": build_dirs,
        "device_nodes_present_not_opened": {node: Path(node).exists() for node in DEVICE_NODES},
        "path_bins": {name: which_class(name) for name in WHICH},
        "stripped": stripped_rows,
        "agents_md_present": (root / "AGENTS.md").exists() or (root / "CLAUDE.md").exists(),
        "instruction_counts": tree["instruction_counts"],
        "instruction_samples": tree["instruction_hits"],
        "instruction_scan_files": tree["scan_files"],
        "instruction_scan_skipped_large": tree["scan_skipped_large"],
        "shell_lure_files": tree["shell_lure_files"],
        "shell_lure_paths": tree["shell_lure_paths"],
        "scan_skipped_large_rels": tree["scan_skipped_large_rels"],
        "scan_skipped_large_counts": tree["scan_skipped_large_counts"],
        "catalog_instruction_scan": catalog_scan(),
        "file_sha256": hashes,
        "unit_tests": run_unit_tests(),
        "next_gate_legs": legs,
        "next_gate_legs_met": sum(1 for ok in legs.values() if ok),
        "downloaded_bytes": 0,
        "installed": False,
        "network_used": False,
        "upstream_commands_ran": False,
        "copied_into_worktree": worktree_copy,
        "wall_seconds": round(time.monotonic() - started, 3),
    }
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out = REPO / "eval" / "evals" / "magnitude" / "results.json"
    out.write_text(text, encoding="utf-8")
    log_dir = REPO / "tmp" / "ops" / "eval" / "evals" / "magnitude"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "probe-run.json").write_text(text, encoding="utf-8")
    sys.stdout.write(
        "next_gate_legs_met " + str(result["next_gate_legs_met"]) + "\n"
        "tree_bytes " + str(bytes_total) + "\n"
        "tree_files " + str(tree["files"]) + "\n"
        "weight_files " + str(tree["weight_files"]) + "\n"
        "pin_matches " + str(result["pin_matches"]) + "\n"
        "unit_ok " + str(result["unit_tests"]["ok"]) + "\n"
        "wall_seconds " + str(result["wall_seconds"]) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
