#!/bin/sh
# Pre-Dolios user units that would launch the same catalog lanes as the new timers.
# Sourced by install_units.sh and catalog_loop.sh.
# DOLIOS_SYSTEMCTL overrides the systemctl binary so tests can stub it.
# A missing binary is not an error: legacy_systemctl_missing returns 0.

legacy_systemctl_bin() {
  if [ -n "${DOLIOS_SYSTEMCTL:-}" ]; then
    printf '%s\n' "$DOLIOS_SYSTEMCTL"
  else
    printf '%s\n' systemctl
  fi
}

legacy_systemctl_missing() {
  if [ -n "${DOLIOS_SYSTEMCTL:-}" ]; then
    if [ -x "$DOLIOS_SYSTEMCTL" ]; then
      return 1
    fi
    return 0
  fi
  if command -v systemctl >/dev/null 2>&1; then
    return 1
  fi
  return 0
}

# Print legacy units that are enabled or active, one name per line.
# $1 = timers (timers only) or all (timers, services, and pfy-*.service / pfy-*.timer).
legacy_hot_units() {
  kind=${1:-all}
  (
    bin=$(legacy_systemctl_bin)
    names="catalog-loop.timer catalog-counts.timer"
    if [ "$kind" != "timers" ]; then
      names="$names catalog-loop.service catalog-counts.service"
    fi
    list=$("$bin" --user list-unit-files 2>/dev/null || true)
    IFS='
'
    for line in $list; do
      [ -n "$line" ] || continue
      name=$(printf '%s\n' "$line" | awk '{print $1; exit}')
      [ -n "$name" ] || continue
      case "$name" in
        pfy-*.timer) ;;
        pfy-*.service)
          if [ "$kind" = "timers" ]; then
            continue
          fi
          ;;
        *)
          continue
          ;;
      esac
      case " $names " in
        *" $name "*) ;;
        *) names="$names $name" ;;
      esac
    done
    unset IFS
    for unit in $names; do
      enabled=$("$bin" --user is-enabled "$unit" 2>/dev/null || true)
      active=$("$bin" --user is-active "$unit" 2>/dev/null || true)
      if [ "$enabled" = "enabled" ] || [ "$active" = "active" ]; then
        printf '%s\n' "$unit"
      fi
    done
  )
}
