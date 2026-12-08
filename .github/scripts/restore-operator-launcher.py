#!/usr/bin/env python3
"""Restore scripts/dolios if truncated/emptied; drop cargo/pywebview launch one-liners.

The pin is a dolios commit whose tree has scripts/dolios.
git show 4cdb82420647adde825ce66fa499435fbd41aa11:scripts/dolios | head -1
is '#!/usr/bin/env bash'. 366f46aef47281355cd1aff39f494917cbebd1ab is the first such commit.
Fetched bytes that still contain a pre-Dolios name are refused and not written.
DOLIOS_RESTORE_BYTES_FILE overrides the fetch for tests.
"""
from pathlib import Path
import hashlib
import os
import tempfile
import re
import urllib.request

PIN = "4cdb82420647adde825ce66fa499435fbd41aa11"
URL = f"https://raw.githubusercontent.com/themark-net/dolios/{PIN}/scripts/dolios"
# git blob id of scripts/dolios at PIN (git rev-parse 4cdb8242:scripts/dolios).
PIN_BLOB = "15fe7a201e05326268f6a989081a9095ef0891b2"
_LEGACY = (
    re.compile(r"pfy", re.I),
    re.compile(r"deanery", re.I),
    re.compile(r"pimply", re.I),
    re.compile(r"(?<![A-Za-z])mentat", re.I),
)
# Wording already in the pinned scripts/dolios. The previous forms are not in
# that file. If one is still present, rewrite it to the pinned wording. If
# neither form is present, exit. A missing block must not pass quietly.
DESIRED_LAUNCH = (
    '    # print native window (webkit|tk); never pywebview as product path\n'
    '    exec python3 "$ROOT/scripts/dolios-gui.py"\n'
)
OLD_LAUNCH = (
    '    echo "native window (pywebview)"\n'
    '    echo "  one-liner: cd gui/operator/src-tauri && cargo build --release"\n'
    '    exec python3 "$ROOT/scripts/dolios-gui.py"\n'
)
DESIRED_DIE = (
    '  mkdir -p "$STATE_DIR"\n'
    '  art="$STATE_DIR/gui-stopped-exit.txt"\n'
    '  printf \'STOPPED_EXIT\\nerror: scripts/dolios-gui.py missing\\n\' >"$art"\n'
    '  echo "STOPPED_EXIT: scripts/dolios-gui.py missing" >&2\n'
    '  echo "artifact: $art" >&2\n'
    '  exit 1\n'
)
OLD_DIE = '  die "native GUI missing (scripts/dolios-gui.py)"\n'
DESIRED_USAGE = (
    "Native window is the main interface. Tauri when the binary is current; "
    "else already-on-box webkit or stdlib tk (scripts/dolios-gui.py). "
    "pywebview is DOLIOS_GUI_DEV=1 only. Window always opens.\n"
)
OLD_USAGE = (
    "Native window is the main interface (Tauri if built, else pywebview / webkit / tkinter).\n",
    (
        "Native window is the main interface. Tauri binary (when built):\n"
        "  cd gui/operator/src-tauri && cargo build --release\n"
        "  \u2192 gui/operator/src-tauri/target/release/dolios-operator\n"
        "Else pywebview + WebKitGTK (scripts/dolios-gui.py). Missing pywebview: install tip, exit 2.\n"
    ),
)
DESIRED_BOARD = "  dolios board [--open]      alias of the native operator window\n"
OLD_BOARD = (
    "  dolios board [--open]      alias of the native operator window (Tauri if built, else pywebview)\n"
)
# label, previous forms, wording required in the restored launcher
NATIVE_WINDOW = (
    ("gui launch", (OLD_LAUNCH,), DESIRED_LAUNCH),
    ("missing gui", (OLD_DIE,), DESIRED_DIE),
    ("usage summary", OLD_USAGE, DESIRED_USAGE),
    ("board alias", (OLD_BOARD,), DESIRED_BOARD),
)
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


def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def fetch_bytes() -> bytes:
    """Fetch the pinned scripts/dolios and check it is exactly the pinned blob.

    The test hook DOLIOS_RESTORE_BYTES_FILE only works when DOLIOS_RESTORE_TEST=1,
    so a stray environment variable in production cannot swap the source.
    """
    override = os.environ.get("DOLIOS_RESTORE_BYTES_FILE")
    if override and os.environ.get("DOLIOS_RESTORE_TEST") != "1":
        raise SystemExit(
            "DOLIOS_RESTORE_BYTES_FILE is a test hook and needs DOLIOS_RESTORE_TEST=1; scripts/dolios left unchanged"
        )
    try:
        if override:
            data = Path(override).read_bytes()
        else:
            data = urllib.request.urlopen(URL, timeout=30).read()
    except Exception as exc:  # network, HTTP, or missing override file
        raise SystemExit(
            "cannot fetch scripts/dolios from %s: %s; scripts/dolios left unchanged" % (PIN, exc)
        )
    got = git_blob_id(data)
    # Only the network fetch is pinned by hash. The test hook feeds synthetic
    # payloads on purpose, and it already needs DOLIOS_RESTORE_TEST=1.
    if not override and got != PIN_BLOB:
        raise SystemExit(
            "fetched scripts/dolios does not match the pinned blob %s (got %s); scripts/dolios left unchanged"
            % (PIN_BLOB, got)
        )
    return data


def write_atomic(p: Path, text: str) -> None:
    """Write via a temp file in the same dir, fsync it, and rename, keeping the old mode.

    On any failure the old file stays as it was and no temp file is left.
    An unwritable directory gives a one-line error, not a traceback.
    """
    mode = (p.stat().st_mode & 0o777) if p.exists() else 0o755
    try:
        fd, tmp = tempfile.mkstemp(prefix=".dolios-restore.", dir=str(p.parent))
    except OSError as exc:
        raise SystemExit("cannot write %s: %s; file left unchanged" % (p, exc.strerror or exc))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
        dfd = os.open(str(p.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def broken(text: str) -> bool:
    if "print_live_models" not in text:
        return True
    if 'main "$@"' not in text:
        return True
    if "cmd_status()" not in text:
        return True
    return False


def align_native_window(text: str) -> str:
    """Require each native-window block, rewriting a previous form when present."""
    missing = []
    for label, previous, current in NATIVE_WINDOW:
        if current in text:
            continue
        rewritten = False
        for old in previous:
            if old in text:
                text = text.replace(old, current, 1)
                print("rewrote native-window block:", label)
                rewritten = True
                break
        if not rewritten:
            missing.append(label)
    if missing:
        raise SystemExit(
            "scripts/dolios: neither the previous native-window wording nor the dolios wording was found for: "
            + ", ".join(missing)
        )
    return text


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
    write_atomic(p, t)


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
        restored = align_native_window(restored)
        if broken(restored):
            raise SystemExit(
                "fetched scripts/dolios is truncated or broken; scripts/dolios left unchanged"
            )
        write_atomic(p, restored)
        t = restored
    else:
        updated = align_native_window(t)
        if updated != t:
            write_atomic(p, updated)
            t = updated
    if broken(p.read_text(encoding="utf-8")):
        raise SystemExit("scripts/dolios still truncated after restore")
    print("scripts/dolios bytes", p.stat().st_size)
    patch_gui()


if __name__ == "__main__":
    main()
