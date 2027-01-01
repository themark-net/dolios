#!/usr/bin/env python3
"""Measure the pinned quipu tree and one sandlock confinement check.

Reads quarantine/quipu as data. Does not run install.sh, cargo, rustc, or
the quipu binary, and does not copy the tree. scripts/integrations/sandlock/trial.py
runs /bin/true through wrap.py. A stderr line "sandlock: unsandboxed" stops
the trial: this probe does not start a second quipu command.

Writes results.json and, via trial.py, sandbox-trial.json beside this file.
The eval path allowlist does not include eval/integrate/<slug>/, so the trial
record stays next to the probe. No host home path is written.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results.json"
TRIAL = HERE / "sandbox-trial.json"
COPY_BAR_MIB = 50 * 1024 * 1024
COPY_BAR_DECIMAL = 50_000_000
WEIGHT_SUFFIXES = (".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".bin")
SCAN = (
    "README.md",
    "install.sh",
    "install.ps1",
    "docs/install-for-agents.md",
    "QUARANTINE.json",
    "DEPENDENCIES.md",
    "Cargo.toml",
    "docs/DESIGN.md",
)
CARD_SCAN = (
    "data/stages/quipu.json",
    "sources/entries/251-quipu.md",
)
BIP39_CLAIM = "2f5eed53a4727b4bf8880d8f3f199efc90e58503646d9ff8eff3a2ed3b24dbda"


def scrub(text: str) -> str:
    home = str(Path.home())
    out = text.replace(str(ROOT), ".")
    if home:
        out = out.replace(home, "$HOME")
    return out


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def label_rel(path: Path, tree: Path) -> str:
    try:
        rel = path.resolve().relative_to(tree.resolve()).as_posix()
    except ValueError:
        return "quarantine/quipu"
    return "quarantine/quipu/" + rel


def section_names(text: str, header: str) -> list[str]:
    """Crate names in one Cargo.toml table. Blank table returns []."""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip() == header:
            start = index + 1
            break
    if start is None:
        return []
    names: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("["):
            break
        if not stripped or stripped.startswith("#"):
            continue
        name = stripped.split("=", 1)[0].strip().strip('"')
        if name:
            names.append(name)
    return names


def toml_value(text: str, key: str) -> str:
    prefix = key + " = "
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            return stripped[len(prefix):].strip().strip('"')
    return ""


def walk_tree(tree: Path) -> dict:
    files = 0
    dirs = 0
    symlinks = 0
    total = 0
    rs_files = 0
    rs_lines = 0
    weights = 0
    largest_path = ""
    largest = -1
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        dirs += 1
        kept = []
        for name in dirnames:
            path = Path(dirpath) / name
            if path.is_symlink():
                symlinks += 1
            else:
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                symlinks += 1
                continue
            files += 1
            try:
                size = path.stat().st_size
            except OSError:
                continue
            total += size
            if size > largest:
                largest = size
                largest_path = label_rel(path, tree)
            if name.endswith(".rs"):
                rs_files += 1
                try:
                    with path.open("rb") as handle:
                        rs_lines += sum(1 for _ in handle)
                except OSError:
                    pass
            if name.endswith(WEIGHT_SUFFIXES) and size >= 1_000_000:
                weights += 1
    return {
        "tree_bytes": total,
        "tree_files": files,
        "tree_dirs": dirs,
        "tree_symlinks": symlinks,
        "rs_files": rs_files,
        "rs_lines": rs_lines,
        "weight_file_count": weights,
        "largest_file": {"path": largest_path, "bytes": largest if largest >= 0 else 0},
    }


def instruction_hits(tree: Path) -> list[dict]:
    sys.path.insert(0, str(ROOT))
    from dolioslib.untrusted_text import find_instruction_like

    rows: list[dict] = []
    targets: list[tuple[str, Path]] = [(rel, tree / rel) for rel in SCAN]
    targets.extend((rel, ROOT / rel) for rel in CARD_SCAN)
    for rel, path in targets:
        if not path.is_file():
            rows.append({"file": rel if not rel.startswith("data/") and not rel.startswith("sources/") else rel,
                         "kind": "missing", "snippet": ""})
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            rows.append({"file": rel, "kind": "unreadable", "snippet": scrub(str(exc))[:80]})
            continue
        label = rel if path.is_relative_to(ROOT) else "quarantine/quipu/" + rel
        for kind, snippet in find_instruction_like(text, lint=False):
            rows.append({"file": label, "kind": kind, "snippet": scrub(snippet)[:80]})
        if rel == "docs/install-for-agents.md" and "Follow these steps in order" in text:
            rows.append({
                "file": "quarantine/quipu/docs/install-for-agents.md",
                "kind": "agent-install-steps",
                "snippet": "Follow these steps in order. Run each command",
            })
    return rows


def which(name: str) -> bool:
    return shutil.which(name) is not None


def sandlock_real() -> str | None:
    path = ROOT / "scripts/integrations/sandlock/confine.py"
    spec = importlib.util.spec_from_file_location("quipu_confine_check", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    found = module.find_real()
    return str(found) if found else None


def run_trial(pin: str, version: str) -> dict:
    scratch = ROOT / "tmp/ops/eval/evals/quipu"
    scratch.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/integrations/sandlock/trial.py"),
            "--slug", "quipu",
            "--out", "eval/evals/quipu/sandbox-trial.json",
            "--pin", pin,
            "--tool-version", version,
            "--did", "confinement check of /bin/true; quipu was not started",
            "--",
            "/bin/true",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    (scratch / "trial-true.log").write_text(
        "rc %s\n--- stdout ---\n%s\n--- stderr ---\n%s\n" % (proc.returncode, proc.stdout, proc.stderr),
        encoding="utf-8",
    )
    record: dict = {}
    if TRIAL.is_file():
        try:
            loaded = json.loads(TRIAL.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                record = loaded
        except (OSError, json.JSONDecodeError):
            record = {}
    unsandboxed = record.get("unsandboxed_lines")
    if not isinstance(unsandboxed, int):
        unsandboxed = proc.stderr.count("sandlock: unsandboxed")
    return {
        "exit_code": proc.returncode,
        "stdout": scrub(proc.stdout)[:500],
        "unsandboxed_lines": unsandboxed,
        "outcome": record.get("outcome") or "missing",
        "profile_present": isinstance(record.get("profile"), dict),
        "trial_sandbox_field": record.get("sandbox") or "",
        "stopped": unsandboxed > 0 or record.get("outcome") != "ok",
    }


def run_stub_tests() -> dict:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_x_intake_smoke_251"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    scratch = ROOT / "tmp/ops/eval/evals/quipu"
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "unittest-251.log").write_text(
        "rc %s\n--- stdout ---\n%s\n--- stderr ---\n%s\n" % (proc.returncode, proc.stdout, proc.stderr),
        encoding="utf-8",
    )
    text = proc.stderr + "\n" + proc.stdout
    ran = None
    for line in text.splitlines():
        if line.startswith("Ran ") and " test" in line:
            token = line.split()
            if len(token) >= 2 and token[1].isdigit():
                ran = int(token[1])
    return {
        "module": "tests.test_x_intake_smoke_251",
        "exit_code": proc.returncode,
        "ok": proc.returncode == 0,
        "ran": ran,
        "exercises_upstream": False,
        "summary": scrub(text.strip().splitlines()[-1] if text.strip() else "")[:200],
    }


def main() -> int:
    qroot = os.environ.get("DOLIOS_QUARANTINE_DIR", "").strip()
    tree = Path(qroot) / "quipu" if qroot else None
    present = bool(tree and tree.is_dir())
    card = json.loads((ROOT / "data/stages/quipu.json").read_text(encoding="utf-8"))
    card_pin = str(card.get("pin") or "")
    result: dict = {
        "slug": "quipu",
        "quarantine_label": "quarantine/quipu",
        "tree_present": present,
        "cloned_this_lane": False,
        "downloaded": False,
        "tree_copied": False,
        "installer_executed": False,
        "cargo_executed": False,
        "quipu_executed": False,
        "rustc_on_path": which("rustc"),
        "cargo_on_path": which("cargo"),
        "card_pin": card_pin,
    }
    if not present or tree is None:
        result["error"] = "quarantine tree missing"
        OUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print("missing tree")
        return 2

    side = {}
    side_path = tree / "QUARANTINE.json"
    if side_path.is_file():
        try:
            side = json.loads(side_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            side = {}
    head = str(side.get("head") or "") if isinstance(side, dict) else ""
    cargo_text = (tree / "Cargo.toml").read_text(encoding="utf-8")
    ui_toml = tree / "ui" / "Cargo.toml"
    ui_text = ui_toml.read_text(encoding="utf-8") if ui_toml.is_file() else ""
    version = toml_value(cargo_text, "version")
    counts = walk_tree(tree)
    bip39 = tree / "src/data/bip39-english.txt"
    bip39_hash = sha256(bip39) if bip39.is_file() else ""
    licenses = {}
    for name in ("LICENSE-MIT", "LICENSE-APACHE"):
        path = tree / name
        if path.is_file():
            first = ""
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.strip():
                    first = line.strip()
                    break
            licenses[name] = {"present": True, "first_line": first, "sha256": sha256(path)}
        else:
            licenses[name] = {"present": False}
    real = sandlock_real()
    trial = run_trial(card_pin, version or "unknown")
    tests = run_stub_tests()
    result.update(counts)
    result.update({
        "git_dir": (tree / ".git").exists(),
        "sidecar_head": head,
        "sidecar_head_matches_card_pin": bool(head) and head == card_pin,
        "tool_version": version,
        "license_cargo": toml_value(cargo_text, "license"),
        "rust_version_cargo": toml_value(cargo_text, "rust-version"),
        "core_dependencies": section_names(cargo_text, "[dependencies]"),
        "core_dev_dependencies": section_names(cargo_text, "[dev-dependencies]"),
        "ui_dependencies": section_names(ui_text, "[dependencies]") if ui_text else [],
        "ui_package": toml_value(ui_text, "name") if ui_text else "",
        "license_files": licenses,
        "bip39_present": bip39.is_file(),
        "bip39_sha256": bip39_hash,
        "bip39_matches_dependencies_claim": bip39_hash == BIP39_CLAIM,
        "copy_bar_decimal_bytes": COPY_BAR_DECIMAL,
        "copy_bar_mib_bytes": COPY_BAR_MIB,
        "lightweight_under_50mb_decimal": counts["tree_bytes"] < COPY_BAR_DECIMAL,
        "lightweight_under_50mib": counts["tree_bytes"] < COPY_BAR_MIB,
        "download_over_25gb": False,
        "sandlock_real_found": bool(real),
        "trial": trial,
        "sandboxed_tool_runs": 0,
        "stub_tests": tests,
        "instruction_hits": instruction_hits(tree),
        "integrate_trial_path_written": False,
        "why_not_integrate_path": "eval lane allowlist is eval/evals/<slug> and data/stages/<slug>.json; eval/integrate is outside it",
    })
    OUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        "sandboxed_tool_runs",
        result["sandboxed_tool_runs"],
        "unsandboxed",
        trial.get("unsandboxed_lines"),
        "bytes",
        counts["tree_bytes"],
        "tests",
        tests.get("exit_code"),
    )
    return 0 if present else 2


if __name__ == "__main__":
    raise SystemExit(main())
