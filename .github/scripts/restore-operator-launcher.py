#!/usr/bin/env python3
"""Restore scripts/dolios if truncated/emptied; drop cargo/pywebview launch one-liners.

The pin is a dolios commit whose tree has scripts/dolios.
git show 4cdb82420647adde825ce66fa499435fbd41aa11:scripts/dolios | head -1
is '#!/usr/bin/env bash'. 366f46aef47281355cd1aff39f494917cbebd1ab is the first such commit.
Fetched bytes that still contain a pre-Dolios name are refused and not written.
DOLIOS_RESTORE_BYTES_FILE overrides the fetch for tests.
"""
from pathlib import Path
import os
import re
import urllib.request

PIN = "4cdb82420647adde825ce66fa499435fbd41aa11"
URL = f"https://raw.githubusercontent.com/themark-net/dolios/{PIN}/scripts/dolios"
_LEGACY = (
    re.compile(r"pfy", re.I),
    re.compile(r"deanery", re.I),
    re.compile(r"pimply", re.I),
    re.compile(r"(?<![A-Za-z])mentat", re.I),
)
OLD_LAUNCH = (
    '    echo "native window (pywebview)"\n'
    '    echo "  one-liner: cd gui/operator/src-tauri && cargo build --release"\n'
    '    exec python3 "$ROOT/scripts/dolios-gui.py"\n'
)
NEW_LAUNCH = (
    '    # dolios-gui.py prints native window (webkit|tk); never a cargo/pip/apt one-liner\n'
    '    exec python3 "$ROOT/scripts/dolios-gui.py"\n'
)
OLD_DIE = '  die "native GUI missing (scripts/dolios-gui.py)"\n'
NEW_DIE = (
    '  mkdir -p "$STATE_DIR"\n'
    '  art="$STATE_DIR/gui-stopped-exit.txt"\n'
    '  printf \'STOPPED_EXIT\\nerror: scripts/dolios-gui.py missing\\n\' >"$art"\n'
    '  echo "STOPPED_EXIT: scripts/dolios-gui.py missing" >&2\n'
    '  echo "artifact: $art" >&2\n'
    '  exit 1\n'
)
REPLACES = [
    (
        "Native window is the main interface (Tauri if built, else pywebview / webkit / tkinter).\n",
        "Native window is the main interface. Tauri if dolios-operator exists; else webkit or stdlib tk.\n",
    ),
    (
        "Native window is the main interface. Tauri binary (when built):\n"
        "  cd gui/operator/src-tauri && cargo build --release\n"
        "  \u2192 gui/operator/src-tauri/target/release/dolios-operator\n"
        "Else pywebview + WebKitGTK (scripts/dolios-gui.py). Missing pywebview: install tip, exit 2.\n",
        "Native window is the main interface. Tauri when\n"
        "  gui/operator/src-tauri/target/{release,debug}/dolios-operator exists.\n"
        "Else already-on-box webkit or stdlib tk (scripts/dolios-gui.py). Window always opens.\n",
    ),
    (
        "  dolios board [--open]      alias of the native operator window (Tauri if built, else pywebview)\n",
        "  dolios board [--open]      alias of the native operator window (Tauri / webkit / tk)\n",
    ),
]
STOPPED_FN = (
    "def stopped_exit(error):\n"
    "    state = Path(os.environ.get(\"DOLIOS_STATE_DIR\", str(Path.home() / \".dolios\")))\n"
    "    state.mkdir(parents=True, exist_ok=True)\n"
    "    artifact = state / \"gui-stopped-exit.txt\"\n"
    "    artifact.write_text(f\"STOPPED_EXIT\\nerror: {error}\\n\", encoding=\"utf-8\")\n"
    "    print(f\"STOPPED_EXIT: {error}\", file=sys.stderr)\n"
    "    print(f\"artifact: {artifact}\", file=sys.stderr)\n"
    "    return 1\n\n"
)


def legacy_hit(text: str) -> str | None:
    for pattern in _LEGACY:
        found = pattern.search(text)
        if found:
            return found.group(0)
    return None


def fetch_bytes() -> bytes:
    override = os.environ.get("DOLIOS_RESTORE_BYTES_FILE")
    if override:
        return Path(override).read_bytes()
    return urllib.request.urlopen(URL, timeout=30).read()


def broken(text: str) -> bool:
    if "print_live_models" not in text:
        return True
    if 'main "$@"' not in text:
        return True
    if "cmd_status()" not in text:
        return True
    return False


def patch_gui() -> None:
    p = Path("scripts/dolios-gui.py")
    if not p.exists():
        return
    t = p.read_text(encoding="utf-8")
    if "def stopped_exit" not in t:
        needle = "def load_board():"
        if needle in t:
            t = t.replace(needle, STOPPED_FN + needle, 1)
            print("inserted stopped_exit in dolios-gui.py")
    t = t.replace(
        'print(f"error: native window could not open: {e}", file=sys.stderr); return 1',
        "return stopped_exit(str(e))",
        1,
    )
    t = t.replace(
        'print("error: native window could not open", file=sys.stderr); return 1',
        'return stopped_exit("no already-on-box toolkit opened a native window")',
        1,
    )
    # spec print is native window (tk), never tkinter
    t = t.replace('print("native window (tkinter)", flush=True)', 'print("native window (tk)", flush=True)')
    p.write_text(t, encoding="utf-8")


def main() -> None:
    p = Path("scripts/dolios")
    t = p.read_text(encoding="utf-8") if p.exists() else ""
    if not p.exists() or broken(t):
        print("scripts/dolios truncated/broken — restoring from", PIN)
        data = fetch_bytes()
        restored = data.decode("utf-8", "replace")
        hit = legacy_hit(restored)
        if hit:
            raise SystemExit(
                "refusing to restore scripts/dolios: fetched bytes contain a legacy name (%s)" % hit
            )
        p.write_bytes(data)
        t = restored
    if OLD_LAUNCH in t:
        t = t.replace(OLD_LAUNCH, NEW_LAUNCH, 1)
        print("dropped cargo/pywebview launch one-liners")
    if OLD_DIE in t:
        t = t.replace(OLD_DIE, NEW_DIE, 1)
        print("STOPPED_EXIT when dolios-gui.py missing")
    for old, new in REPLACES:
        if old in t:
            t = t.replace(old, new, 1)
            print("replaced usage block")
    p.write_text(t, encoding="utf-8")
    if broken(p.read_text(encoding="utf-8")):
        raise SystemExit("scripts/dolios still truncated after restore")
    print("scripts/dolios bytes", p.stat().st_size)
    patch_gui()


if __name__ == "__main__":
    main()
