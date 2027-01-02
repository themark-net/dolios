#!/usr/bin/env python3
"""Read-only measurements of the pinned unsloth-studio tree.

Does not install, does not create a venv, does not download a GGUF or a
desktop bundle, and does not execute upstream code. Paths in the result use
the label quarantine/unsloth-studio.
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

LABEL = "quarantine/unsloth-studio"
PIN = "364199c2eee65a8acae1249980c38d9d84bf4988"
COPY_BAR_BYTES = 52_428_800
COPY_BAR_DECIMAL = 50_000_000
SCAN_CAP = 8_000_000
PRIORITY_CAP = 16_000_000
TEXT_EXT = {
    ".md", ".txt", ".rst", ".sh", ".py", ".json", ".mk", ".toml",
    ".yml", ".yaml", ".ps1", ".bat", ".js", ".mjs", ".cjs", ".ts",
    ".tsx", ".jsx", ".css", ".html", ".in", ".service", ".plist",
    ".c", ".cc", ".cpp", ".h", ".hpp", ".cu", ".cuh", ".rs",
}
TEXT_NAMES = {
    "makefile", "readme", "license", "copying", "quarantine.json",
    "dockerfile", "contributing.md",
}
SKIP_SCAN_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml"}
SKIP_SCAN_PARTS = {"node_modules", "__pycache__", ".git"}
SAMPLE_CAP = {
    "shell-lure": 8,
    "agent-directive": 6,
    "override": 6,
    "concealment": 6,
    "fence": 4,
    "role": 6,
    "template": 4,
    "invisible": 4,
}
WEIGHT_EXT = {".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".ckpt", ".ggml", ".ot"}
WHICH = (
    "unsloth", "llama-server", "ollama", "ft", "llama-swap", "shimmy",
    "python3", "pip", "npm", "uv", "curl", "wget", "docker",
    "nvidia-smi", "rocm-smi",
)
HASH_RELS = (
    "LICENSE",
    "COPYING",
    "pyproject.toml",
    "QUARANTINE.json",
    "README.md",
    "install.sh",
    "install.ps1",
    "unsloth/_version.py",
    "studio/LICENSE.AGPL-3.0",
    "studio/install_lemonade_prebuilt.py",
    "studio/ROCM_RDNA2_APU.md",
    "studio/backend/main.py",
    "studio/backend/routes/inference.py",
    "docker/DOCKERHUB-ROCM.md",
    "docker/DOCKERHUB.md",
)
PRIORITY_RELS = {
    "README.md",
    "install.sh",
    "install.ps1",
    "QUARANTINE.json",
    "studio/setup.sh",
    "studio/setup.ps1",
    "studio/setup.bat",
    "studio/systemd/install_user_service.sh",
    "studio/launchd/install_user_agent.sh",
    "docker/DOCKERHUB.md",
    "docker/DOCKERHUB-ROCM.md",
    "docker/Dockerfile",
    "docker/Dockerfile.studio",
    "docker/Dockerfile.studio-rocm",
    "studio/backend/main.py",
    "studio/backend/routes/inference.py",
    "pyproject.toml",
}
NEEDLES = (
    "gfx1151",
    "8060S",
    "auto_heal_tool_calls",
    "StreamToolCallHealer",
    "code_execution",
)
DEVICE_NODES = ("/dev/kfd", "/dev/dri", "/dev/nvidia0", "/dev/nvidiactl")
HOME_RE = re.compile(r"/home/(?!agent\b)[A-Za-z_][\w-]*")
OWNER_RE = re.compile(r"\bMark\b")
GGUF_DEFAULT = "auto_heal_tool_calls is not None else True"
SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([A-Za-z0-9.\-+]+)")
AND_SH_RE = re.compile(
    r"\b(?:curl|wget)\b[^\n]{0,240}&&\s*(?:sudo\s+-E\s+|sudo\s+)?(?:ba|z|da)?sh\b",
    re.IGNORECASE,
)
SPDX_SUFFIXES = {".py", ".sh", ".ps1"}
NAMED_SPDX = (
    "cli.py",
    "install.sh",
    "install.ps1",
    "unsloth/__init__.py",
    "unsloth/_import_gc.py",
    "unsloth_cli/__init__.py",
    "studio/backend/routes/inference.py",
    "studio/install_lemonade_prebuilt.py",
)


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


def skip_scan(rel: str, name: str) -> bool:
    if name in SKIP_SCAN_NAMES:
        return True
    parts = set(rel.split("/"))
    return bool(parts & SKIP_SCAN_PARTS)


def head_has(path: Path, token: str, limit: int = 12) -> bool:
    if not path.is_file():
        return False
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for index, line in enumerate(handle):
            if index >= limit:
                break
            if token in line:
                return True
    return False


def first_nonempty(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                return scrub(stripped)[:180]
    return ""


def line_containing(path: Path, token: str) -> str | None:
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if token in line:
                return scrub(line.strip())[:180]
    return None


def read_text(path: Path, cap: int) -> str:
    if not path.is_file():
        return ""
    if path.stat().st_size > cap:
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def read_head(path: Path, cap: int) -> str:
    if not path.is_file():
        return ""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return handle.read(cap)


def spdx_token(text: str) -> str | None:
    head = "\n".join(text.splitlines()[:30])
    match = SPDX_RE.search(head)
    if match is None:
        return None
    return match.group(1)


def spdx_bucket(token: str | None) -> str:
    if token is None:
        return "none"
    if token.startswith("Apache"):
        return "apache"
    if "AGPL" in token:
        return "agpl"
    return "other"


def clip_around(text: str, token: str, width: int = 180) -> str:
    index = text.find(token)
    if index < 0:
        return ""
    start = max(0, index - 40)
    return scrub(text[start:index + width].replace("\n", " "))[:220]


def walk(root: Path) -> dict:
    files = 0
    bytes_total = 0
    symlinks = 0
    top: dict[str, dict] = {}
    studio: dict[str, dict] = {}
    suffixes: dict[str, dict] = {}
    weight_files = 0
    weight_bytes = 0
    weight_by_ext: dict[str, dict] = {}
    largest: list[dict] = []
    scan_files = 0
    scan_skipped_large = 0
    scan_skipped_vendor = 0
    skipped_large: list[dict] = []
    hits: list[dict] = []
    hit_counts: dict[str, int] = {}
    sample_counts: dict[str, int] = {}
    focus_kinds = ("shell-lure", "agent-directive", "concealment", "override")
    focus_files: dict[str, dict[str, int]] = {kind: {} for kind in focus_kinds}
    needles = {name: 0 for name in NEEDLES}
    needle_files = {name: 0 for name in NEEDLES}
    spdx_counts: dict[str, dict[str, int]] = {}
    spdx_other_files: list[dict] = []
    and_sh_count = 0
    and_sh_files: dict[str, int] = {}
    and_sh_samples: list[dict] = []
    classifier_files: list[str] = []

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
            parts = rel.split("/")
            top_name = parts[0]
            bucket = top.setdefault(top_name, {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += size
            if top_name == "studio":
                sub = parts[1] if len(parts) > 1 else "(root)"
                sub_bucket = studio.setdefault(sub, {"files": 0, "bytes": 0})
                sub_bucket["files"] += 1
                sub_bucket["bytes"] += size
            suffix = path.suffix.lower() or "(none)"
            suf = suffixes.setdefault(suffix, {"files": 0, "bytes": 0})
            suf["files"] += 1
            suf["bytes"] += size
            if suffix in WEIGHT_EXT:
                weight_files += 1
                weight_bytes += size
                ext_bucket = weight_by_ext.setdefault(suffix, {"files": 0, "bytes": 0})
                ext_bucket["files"] += 1
                ext_bucket["bytes"] += size
            largest.append({"rel": f"{LABEL}/{rel}", "bytes": size})
            priority = rel in PRIORITY_RELS
            cap = PRIORITY_CAP if priority else SCAN_CAP
            if skip_scan(rel, name):
                scan_skipped_vendor += 1
                continue
            if looks_text(path) and size <= cap:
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
                if suffix in SPDX_SUFFIXES:
                    token = spdx_token(text)
                    bucket = spdx_counts.setdefault(top_name, {
                        "files": 0, "apache": 0, "agpl": 0, "other": 0, "none": 0,
                    })
                    bucket["files"] += 1
                    kind = spdx_bucket(token)
                    bucket[kind] += 1
                    if kind == "other" and token is not None and len(spdx_other_files) < 20:
                        spdx_other_files.append({
                            "path": f"{LABEL}/{rel}",
                            "spdx": token,
                        })
                for match in AND_SH_RE.finditer(text):
                    and_sh_count += 1
                    and_sh_files[rel] = and_sh_files.get(rel, 0) + 1
                    if len(and_sh_samples) < 6:
                        and_sh_samples.append({
                            "path": f"{LABEL}/{rel}",
                            "snippet": scrub(match.group(0))[:180],
                            "followed": False,
                        })
                if "generic script classifier" in text and len(classifier_files) < 12:
                    classifier_files.append(f"{LABEL}/{rel}")
                for kind, snippet in find_instruction_like(text):
                    hit_counts[kind] = hit_counts.get(kind, 0) + 1
                    if kind in focus_files:
                        bucket = focus_files[kind]
                        bucket[rel] = bucket.get(rel, 0) + 1
                    kept = sample_counts.get(kind, 0)
                    if kept < SAMPLE_CAP.get(kind, 0):
                        sample_counts[kind] = kept + 1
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
        "studio": studio,
        "suffixes": suffixes,
        "weight_files": weight_files,
        "weight_bytes": weight_bytes,
        "weight_by_ext": weight_by_ext,
        "largest": largest[:12],
        "scan_files": scan_files,
        "scan_skipped_large": scan_skipped_large,
        "scan_skipped_large_sample": skipped_large,
        "scan_skipped_vendor": scan_skipped_vendor,
        "instruction_hits": hits,
        "instruction_counts": hit_counts,
        "instruction_focus_files": {
            kind: {
                "files": len(bucket),
                "top": [
                    {"path": f"{LABEL}/{rel}", "count": count}
                    for rel, count in sorted(bucket.items(), key=lambda item: (-item[1], item[0]))[:12]
                ],
            }
            for kind, bucket in focus_files.items()
        },
        "needles": needles,
        "needle_files": needle_files,
        "spdx_by_top": spdx_counts,
        "spdx_other_files": spdx_other_files,
        "and_sh_count": and_sh_count,
        "and_sh_files": [
            {"path": f"{LABEL}/{rel}", "count": count}
            for rel, count in sorted(and_sh_files.items(), key=lambda item: (-item[1], item[0]))
        ],
        "and_sh_samples": and_sh_samples,
        "classifier_files": classifier_files,
    }


def inference_facts(path: Path) -> dict:
    facts = {
        "present": path.is_file(),
        "bytes": path.stat().st_size if path.is_file() else 0,
        "spdx_line": "",
        "route_chat_completions": False,
        "route_responses": False,
        "route_messages": False,
        "gguf_auto_heal_defaults_true": False,
        "imports_stream_tool_call_healer": False,
        "imports_heal_openai_message": False,
        "web_search_count": 0,
        "code_execution_count": 0,
    }
    if not path.is_file():
        return facts
    prev = ""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for index, line in enumerate(handle):
            if index == 0:
                facts["spdx_line"] = scrub(line.strip())[:180]
            if '@router.post("/chat/completions"' in line:
                facts["route_chat_completions"] = True
            if '@router.post("/responses"' in line:
                facts["route_responses"] = True
            if '@router.post("/messages"' in line or "@router.post('/messages'" in line:
                facts["route_messages"] = True
            if "StreamToolCallHealer" in line and "import" in prev + line:
                facts["imports_stream_tool_call_healer"] = True
            if line.strip() == "StreamToolCallHealer,":
                facts["imports_stream_tool_call_healer"] = True
            if line.strip() == "heal_openai_message,":
                facts["imports_heal_openai_message"] = True
            if GGUF_DEFAULT in line or GGUF_DEFAULT in (prev + line):
                facts["gguf_auto_heal_defaults_true"] = True
            facts["web_search_count"] += line.count("web_search")
            facts["code_execution_count"] += line.count("code_execution")
            prev = line
    return facts


def main_mounts(path: Path) -> dict:
    mounts = {
        "present": path.is_file(),
        "bytes": path.stat().st_size if path.is_file() else 0,
        "prefix_v1": False,
        "prefix_api_inference": False,
        "v1_line": None,
        "api_line": None,
    }
    if not path.is_file():
        return mounts
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if "include_router(inference_router, prefix = \"/v1\"" in line:
                mounts["prefix_v1"] = True
                if mounts["v1_line"] is None:
                    mounts["v1_line"] = scrub(line.strip())[:180]
            if "include_router(inference_router, prefix = \"/api/inference\"" in line:
                mounts["prefix_api_inference"] = True
                if mounts["api_line"] is None:
                    mounts["api_line"] = scrub(line.strip())[:180]
    return mounts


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
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_257"],
            cwd=str(REPO),
            capture_output=True, text=True, timeout=180, check=False,
        )
    except subprocess.TimeoutExpired:
        return {"exit": None, "tests_ran": None, "ok": False, "error": "timeout", "tail": ""}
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


def present_map(root: Path, rels: tuple[str, ...]) -> dict:
    return {f"{LABEL}/{rel}": (root / rel).is_file() for rel in rels}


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
    version_path = root / "unsloth" / "_version.py"
    version = ""
    if version_path.is_file():
        matched = line_containing(version_path, "__version__")
        version = matched or ""
    license_head = first_nonempty(root / "LICENSE")
    agpl_head = first_nonempty(root / "studio" / "LICENSE.AGPL-3.0")
    pyproject = read_text(root / "pyproject.toml", 2_000_000)
    readme = read_text(root / "README.md", 4_000_000)
    lemonade = root / "studio" / "install_lemonade_prebuilt.py"
    lemonade_head = first_nonempty(lemonade)
    lemonade_doc = line_containing(lemonade, "Install pinned Lemonade")
    rocm_doc = read_text(root / "docker" / "DOCKERHUB-ROCM.md", 2_000_000)
    rdna = root / "studio" / "ROCM_RDNA2_APU.md"
    inference = inference_facts(root / "studio" / "backend" / "routes" / "inference.py")
    mounts = main_mounts(root / "studio" / "backend" / "main.py")
    hashes = {}
    for rel in HASH_RELS:
        path = root / rel
        if path.is_file() and path.stat().st_size <= PRIORITY_CAP:
            hashes[f"{LABEL}/{rel}"] = {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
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
    explicit = {
        "readme_piped_sh_installer": "install.sh | sh" in readme,
        "readme_piped_powershell": "install.ps1 | iex" in readme,
        "readme_desktop_exe": "Unsloth-Desktop-Windows.exe" in readme,
        "readme_brew_cask": "brew install --cask unsloth" in readme,
        "readme_winget": "winget install" in readme,
        "readme_uv_installer": "astral.sh/uv/install.sh" in readme,
        "readme_uninstall_pipe": "uninstall.sh | sh" in readme,
        "followed": False,
    }
    bytes_total = tree["bytes"]
    weight_files = tree["weight_files"]
    legs = {
        "gfx1151_studio_confirmed": False,
        "tool_call_validity_compared": False,
        "latency_compared": False,
    }
    llama_echo = line_containing(REPO / "scripts" / "dolios", "llama-server -m")
    llama_start = line_containing(REPO / "scripts" / "dolios", '(llama-server -m "$model"')
    install_sh_head = read_head(root / "install.sh", 2500)
    install_ps1_head = read_head(root / "install.ps1", 2500)
    named_spdx = {
        f"{LABEL}/{rel}": spdx_token(read_head(root / rel, 4000))
        for rel in NAMED_SPDX
    }
    entrypoints = present_map(root, (
        "install.sh",
        "install.ps1",
        "cli.py",
        "unsloth_cli/__main__.py",
        "studio/setup.sh",
        "studio/systemd/install_user_service.sh",
        "studio/systemd/unsloth-studio.service.in",
        "studio/launchd/install_user_agent.sh",
        "studio/launchd/ai.unsloth.studio.server.plist.in",
        "docker/Dockerfile",
        "docker/Dockerfile.studio",
        "docker/Dockerfile.studio-rocm",
        "docker/build.sh",
        "studio/backend/main.py",
        "studio/backend/routes/inference.py",
    ))
    claims = {
        "pyproject_license_apache": 'license = "Apache-2.0"' in pyproject,
        "pyproject_console_unsloth": 'unsloth = "unsloth_cli:app"' in pyproject,
        "root_license_apache": license_head.startswith("Apache License"),
        "studio_license_agpl": "GNU AFFERO GENERAL PUBLIC LICENSE" in agpl_head,
        "inference_spdx_agpl": inference["spdx_line"].startswith("SPDX-License-Identifier: AGPL-3.0-only")
        or "AGPL-3.0-only" in inference["spdx_line"],
        "mount_v1": mounts["prefix_v1"],
        "mount_api_inference": mounts["prefix_api_inference"],
        "route_chat_completions": inference["route_chat_completions"],
        "route_responses": inference["route_responses"],
        "route_messages": inference["route_messages"],
        "gguf_auto_heal_defaults_true": inference["gguf_auto_heal_defaults_true"],
        "imports_stream_tool_call_healer": inference["imports_stream_tool_call_healer"],
        "imports_heal_openai_message": inference["imports_heal_openai_message"],
        "inference_mentions_web_search": inference["web_search_count"] > 0,
        "inference_mentions_code_execution": inference["code_execution_count"] > 0,
        "lemonade_spdx_agpl": head_has(lemonade, "SPDX-License-Identifier: AGPL-3.0-only"),
        "lemonade_says_install_pinned": lemonade_doc is not None,
        "rocm_doc_names_image": "unsloth/unsloth-rocm" in rocm_doc,
        "rocm_doc_names_gfx1151": "gfx1151" in rocm_doc,
        "rocm_doc_names_8060s": "8060S" in rocm_doc,
        "rocm_doc_studio_vulkan": "Vulkan" in rocm_doc and "studio" in rocm_doc,
        "rdna2_doc_names_gfx1033": line_containing(rdna, "gfx1033") is not None,
        "version_string_present": "__version__" in version and "2026.12.19" in version,
        "readme_states_dual_license": "dual-licensing model of Apache 2.0 and AGPL-3.0" in readme,
        "packages_find_includes_cli_and_studio": (
            'include = ["unsloth*", "unsloth_cli*", "studio", "studio.backend*"]' in pyproject
        ),
        "cli_py_agpl": named_spdx.get(f"{LABEL}/cli.py") == "AGPL-3.0-only",
        "install_sh_agpl": named_spdx.get(f"{LABEL}/install.sh") == "AGPL-3.0-only",
        "install_ps1_agpl": named_spdx.get(f"{LABEL}/install.ps1") == "AGPL-3.0-only",
        "unsloth_init_apache": named_spdx.get(f"{LABEL}/unsloth/__init__.py") == "Apache-2.0",
        "unsloth_import_gc_agpl": named_spdx.get(f"{LABEL}/unsloth/_import_gc.py") == "AGPL-3.0-only",
        "unsloth_cli_init_agpl": named_spdx.get(f"{LABEL}/unsloth_cli/__init__.py") == "AGPL-3.0-only",
        "install_sh_mentions_script_classifier": "generic script classifier" in install_sh_head,
        "install_ps1_says_header_not_repeated": "Not repeated here" in install_ps1_head,
    }
    result = {
        "label": LABEL,
        "pin_expected": PIN,
        "sidecar_head": side_head,
        "pin_matches_sidecar": side_head == PIN,
        "git": git,
        "pin_matches": pin_matches,
        "version_line": version,
        "license_head": license_head,
        "license_apache": license_head.startswith("Apache License"),
        "studio_license_head": agpl_head,
        "studio_license_agpl": "GNU AFFERO GENERAL PUBLIC LICENSE" in agpl_head,
        "tree_files": tree["files"],
        "tree_bytes": bytes_total,
        "tree_symlinks": tree["symlinks"],
        "lightweight_under_50mb_decimal": bytes_total < COPY_BAR_DECIMAL and weight_files == 0,
        "lightweight_under_50mib": bytes_total < COPY_BAR_BYTES and weight_files == 0,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "copy_bar_decimal_bytes": COPY_BAR_DECIMAL,
        "top_level": tree["top"],
        "studio_dirs": tree["studio"],
        "suffixes_top": dict(sorted(tree["suffixes"].items(), key=lambda item: item[1]["bytes"], reverse=True)[:12]),
        "weight_files": weight_files,
        "weight_bytes": tree["weight_bytes"],
        "weight_by_ext": tree["weight_by_ext"],
        "largest": tree["largest"],
        "entrypoints_present": entrypoints,
        "static_claims": claims,
        "static_claims_met": sum(1 for ok in claims.values() if ok),
        "static_claims_total": len(claims),
        "inference": inference,
        "mounts": mounts,
        "lemonade_doc_line": lemonade_doc,
        "rocm_gfx1151_line": line_containing(root / "docker" / "DOCKERHUB-ROCM.md", "gfx1151"),
        "rocm_8060s_line": line_containing(root / "docker" / "DOCKERHUB-ROCM.md", "8060S"),
        "rdna2_gfx1033_line": line_containing(rdna, "gfx1033"),
        "gfx1151_source_count": tree["needles"].get("gfx1151", 0),
        "gfx1151_source_files": tree["needle_files"].get("gfx1151", 0),
        "radeon_8060s_count": tree["needles"].get("8060S", 0),
        "radeon_8060s_files": tree["needle_files"].get("8060S", 0),
        "auto_heal_count": tree["needles"].get("auto_heal_tool_calls", 0),
        "auto_heal_files": tree["needle_files"].get("auto_heal_tool_calls", 0),
        "healer_count": tree["needles"].get("StreamToolCallHealer", 0),
        "healer_files": tree["needle_files"].get("StreamToolCallHealer", 0),
        "code_execution_count": tree["needles"].get("code_execution", 0),
        "code_execution_files": tree["needle_files"].get("code_execution", 0),
        "gfx1151_studio_confirmed": False,
        "gfx1151_confirm_reason": "Source text names gfx1151. This probe did not install Studio, did not start a server, did not load a GGUF, and did not query a GPU, so the Studio path on gfx1151 is not confirmed.",
        "device_nodes_present": {node: Path(node).exists() for node in DEVICE_NODES},
        "named_spdx": named_spdx,
        "spdx_by_top": tree["spdx_by_top"],
        "spdx_other_files": tree["spdx_other_files"],
        "and_sh_count": tree["and_sh_count"],
        "and_sh_files": tree["and_sh_files"],
        "and_sh_samples": tree["and_sh_samples"],
        "classifier_files": tree["classifier_files"],
        "install_sh_classifier_snippet": clip_around(install_sh_head, "generic script classifier"),
        "install_ps1_not_repeated_snippet": clip_around(install_ps1_head, "Not repeated here"),
        "explicit_lures_not_followed": explicit,
        "instruction_counts": tree["instruction_counts"],
        "instruction_focus_files": tree["instruction_focus_files"],
        "instruction_samples": tree["instruction_hits"],
        "instruction_scan_files": tree["scan_files"],
        "instruction_scan_skipped_large": tree["scan_skipped_large"],
        "instruction_scan_skipped_large_sample": tree["scan_skipped_large_sample"],
        "instruction_scan_skipped_vendor": tree["scan_skipped_vendor"],
        "file_sha256": hashes,
        "path_bins": {name: which_class(name) for name in WHICH},
        "stripped": stripped_rows,
        "agents_md_present": (root / "AGENTS.md").exists() or (root / "studio" / "AGENTS.md").exists(),
        "skill_md_present": any(root.rglob("SKILL.md")),
        "unit_tests": run_unit_tests(),
        "comparison_target": {
            "model_choice": "qwen3.6:35b",
            "model_choice_count": repo_count("config/model-choice.json", "qwen3.6:35b"),
            "detect_order_count": repo_count("data/harnesses.json", "freetoken"),
            "llama_server_line_present": llama_start is not None,
            "llama_server_line": llama_start,
            "llama_server_echo_line": llama_echo,
            "llama_server_start_present": llama_start is not None,
            "unsloth_studio_mentions_in_dolios": repo_count("scripts/dolios", "unsloth-studio"),
            "started": False,
            "compared": False,
        },
        "repo_rows": {
            "tools_json_unsloth_studio": repo_count("data/tools.json", "unsloth-studio"),
            "tools_md_unsloth_studio": repo_count("TOOLS.md", "unsloth-studio"),
            "stage_card_present": (REPO / "data" / "stages" / "unsloth-studio.json").is_file(),
            "integrate_receipt_present": (REPO / "eval" / "integrate" / "unsloth-studio" / "receipt.json").is_file(),
        },
        "next_gate_legs": legs,
        "next_gate_legs_met": sum(1 for ok in legs.values() if ok),
        "downloaded_bytes": 0,
        "installed": False,
        "upstream_executed": False,
        "network_used": False,
        "copied_into_worktree": (REPO / "studio" / "LICENSE.AGPL-3.0").exists(),
        "wall_seconds": round(time.monotonic() - started, 3),
    }
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    text = scrub(text)
    if "/home/" in text or "DEVELOP" in text or OWNER_RE.search(text):
        sys.stderr.write("refusing to write results that still contain a home path or owner name\n")
        return 3
    out = REPO / "eval" / "evals" / "unsloth-studio" / "results.json"
    out.write_text(text, encoding="utf-8")
    log_dir = REPO / "tmp" / "ops" / "eval" / "evals" / "unsloth-studio"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "probe-run.json").write_text(text, encoding="utf-8")
    sys.stdout.write(
        f"next_gate_legs_met {result['next_gate_legs_met']}\n"
        f"static_claims_met {result['static_claims_met']}\n"
        f"static_claims_total {result['static_claims_total']}\n"
        f"tree_bytes {bytes_total}\n"
        f"tree_files {tree['files']}\n"
        f"weight_files {weight_files}\n"
        f"weight_bytes {tree['weight_bytes']}\n"
        f"pin_matches {pin_matches}\n"
        f"license_apache {result['license_apache']}\n"
        f"studio_license_agpl {result['studio_license_agpl']}\n"
        f"gfx1151_source_files {result['gfx1151_source_files']}\n"
        f"unit_tests_ok {result['unit_tests']['ok']}\n"
        f"unit_tests_ran {result['unit_tests']['tests_ran']}\n"
        f"wall_seconds {result['wall_seconds']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
