#!/usr/bin/env bash
# Re-run pasta-dependent unittest modules from pregate's eval-structural check.
#
# Ubuntu's AppArmor profile for /usr/bin/pasta execs its command unconfined.
# A caller with NoNewPrivs=1 is denied that exec, pasta exits 1, and the
# loopback tests skip. DOLIOS_SANDBOX_MUST_RUN=1 turns that skip into a
# failure, so it is set only inside a process where pasta can exec.
#
# A transient user unit (systemd-run --user --pipe --collect) starts with
# NoNewPrivs=0. Its environment is the user manager's, not this process's,
# so the scratch variables are passed with --setenv. Nothing is written
# under ~/.config/systemd and no unit is enabled.
#
# Fail: this process has NoNewPrivs=1 and the user bus is down. Recover:
# run the modules here without forcing MUST_RUN. They skip with a reason
# and this script does not fail the check for the missing bus.
# Fail: pasta still cannot exec inside the unit. Recover: none. MUST_RUN=1
# makes the loopback tests fail and this script exits with that status.
#
# PREGATE_FORCE_NNP=0|1 overrides /proc/self/status. Tests only.
# The bus probe runs `true`, so a test stub can tell it from the real run.
set -euo pipefail

if [[ $# -eq 0 ]]; then
  echo "no pasta-dependent modules in the selection"
  exit 0
fi

nnp=0
if [[ "${PREGATE_FORCE_NNP:-}" == "0" || "${PREGATE_FORCE_NNP:-}" == "1" ]]; then
  nnp="${PREGATE_FORCE_NNP}"
else
  nnp="$(awk '/^NoNewPrivs:/ { print $2; exit }' /proc/self/status 2>/dev/null || true)"
fi
if [[ "$nnp" != "1" ]]; then
  nnp=0
fi

run_unittest() {
  local rc
  set +e
  python3 -m unittest -v "$@"
  rc=$?
  set -e
  return "$rc"
}

if [[ "$nnp" == "0" ]]; then
  echo "pasta re-run: direct (caller has no_new_privs=0)"
  run_unittest "$@" || exit $?
  exit 0
fi

if timeout 30 systemd-run --user --pipe --wait --quiet -- true; then
  echo "pasta re-run: via systemd-run --user (caller has no_new_privs=1); DOLIOS_SANDBOX_MUST_RUN=1"
  wd="$(pwd)"
  args=(
    systemd-run
    --user
    --pipe
    --wait
    --quiet
    --collect
    --working-directory="$wd"
    --setenv=DOLIOS_SANDBOX_MUST_RUN=1
    --setenv=PYTHONDONTWRITEBYTECODE=1
    # A hide switch in the user manager would make pasta_path() return None
    # and MUST_RUN would fail the loopback tests for the wrong reason.
    --setenv=DOLIOS_TEST_HIDE_SANDBOX=
  )
  if [[ -n "${TMPDIR:-}" && -z "${TMP:-}" ]]; then
    args+=("--setenv=TMP=${TMPDIR}")
  fi
  for key in TMPDIR TMP APPORT_REPORT_DIR DOLIOS_STATE_DIR PATH HOME USER LOGNAME \
    LANG LC_ALL LC_CTYPE PYTHONPATH \
    XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_RUNTIME_DIR; do
    val="${!key-}"
    if [[ -n "$val" ]]; then
      args+=("--setenv=${key}=${val}")
    fi
  done
  args+=(-- python3 -m unittest -v "$@")
  exec "${args[@]}"
fi

echo "pasta re-run: systemd-run --user unavailable; keeping skip-with-reason behavior"
run_unittest "$@" || exit $?
exit 0
