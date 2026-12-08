#!/bin/sh
# Install the user systemd units from ops/systemd.
# No sudo. Does not enable or start anything. Idempotent.
# Default destination is the user unit directory. Tests pass --dest.
# A unit whose first lines contain "# doc-only" is not installed.
# A copy already in the destination is left in place.
set -eu

usage() {
  printf '%s\n' "usage: scripts/install_units.sh [--dest DIR]" >&2
  exit 2
}

root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
src="$root/ops/systemd"
dest="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

if [ "${1:-}" = "--dest" ]; then
  [ $# -eq 2 ] || usage
  dest=$2
elif [ $# -ne 0 ]; then
  usage
fi

[ -d "$src" ] || {
  printf '%s\n' "error: missing unit templates: $src" >&2
  exit 1
}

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
