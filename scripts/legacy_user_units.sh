# shellcheck shell=sh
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

# Printed as a hot line when systemctl exists but cannot answer.
# Callers treat any output as "hold / refuse", so an unreadable state fails closed.
LEGACY_PROBE_ERROR='legacy-probe-error'

# Classify one "systemctl --user is-enabled|is-active UNIT" answer.
# $1 = enabled|active, $2 = stdout (first line). Prints: hot | cold | error
legacy_classify() {
  case "$1:$2" in
    enabled:enabled|enabled:enabled-runtime|enabled:linked|enabled:linked-runtime|enabled:alias)
      printf 'hot\n' ;;
    enabled:disabled|enabled:static|enabled:indirect|enabled:masked|enabled:masked-runtime|enabled:generated|enabled:transient|enabled:not-found)
      printf 'cold\n' ;;
    active:active|active:activating|active:reloading|active:refreshing)
      printf 'hot\n' ;;
    active:inactive|active:failed|active:deactivating|active:maintenance)
      printf 'cold\n' ;;
    *)
      printf 'error\n' ;;
  esac
}

legacy_probe() {
  # $1 bin, $2 enabled|active, $3 unit
  # Kept: alone this "|| true" is an equivalent mutant, but with the caller-side ones removed dash fails open (tests/test_legacy_probe_dash_fail_closed.py).
  _out=$("$1" --user "is-$2" "$3" 2>/dev/null || true)
  _out=$(printf '%s\n' "$_out" | head -n 1)
  legacy_classify "$2" "$_out"
}

# Print legacy units that are enabled or active (including enabled-runtime,
# linked, activating), one name per line. If systemctl exists but errors or
# answers with an unknown state, also prints LEGACY_PROBE_ERROR and returns 2.
# $1 = timers (timers only) or all (timers, services, and old-prefixed units).
legacy_hot_units() {
  kind=${1:-all}
  (
    bin=$(legacy_systemctl_bin || true)
    names="catalog-loop.timer catalog-counts.timer"
    if [ "$kind" != "timers" ]; then
      names="$names catalog-loop.service catalog-counts.service"
    fi
    if ! list=$("$bin" --user list-unit-files --no-legend 2>/dev/null); then
      if ! list=$("$bin" --user list-unit-files 2>/dev/null); then
        printf '%s\n' "$LEGACY_PROBE_ERROR"
        exit 2
      fi
    fi
    NL='
'
    IFS=$NL
    for line in $list; do
      [ -n "$line" ] || continue
      name=$(printf '%s\n' "$line" | awk '{print $1; exit}')
      [ -n "$name" ] || continue
      case "$name" in
        pfy-*.timer|deanery-*.timer|mentat-*.timer) ;;
        pfy-*.service|deanery-*.service|mentat-*.service)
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
    err=0
    for unit in $names; do
      e=$(legacy_probe "$bin" enabled "$unit" || true)
      a=$(legacy_probe "$bin" active "$unit" || true)
      if [ "$e" = "hot" ] || [ "$a" = "hot" ]; then
        printf '%s\n' "$unit"
      elif [ "$e" = "error" ] || [ "$a" = "error" ]; then
        err=1
      fi
    done
    if [ "$err" -eq 1 ]; then
      printf '%s\n' "$LEGACY_PROBE_ERROR"
      exit 2
    fi
  )
}
