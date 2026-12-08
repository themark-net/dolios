#!/bin/bash
# Install the user systemd units from ops/systemd.
# No sudo. Does not enable or start anything. Idempotent.
# Default destination is the user unit directory. Tests pass --dest.
# A unit whose first lines contain "# doc-only" is not installed.
# A copy already in the destination is left in place.
set -eu

usage() {
  printf '%s\n' "usage: scripts/install_units.sh [--dest DIR] [--disable-legacy]" >&2
  exit 2
}

root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
src="$root/ops/systemd"
dest="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
disable_legacy=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dest)
      [ $# -ge 2 ] || usage
      dest=$2
      shift 2
      ;;
    --disable-legacy)
      disable_legacy=1
      shift
      ;;
    *)
      usage
      ;;
  esac
done

[ -d "$src" ] || {
  printf '%s\n' "error: missing unit templates: $src" >&2
  exit 1
}

# shellcheck source=legacy_user_units.sh
. "$root/scripts/legacy_user_units.sh"

if legacy_systemctl_missing; then
  printf '%s\n' "note: systemctl not found; skipping legacy unit check" >&2
else
  hot=$(legacy_hot_units all || true)
  if printf '%s\n' "$hot" | grep -qx "$LEGACY_PROBE_ERROR"; then
    printf '%s\n' "error: cannot tell whether legacy user units are enabled (systemctl --user failed or gave an unknown state); refusing" >&2
    printf '%s\n' "fix: make systemctl --user work for this user, then re-run" >&2
    exit 1
  fi
  if [ -n "$hot" ]; then
    if [ "$disable_legacy" -eq 1 ]; then
      # shellcheck disable=SC2086
      "$(legacy_systemctl_bin)" --user disable --now $hot
    else
      printf '%s\n' "error: legacy user units are still enabled or active:" >&2
      printf '%s\n' "$hot" | while IFS= read -r unit; do
        [ -n "$unit" ] || continue
        printf '  %s\n' "$unit" >&2
      done
      printf '%s\n' "fix: re-run with --disable-legacy" >&2
      exit 1
    fi
  fi
fi

mkdir -p "$dest"
found=0
for unit in "$src"/*; do
  [ -f "$unit" ] || continue
  found=1
  base=$(basename "$unit")
  if head -n 20 "$unit" | grep -q '^# doc-only'; then
    printf 'skipped %s (doc-only)\n' "$base"
    continue
  fi
  out="$dest/$base"
  if [ -f "$out" ] && cmp -s "$unit" "$out"; then
    printf 'unchanged %s\n' "$out"
  else
    cp "$unit" "$out"
    printf 'wrote %s\n' "$out"
  fi
done

[ "$found" -eq 1 ] || {
  printf '%s\n' "error: no unit templates in $src" >&2
  exit 1
}
