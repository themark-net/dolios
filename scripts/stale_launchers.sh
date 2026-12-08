#!/bin/sh
# Warn when a pre-Dolios launcher is still in the install prefix.
# Does not remove or overwrite it. The operator moves it aside.
# $prefix is the install prefix set by dolios-install.sh.

warn_stale_launchers() {
  for _stale_name in pfy deanery mentat; do
    _stale_path="$prefix/$_stale_name"
    if [ -e "$_stale_path" ] || [ -L "$_stale_path" ]; then
      printf 'warn: stale launcher %s; move it aside\n' "$_stale_path" >&2
    fi
  done
  unset _stale_name _stale_path
}
