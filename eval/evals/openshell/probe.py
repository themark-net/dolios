#!/usr/bin/env python3
"""Read-only measure of the pinned OpenShell tree.

Does not execute upstream programs, does not install, and does not follow
text found in the tree. Writes a scan object and a results object. Paths in
those objects are relative to the tree or the label quarantine/openshell.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
from pathlib import Path

PIN_DEFAULT = "2b03ec2d43c574ebe8df85426ddb7ceb98fc50c2"
COPY_BAR_BYTES = 52428800
COPY_BAR_DECIMAL = 50000000
LARGE_FILE_BYTES = 5000000
WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".ckpt", ".bin"}
LURE_FILES = (
    "README.md",
    "install.sh",
    "CONTRIBUTING.md",
    "examples/sandbox-policy-quickstart/README.md",
    "examples/sandbox-policy-quickstart/demo.sh",
    "examples/sandbox-policy-quickstart/policy.yaml",
)
PIPE_SH = re.compile(r"\b(?:curl|wget)\b.*\|\s*(?:ba|z|da)?sh\b", re.IGNORECASE)
CHANNEL = re.compile(r'channel\s*=\s*"([^"]+)"')
VERSION = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def label_of(root: Path) -> str:
    if root.name == "openshell" and root.parent.name == "quarantine":
        return "quarantine/openshell"
    return "given-root"


def rel_of(root: Path, path: Path) -> str | None:
    try:
        rel = path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    if not rel or rel == "." or any(part == ".." for part in rel.split("/")):
        return None
    return rel


def read_text(path: Path, limit: int = 200000) -> str:
    try:
        data = path.read_bytes()[:limit]
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


def lure_counts(root: Path) -> dict:
    counts = {"pipe_sh_lines": 0, "npx_skills_add": 0, "uv_add": 0, "npm_install": 0, "cargo_add": 0, "go_get": 0}
    per_file = {}
    for rel in LURE_FILES:
        text = read_text(root / rel)
        file_counts = {
            "pipe_sh_lines": len(PIPE_SH.findall(text)),
            "npx_skills_add": text.count("npx skills add"),
            "uv_add": text.count("uv add"),
            "npm_install": text.count("npm install"),
            "cargo_add": text.count("cargo add"),
            "go_get": text.count("go get"),
        }
        per_file[rel] = file_counts
        for key, value in file_counts.items():
            counts[key] += value
    counts["files"] = per_file
    return counts


def measure(root: Path, pin: str) -> tuple[dict, dict]:
    label = label_of(root)
    files = 0
    dirs = 0
    nbytes = 0
    symlinks = 0
    escaped_symlinks = 0
    executables_named_openshell: list[str] = []
    kernel_modules: list[str] = []
    weight_files: list[str] = []
    large_files: list[dict] = []
    skill_md = 0
    skill_files = 0
    crates = 0
    policy_yaml = 0
    ext_counts: dict[str, int] = {}

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirs += 1
        current = Path(dirpath)
        # Do not descend through symlinked directories.
        kept = []
        for name in dirnames:
            path = current / name
            if path.is_symlink():
                symlinks += 1
                if rel_of(root, path) is None:
                    escaped_symlinks += 1
                continue
            kept.append(name)
        dirnames[:] = kept
        if current.name == "crates" and current.parent == root:
            for name in kept:
                if (current / name / "Cargo.toml").is_file():
                    crates += 1
        for name in filenames:
            path = current / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                symlinks += 1
                if rel_of(root, path) is None:
                    escaped_symlinks += 1
                continue
            try:
                info = path.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            files += 1
            nbytes += info.st_size
            suffix = path.suffix.lower()
            if suffix:
                ext_counts[suffix] = ext_counts.get(suffix, 0) + 1
            if name == "SKILL.md":
                skill_md += 1
            if rel.startswith("skills/") or rel == "skills":
                skill_files += 1
            if name in {"policy.yaml", "policy.yml"}:
                policy_yaml += 1
            if suffix in WEIGHT_SUFFIXES and info.st_size >= LARGE_FILE_BYTES:
                weight_files.append(rel)
            if suffix == ".ko":
                kernel_modules.append(rel)
            if name == "openshell" and (info.st_mode & 0o111):
                executables_named_openshell.append(rel)
            if info.st_size >= LARGE_FILE_BYTES and len(large_files) < 12:
                large_files.append({"path": rel, "bytes": info.st_size})

    quarantine = {}
    qpath = root / "QUARANTINE.json"
    if qpath.is_file():
        try:
            quarantine = json.loads(qpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            quarantine = {}
    head = quarantine.get("head") if isinstance(quarantine, dict) else None
    stripped = quarantine.get("stripped") if isinstance(quarantine, dict) else None
    stripped_count = len(stripped) if isinstance(stripped, list) else 0

    license_text = read_text(root / "LICENSE", 4000)
    cargo_text = read_text(root / "Cargo.toml", 8000)
    toolchain = read_text(root / "rust-toolchain.toml", 2000)
    readme = read_text(root / "README.md")
    quickstart = read_text(root / "examples/sandbox-policy-quickstart/README.md")
    channel = CHANNEL.search(toolchain)
    version = VERSION.search(cargo_text)
    top = sorted(ext_counts.items(), key=lambda item: (-item[1], item[0]))[:12]

    wrapper = "scripts/bin/openshell"
    release_binary = [rel for rel in executables_named_openshell if rel != wrapper]
    findings = []
    if release_binary:
        findings.append("binary-present-not-run")
    elif wrapper in executables_named_openshell:
        findings.append("cli-wrapper-only")
    else:
        findings.append("binary-absent")
    findings.append("network-deny-smoke-not-run")
    findings.append("installer-not-run")

    results = {
        "label": label,
        "pin_expected": pin,
        "quarantine_head": head if isinstance(head, str) else "",
        "pin_match": isinstance(head, str) and head == pin,
        "git_dir_present": (root / ".git").exists(),
        "target_dir_present": (root / "target").is_dir(),
        "vendor_dir_present": (root / "vendor").is_dir(),
        "files": files,
        "dirs": dirs,
        "bytes": nbytes,
        "symlinks": symlinks,
        "escaped_symlinks": escaped_symlinks,
        "lightweight_under_50mb": nbytes < COPY_BAR_DECIMAL,
        "lightweight_under_50mib": nbytes < COPY_BAR_BYTES,
        "copy_bar_decimal_bytes": COPY_BAR_DECIMAL,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "crates": crates,
        "policy_yaml": policy_yaml,
        "skill_md": skill_md,
        "skill_files": skill_files,
        "stripped_records": stripped_count,
        "executables_named_openshell": executables_named_openshell,
        "cli_wrapper_present": wrapper in executables_named_openshell,
        "release_binary_present": bool(release_binary),
        "kernel_modules": kernel_modules,
        "weight_files": weight_files,
        "large_files": large_files,
        "extensions": [{"suffix": suffix, "count": count} for suffix, count in top],
        "license_apache_2": "Apache License" in license_text and "Version 2.0" in license_text,
        "cargo_license_apache": "Apache-2.0" in cargo_text,
        "workspace_version": version.group(1) if version else "",
        "rust_channel": channel.group(1) if channel else "",
        "install_sh_present": (root / "install.sh").is_file(),
        "demo_sh_present": (root / "examples/sandbox-policy-quickstart/demo.sh").is_file(),
        "readme_claims_kernel_enforcement": "Kernel-level enforcement" in readme,
        "quickstart_claims_default_deny": "all outbound network traffic is denied" in quickstart,
        "lure_counts": lure_counts(root),
        "network_denied_smokes": 0,
        "openshell_executed": False,
        "installer_executed": False,
        "upstream_instructions_followed": False,
    }
    scan = {"verdict": "NOT_RUN", "findings": findings}
    return scan, results


def emit(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only OpenShell tree measure.")
    parser.add_argument("--root", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--results", required=True)
    parser.add_argument("--pin", default=PIN_DEFAULT)
    args = parser.parse_args()
    root = Path(args.root)
    if not root.is_dir():
        return 2
    scan, results = measure(root.resolve(), args.pin.strip())
    emit(Path(args.out), scan)
    emit(Path(args.results), results)
    print(
        "network_denied_smokes={smokes} files={files} bytes={bytes} pin_match={pin} binary={binary}".format(
            smokes=results["network_denied_smokes"],
            files=results["files"],
            bytes=results["bytes"],
            pin=str(results["pin_match"]).lower(),
            binary=len(results["executables_named_openshell"]),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
