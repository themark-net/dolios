#!/usr/bin/env python3
"""Score the agent-manager pin from a local tree.

Does not build, install, or launch the tool. Does not attach to a live
tmux socket and does not write a grok config.

Exit 0: all eight source features are in the tree, LICENSE is Apache-2.0,
git HEAD is either absent or equal to the pin, and a QUARANTINE.json head
field, when present and hexadecimal, equals the pin. The result also records
tree size and instruction-like hit counts. It does not store snippets, and
it does not copy any other field from that sidecar.
Exit 1: the tree is readable and a feature, the license, a present HEAD,
or a present sidecar head disagrees. A HEAD that differs from the pin fails
here. A sidecar head that differs from the pin fails here too, as does a
sidecar file that cannot be read or whose head is not hexadecimal.
Exit 2: the tree path is missing or not a directory.

A pass means the source text matches the entry claims. It does not mean
the binary ran. A missing HEAD does not by itself fail the pin check.
A missing sidecar does not by itself fail it either. The sidecar head is
not a git HEAD.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

PIN = "cbe5fb9bd248636ebeb5ac6f97ab83940d04fb2d"
THRESHOLD = 8
COPY_BAR_BYTES = 50 * 1024 * 1024
_SKIP_DIRS = {".git"}
_TEXT_SUFFIXES = {
    ".go", ".md", ".sh", ".ps1", ".yml", ".yaml", ".json", ".txt",
    ".mod", ".sum", ".py", ".toml",
}
_TEXT_NAMES = {"LICENSE", "NOTICE", "Makefile"}

# Eight claims from the catalog entry, checked as source text at the pin.
FEATURES = (
    {
        "id": "private_tmux_socket",
        "path": "internal/tmux/tmux.go",
        "needles": ('const defaultSocket = "agentmgr"',),
    },
    {
        "id": "grok_no_leader",
        "path": "internal/launch/launch.go",
        "needles": ('if toolName == "grok"', 'baseCommand += " --no-leader"'),
    },
    {
        "id": "grok_status_rules",
        "path": "internal/config/builtin.go",
        "needles": (
            "[tools.grok]",
            'resume_by_id_command = "grok --resume {id}"',
            'Grok prints a live "Worked for 1m20s"',
        ),
    },
    {
        "id": "grok_fork_command",
        "path": "internal/config/builtin.go",
        "needles": (
            'fork_command = "grok --resume {id} --fork-session --session-id {new_id}"',
        ),
    },
    {
        "id": "cli_spawn_and_send",
        "path": "internal/cli/session.go",
        "needles": (
            "spawn [--name <name>] [--prompt <text>] [--saved <name>]",
            'send <session-id> ["<message>"] [--saved <name>] [--from <name>] [--json]',
        ),
    },
    {
        "id": "mcp_create_session",
        "path": "internal/mcpserver/mcpserver.go",
        "needles": ('Name: "create_session"',),
    },
    {
        "id": "diff_review_cli",
        "path": "internal/cli/review.go",
        "needles": ('"review-repo <path>"',),
    },
    {
        "id": "script_outside_tui",
        "path": "internal/cli/cli.go",
        "needles": ("also run from a script outside Agent Manager",),
    },
)


def _read(root: Path, rel: str) -> str | None:
    path = root / rel
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git_head(root: Path) -> str | None:
    head = root / ".git" / "HEAD"
    if not head.is_file():
        return None
    raw = head.read_text(encoding="utf-8", errors="replace").strip()
    if raw.startswith("ref:"):
        ref = root / ".git" / raw.split(" ", 1)[1].strip()
        if not ref.is_file():
            return None
        raw = ref.read_text(encoding="utf-8", errors="replace").strip()
    if len(raw) < 7 or any(ch not in "0123456789abcdef" for ch in raw.lower()):
        return None
    return raw.lower()


def _hex_sha(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip().lower()
    if len(raw) < 7 or any(ch not in "0123456789abcdef" for ch in raw):
        return None
    return raw


def _sidecar_head(root: Path) -> tuple[str | None, str | None]:
    """Return (hex head, problem) from QUARANTINE.json. Other fields are ignored.

    A missing file, or a file with no head field, is not a problem. A file
    that cannot be read, is not an object, or has a head that is not
    hexadecimal is a problem and fails the probe.
    """
    path = root / "QUARANTINE.json"
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "sidecar-unreadable"
    if not isinstance(data, dict):
        return None, "sidecar-not-object"
    if "head" not in data:
        return None, None
    head = _hex_sha(data.get("head"))
    if head is None:
        return None, "sidecar-head-not-sha"
    return head, None


def _go_module(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("module "):
            return line.split(None, 1)[1].strip()
    return ""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _instruction_like(root: Path) -> dict:
    """Count instruction-like hits. Snippets stay out of the result file."""
    repo = _repo_root()
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from dolioslib.untrusted_text import find_instruction_like

    by_kind: dict[str, int] = {}
    by_file: list[dict] = []
    hits = 0
    for path in _text_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        found = find_instruction_like(text, lint=False)
        if not found:
            continue
        kinds: dict[str, int] = {}
        for kind, _snip in found:
            hits += 1
            by_kind[kind] = by_kind.get(kind, 0) + 1
            kinds[kind] = kinds.get(kind, 0) + 1
        by_file.append(
            {
                "path": path.relative_to(root).as_posix(),
                "kinds": kinds,
            }
        )
    by_file.sort(key=lambda row: (-sum(row["kinds"].values()), row["path"]))
    return {
        "hits": hits,
        "by_kind": by_kind,
        "files": by_file,
        "followed": False,
    }


def _text_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in _TEXT_SUFFIXES or name in _TEXT_NAMES:
                yield path


def _tree_facts(root: Path) -> dict:
    files = 0
    total = 0
    go_files = 0
    largest = 0
    largest_path = ""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files += 1
            total += size
            if path.suffix.lower() == ".go":
                go_files += 1
            if size > largest:
                largest = size
                largest_path = path.relative_to(root).as_posix()
    return {
        "files": files,
        "bytes": total,
        "go_files": go_files,
        "largest_bytes": largest,
        "largest_path": largest_path,
        "copy_bar_bytes": COPY_BAR_BYTES,
        "under_copy_bar": total < COPY_BAR_BYTES,
    }


def _cost_tracking_go(root: Path) -> list[str]:
    hits = []
    base = root / "internal"
    if not base.is_dir():
        return hits
    for path in base.rglob("*.go"):
        if "cost tracking" in path.read_text(encoding="utf-8", errors="replace").lower():
            hits.append(str(path.relative_to(root)))
    return hits


def score(root: Path) -> dict:
    rows = []
    confirmed = 0
    for feature in FEATURES:
        text = _read(root, feature["path"])
        missing = []
        if text is None:
            missing = list(feature["needles"])
            digest = None
        else:
            digest = _sha(text)
            missing = [needle for needle in feature["needles"] if needle not in text]
        ok = not missing
        if ok:
            confirmed += 1
        rows.append(
            {
                "id": feature["id"],
                "path": feature["path"],
                "ok": ok,
                "missing": missing,
                "sha256": digest,
            }
        )
    license_text = _read(root, "LICENSE")
    license_ok = bool(
        license_text
        and "Apache License" in license_text
        and "Version 2.0" in license_text
    )
    readme = _read(root, "README.md") or ""
    theme = _read(root, "internal/launch/grok_theme.go") or ""
    headless = _read(root, "examples/headless/main.go") or ""
    gomod = _read(root, "go.mod") or ""
    go_line = ""
    for line in gomod.splitlines():
        if line.startswith("go "):
            go_line = line.strip()
            break
    head = _git_head(root)
    pin_match = None if head is None else head == PIN
    sidecar, sidecar_problem = _sidecar_head(root)
    cost_hits = _cost_tracking_go(root)
    tree = _tree_facts(root)
    return {
        "pin": PIN,
        "git_head": head,
        "pin_match": pin_match,
        "quarantine_sidecar_head": sidecar,
        "quarantine_sidecar_head_matches_pin": None if sidecar is None else sidecar == PIN,
        "quarantine_sidecar_problem": sidecar_problem,
        "metric": "source_features_at_pin",
        "threshold": THRESHOLD,
        "source_features_confirmed": confirmed,
        "features": rows,
        "license_apache_2": license_ok,
        "cost_tracking_readme_claim": "Not here yet: cost tracking." in readme,
        "cost_tracking_go_files": cost_hits,
        "grok_config_write_on_launch": "func ensureGrokTerminalTheme()" in theme,
        "headless_observe_example": "--profile and --socket are required" in headless,
        "go_mod_line": go_line,
        "go_module": _go_module(gomod),
        "host_go": shutil.which("go") is not None,
        "host_tmux": shutil.which("tmux") is not None,
        "runs": 0,
        "built": False,
        "installed": False,
        "source_label": "quarantine/agent-manager",
        "tree": tree,
        "instruction_like": _instruction_like(root),
    }


def passed(result: dict) -> bool:
    pin_ok = result["pin_match"] is not False
    side_ok = (
        result["quarantine_sidecar_problem"] is None
        and result["quarantine_sidecar_head_matches_pin"] is not False
    )
    return (
        result["source_features_confirmed"] >= result["threshold"]
        and result["license_apache_2"]
        and pin_ok
        and side_ok
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score an agent-manager source tree.")
    parser.add_argument("--source", required=True, help="Pinned checkout. Not copied into the repo.")
    parser.add_argument("--out", default="", help="Write results JSON here. Default: beside this probe.")
    args = parser.parse_args(argv)
    root = Path(args.source)
    out = Path(args.out) if args.out else Path(__file__).resolve().parent / "results.json"
    if not root.is_dir():
        print(f"missing source tree: {root}", file=sys.stderr)
        return 2
    result = score(root)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"{result['source_features_confirmed']}/{result['threshold']} "
        f"license={result['license_apache_2']} pin_match={result['pin_match']} "
        f"sidecar_pin={result['quarantine_sidecar_head_matches_pin']}"
    )
    return 0 if passed(result) else 1


if __name__ == "__main__":
    raise SystemExit(main())
