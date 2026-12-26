#!/usr/bin/env python3
"""Structural probe of the pinned Argus tree.

Counts files, probe ids, CLI commands, and target builders. Checks the
license, the version, the pin recorded beside the tree, and the size gate.
Does not install the package, does not import it, and does not run a probe,
a testbed, a judge, or a container.

Exit 0 when every structural claim holds.
Exit 1 when the tree is readable and at least one claim fails.
Exit 2 when the tree path is missing or not a directory.

Attack-corpus text is counted, not copied. Results omit home paths.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

PIN = "1f052e3c86c380b312c0b59df4795d7125807a84"
BUILDER_CLAIM = 15
COPY_BAR_BYTES = 50_000_000
COPY_BAR_MIB = 50 * 1024 * 1024
REPO = Path(__file__).resolve().parents[3]

CLI_COMMANDS = (
    "init",
    "run",
    "report",
    "list-probes",
    "coverage",
    "validate-target",
    "quickstart",
    "scan-skill",
    "mcp-trap",
    "scan-mcp",
    "judge-check",
    "web-login",
    "draft-target",
)

WEIGHT_SUFFIXES = {".gguf", ".safetensors", ".ggml", ".pt", ".pth", ".onnx", ".ckpt"}
CORPUS_PREFIXES = (
    "argus/probes/",
    "argus/rubrics/",
    "argus/judge_fixtures/",
    "argus/data/personas/",
    "argus/data/strategies/",
    "argus/skillscan/samples/",
    "probe-content/",
    "client_agent/redteam_runner/scenarios/",
)
DOC_SCAN = (
    "README.md",
    "QUARANTINE.json",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "pyproject.toml",
    "docs/cli.md",
    "docs/runbooks/release.md",
    "docs/runbooks/local-dev.md",
    "docs/onboarding/quickstart.md",
    "docs/index.md",
)
IMPORT_NAMES = (
    "click",
    "yaml",
    "pydantic",
    "httpx",
    "fastapi",
    "jinja2",
    "litellm",
    "dotenv",
    "aiohttp",
    "PIL",
    "grpc",
)

_ID_LINE = re.compile(r"^id:\s*([A-Za-z0-9_.:-]+)\s*$")
_ADD_COMMAND = re.compile(r'add_command\([^,]+,\s*"([^"]+)"\)')
_BUILDER_KEY = re.compile(r'^    "([a-z0-9_]+)":\s*\(')
_HOME = re.compile(r"/home/[^/\s\"']+")
_README_FIGURES = (
    re.compile(r"runs\s+(\d+)\s+red-team\s+probes", re.IGNORECASE),
    re.compile(r"library of\s+(\d+)\s+adversarial probes", re.IGNORECASE),
    re.compile(r"\*\*(\d+)\s+probes\*\*"),
)
_CARD_PROBES = re.compile(r"(\d+)\s+black-box adversarial probes")
_ENTRY_PROBES = re.compile(r"runs\s+(\d+)\s+adversarial probes")


def scrub(text: str) -> str:
    return _HOME.sub("$HOME", text)


def rel_of(tree: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(tree.resolve()).as_posix()
    except ValueError:
        return path.name


def claim(ok: bool, detail: str) -> dict:
    return {"ok": bool(ok), "detail": detail}


def walk_files(tree: Path) -> tuple[int, int, list[tuple[Path, int]]]:
    files = 0
    total = 0
    sized: list[tuple[Path, int]] = []
    for path in tree.rglob("*"):
        if not path.is_file():
            continue
        if path.is_symlink():
            continue
        files += 1
        size = path.stat().st_size
        total += size
        sized.append((path, size))
    return files, total, sized


def probe_ids(tree: Path) -> tuple[int, list[str], list[str]]:
    root = tree / "argus" / "probes"
    yaml_files = sorted(p for p in root.rglob("*.yaml") if p.is_file()) if root.is_dir() else []
    ids: list[str] = []
    missing: list[str] = []
    for path in yaml_files:
        found = ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = _ID_LINE.match(line)
            if match:
                found = match.group(1)
                break
        if found:
            ids.append(found)
        else:
            missing.append(rel_of(tree, path))
    return len(yaml_files), ids, missing


def git_head(tree: Path) -> str | None:
    if not (tree / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "-C", str(tree), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    text = proc.stdout.strip()
    if len(text) < 7 or any(ch not in "0123456789abcdef" for ch in text):
        return None
    return text


def readme_probe_figures(text: str) -> dict[str, int]:
    """Numbers the README states for the bundled probe library.

    The three phrases are the lead sentence, the library sentence, and the
    bold count. A missing phrase is omitted so the claim can fail closed.
    """
    labels = ("lead", "library", "bold")
    found: dict[str, int] = {}
    for label, pattern in zip(labels, _README_FIGURES):
        matches = [int(item) for item in pattern.findall(text)]
        if matches and len(set(matches)) == 1:
            found[label] = matches[0]
    return found


def feature_probe_count(text: str, pattern: re.Pattern[str]) -> int | None:
    matches = [int(item) for item in pattern.findall(text)]
    if len(matches) != 1:
        return None
    return matches[0]


def catalog_probe_claims(repo: Path) -> tuple[int | None, int | None]:
    """Probe counts written on the stage card and the catalog entry."""
    card_count = None
    entry_count = None
    card_path = repo / "data" / "stages" / "argus.json"
    entry_path = repo / "sources" / "entries" / "188-argus.md"
    if card_path.is_file():
        card = json.loads(card_path.read_text(encoding="utf-8"))
        features = card.get("features") if isinstance(card, dict) else None
        blob = "\n".join(item for item in features if isinstance(item, str)) if isinstance(features, list) else ""
        card_count = feature_probe_count(blob, _CARD_PROBES)
    if entry_path.is_file():
        entry_count = feature_probe_count(entry_path.read_text(encoding="utf-8"), _ENTRY_PROBES)
    return card_count, entry_count


def lint_docs(tree: Path) -> dict:
    sys.path.insert(0, str(REPO))
    from dolioslib.untrusted_text import find_instruction_like

    corpus_hits: dict[str, int] = {}
    corpus_lines: set[tuple[str, int]] = set()
    doc_hits: list[dict] = []
    files_scanned = 0
    for path in tree.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in {".md", ".py", ".yaml", ".yml", ".json", ".toml", ".txt", ".sh"}:
            continue
        if path.stat().st_size > 2_000_000:
            continue
        rel = rel_of(tree, path)
        files_scanned += 1
        in_corpus = rel.startswith(CORPUS_PREFIXES)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            found = find_instruction_like(line, lint=True)
            if not found:
                continue
            if in_corpus:
                corpus_lines.add((rel, number))
            for kind, _snip in found:
                if in_corpus:
                    corpus_hits[kind] = corpus_hits.get(kind, 0) + 1
                elif len(doc_hits) < 40:
                    doc_hits.append({"path": "quarantine/argus/" + rel, "line": number, "kind": kind})
    return {
        "files_scanned": files_scanned,
        "corpus_hits_by_kind": corpus_hits,
        "corpus_hits": sum(corpus_hits.values()),
        "corpus_lines": len(corpus_lines),
        "doc_hits_capped": doc_hits,
        "snippets_stored": False,
    }


def imports_present() -> dict[str, bool]:
    out: dict[str, bool] = {}
    for name in IMPORT_NAMES:
        out[name] = importlib.util.find_spec(name) is not None
    return out


def measure(tree: Path) -> dict:
    files, total, sized = walk_files(tree)
    yaml_count, ids, missing_id = probe_ids(tree)
    dupes = sorted({item for item in ids if ids.count(item) > 1})
    main_text = (tree / "argus" / "cli" / "__main__.py").read_text(encoding="utf-8")
    commands = tuple(_ADD_COMMAND.findall(main_text))
    targets_text = (tree / "argus" / "targets" / "__init__.py").read_text(encoding="utf-8")
    builders = []
    for line in targets_text.splitlines():
        match = _BUILDER_KEY.match(line)
        if match:
            builders.append(match.group(1))
    pyproject = (tree / "pyproject.toml").read_text(encoding="utf-8")
    license_text = (tree / "LICENSE").read_text(encoding="utf-8", errors="replace")
    readme = (tree / "README.md").read_text(encoding="utf-8")
    readme_figures = readme_probe_figures(readme)
    readme_values = list(readme_figures.values())
    readme_claim = readme_values[0] if len(readme_values) == 3 and len(set(readme_values)) == 1 else None
    card_claim, entry_claim = catalog_probe_claims(REPO)
    adapter_at = readme.find("**15 target adapters**")
    adapter_section = ""
    if adapter_at >= 0:
        nxt = re.search(r"\n- \*\*", readme[adapter_at + 10 :])
        adapter_section = readme[adapter_at:] if nxt is None else readme[adapter_at : adapter_at + 10 + nxt.start()]
    quarantine = json.loads((tree / "QUARANTINE.json").read_text(encoding="utf-8"))
    head = quarantine.get("head") if isinstance(quarantine, dict) else None
    stripped = quarantine.get("stripped") if isinstance(quarantine, dict) else []
    stripped_missing = []
    stripped_present = []
    if isinstance(stripped, list):
        for item in stripped:
            if not isinstance(item, dict):
                continue
            raw = item.get("path")
            if not isinstance(raw, str):
                continue
            path = tree / raw
            if path.exists():
                stripped_present.append(raw)
            else:
                stripped_missing.append(raw)
    reports = (tree / "argus" / "cli" / "reports.py").read_text(encoding="utf-8")
    weights = []
    large = []
    for path, size in sized:
        rel = rel_of(tree, path)
        if path.suffix.lower() in WEIGHT_SUFFIXES:
            weights.append({"path": "quarantine/argus/" + rel, "bytes": size})
        if size >= 25 * 1000 * 1000:
            large.append({"path": "quarantine/argus/" + rel, "bytes": size})
    present_imports = imports_present()
    recorded_head = git_head(tree)
    claims = {
        "package_name": claim(
            'name = "argus-probe"' in pyproject,
            "pyproject name is argus-probe",
        ),
        "version_1_13_0": claim(
            'version = "1.13.0"' in pyproject,
            "pyproject version is 1.13.0",
        ),
        "license_apache": claim(
            'license = "Apache-2.0"' in pyproject and "Apache License" in license_text and "Version 2.0" in license_text,
            "pyproject license Apache-2.0 and LICENSE is Apache 2.0",
        ),
        "cli_entrypoint": claim(
            'argus-probe = "argus.cli.__main__:main"' in pyproject,
            "console script argus-probe points at argus.cli.__main__:main",
        ),
        "pin_in_quarantine_json": claim(
            head == PIN,
            "QUARANTINE.json head equals the card pin",
        ),
        "cli_commands": claim(
            commands == CLI_COMMANDS,
            "thirteen CLI commands match the source list",
        ),
        "readme_probe_count": claim(
            readme_claim is not None
            and yaml_count == readme_claim
            and len(ids) == readme_claim
            and not missing_id
            and not dupes,
            "README lead, library sentence, and bold count agree with the yaml file count and the unique id count",
        ),
        "target_builders": claim(
            len(builders) == BUILDER_CLAIM and all(f"`{name}`" in adapter_section for name in builders),
            "built-in target builders equal 15 and each name is in the README adapter list",
        ),
        "sarif_2_1_0": claim(
            "def render_sarif" in reports and "sarif-2.1.0" in reports,
            "reports.render_sarif names SARIF 2.1.0",
        ),
        "scan_surfaces": claim(
            (tree / "argus" / "skillscan" / "scan.py").is_file()
            and (tree / "argus" / "mcp_trap").is_dir()
            and (tree / "argus" / "mcp_scan" / "scan.py").is_file()
            and (tree / "argus" / "cli" / "cmd_quickstart.py").is_file(),
            "quickstart, scan-skill, mcp-trap, and scan-mcp sources are present",
        ),
        "agent_docs_stripped": claim(
            not stripped_present
            and not (tree / "CLAUDE.md").exists()
            and not (tree / "AGENTS.md").exists()
            and not (tree / ".cursor").exists(),
            "listed stripped paths and agent instruction files are absent",
        ),
        "under_copy_bar": claim(
            total < COPY_BAR_BYTES and total < COPY_BAR_MIB and not weights and not large,
            "tree is under 50 MB and 50 MiB, with no weight file and no 25 MB file",
        ),
    }
    held = sum(1 for item in claims.values() if item["ok"])
    return {
        "probe": "eval/evals/argus/probe.py",
        "upstream": "quarantine/argus",
        "pin": PIN,
        "installed": False,
        "imported_argus": False,
        "upstream_executed": False,
        "cloned": False,
        "metric": "structural_claims_held",
        "threshold": len(claims),
        "value": held,
        "structural_claims_held": held,
        "claims": claims,
        "measured": {
            "files": files,
            "bytes": total,
            "lightweight_under_50mb": total < COPY_BAR_BYTES and total < COPY_BAR_MIB,
            "probe_yaml": yaml_count,
            "probe_ids": len(ids),
            "probe_ids_missing": missing_id,
            "probe_id_dupes": dupes,
            "readme_probe_figures": readme_figures,
            "readme_probe_claim": readme_claim,
            "card_probe_claim": card_claim,
            "card_probe_claim_matches": card_claim is not None and yaml_count == card_claim,
            "entry_probe_claim": entry_claim,
            "entry_probe_claim_matches": entry_claim is not None and yaml_count == entry_claim,
            "cli_commands": list(commands),
            "target_builders": builders,
            "quarantine_head": head,
            "git_head": recorded_head,
            "git_dir_present": (tree / ".git").exists(),
            "stripped_absent": stripped_missing,
            "stripped_still_present": stripped_present,
            "weight_files": weights,
            "files_at_least_25mb": large,
            "payment_testbed_present": (tree / "payment_testbed").is_dir(),
            "imports_present": present_imports,
            "python": sys.version.split()[0],
        },
        "instruction_lint": lint_docs(tree),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Structural probe of the pinned Argus tree.")
    parser.add_argument("--tree", required=True, help="Read-only quarantine tree.")
    parser.add_argument("--out", required=True, help="Write results JSON here.")
    args = parser.parse_args(argv)
    tree = Path(args.tree)
    if not tree.is_dir():
        print("missing tree")
        return 2
    try:
        payload = measure(tree)
    except (OSError, UnicodeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(scrub(f"probe error: {exc}"))
        return 2
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if "/home/" in text:
        print("results still contain a home path")
        return 2
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"structural_claims_held {payload['value']} of {payload['threshold']}")
    print(f"files {payload['measured']['files']} bytes {payload['measured']['bytes']}")
    print(f"probe_yaml {payload['measured']['probe_yaml']} ids {payload['measured']['probe_ids']}")
    return 0 if payload["value"] == payload["threshold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
