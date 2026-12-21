#!/bin/bash
# Run a command in a detached worktree at origin/main, or at DOLIOS_LOOP_REF when set.
# Usage: scripts/loop_worktree.sh [--wt DIR] -- <command...>
# DIR defaults to ${DOLIOS_LOOP_WT:-$DOLIOS_TMP/loop/wt}.
# The repo defaults to ${DOLIOS_LOOP_REPO:-$DOLIOS_ROOT}.
# Only fetch and worktree add touch that repo. Its working tree is left alone.
# A busy lock on DIR/../loop-worktree.lock exits 75 and does not run the command.
set -euo pipefail

# Generic path defaults (no private checkout layout).
# A copy under the user runtime dir (/run/user/<uid>, or $XDG_RUNTIME_DIR) must not
# take dirname/.. as the root: that is /run/user, and DOLIOS_TMP is not writable there.
_script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
_runtime_copy=0
case "$_script_dir" in
  /run/user|/run/user/*|*/run/user|*/run/user/*) _runtime_copy=1 ;;
esac
if [ "$_runtime_copy" -eq 0 ] && [ -n "${XDG_RUNTIME_DIR:-}" ]; then
  _runtime_dir=${XDG_RUNTIME_DIR%/}
  case "$_script_dir" in
    "$_runtime_dir"|"$_runtime_dir"/*) _runtime_copy=1 ;;
  esac
fi
if [ "$_runtime_copy" -eq 1 ]; then
  : "${DOLIOS_ROOT:=${XDG_CACHE_HOME:-$HOME/.cache}/dolios}"
  : "${DOLIOS_TMP:=${DOLIOS_ROOT}/tmp}"
else
  : "${DOLIOS_ROOT:=$(CDPATH= cd -- "$_script_dir/.." && pwd)}"
  : "${DOLIOS_TMP:=${DOLIOS_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || printf %s "${XDG_CACHE_HOME:-${HOME}/.cache}/dolios")}/tmp}"
fi

export GIT_TERMINAL_PROMPT=0

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=lane_git_env.sh
. "$SCRIPT_DIR/lane_git_env.sh"
lane_git_scrub_env

WT="${DOLIOS_LOOP_WT:-$DOLIOS_TMP/loop/wt}"
REPO="${DOLIOS_LOOP_REPO:-$DOLIOS_ROOT}"
# DOLIOS_LOOP_REF pins the loop to a reviewed commit instead of origin/main.
# It must be a full 40-hex SHA or a tag named loop-reviewed-*, and it must
# already be on origin/main. Unset keeps the old behavior (origin/main).
LOOP_REF="${DOLIOS_LOOP_REF:-}"

usage() {
  echo "usage: scripts/loop_worktree.sh [--wt DIR] -- <command...>" >&2
  exit 2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --wt)
      [[ $# -ge 2 ]] || usage
      WT=$2
      shift 2
      ;;
    --)
      shift
      break
      ;;
    *)
      echo "unknown argument: $1" >&2
      usage
      ;;
  esac
done

[[ $# -ge 1 ]] || usage

if [[ ! -d "$REPO" ]]; then
  echo "refusing: repo is not a directory: $REPO" >&2
  exit 2
fi

REPO_ABS=$(realpath -m "$REPO")
WT_ABS=$(realpath -m "$WT")

if [[ "$WT_ABS" == "$REPO_ABS" ]]; then
  echo "refusing: worktree dir is the repo top-level: $WT_ABS" >&2
  exit 2
fi

parent=$(dirname "$WT_ABS")
mkdir -p "$parent"
lock="$parent/loop-worktree.lock"
exec 9>>"$lock"
if ! flock -n 9; then
  echo "loop worktree lock is busy: $lock" >&2
  exit 75
fi

is_our_worktree() {
  local top common repo_common
  top=$(lane_git -C "$WT_ABS" rev-parse --path-format=absolute --show-toplevel 2>/dev/null) || return 1
  [[ "$top" == "$WT_ABS" ]] || return 1
  common=$(lane_git -C "$WT_ABS" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 1
  repo_common=$(lane_git -C "$REPO_ABS" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 1
  [[ "$common" == "$repo_common" ]]
}

if [[ -e "$WT_ABS" ]]; then
  if ! is_our_worktree; then
    echo "refusing: $WT_ABS is not a worktree of $REPO_ABS" >&2
    exit 2
  fi
else
  git -C "$REPO_ABS" fetch -q origin
  git -C "$REPO_ABS" worktree add --detach "$WT_ABS" origin/main
fi

git -C "$WT_ABS" fetch -q --tags origin
target=origin/main
if [[ -n "$LOOP_REF" ]]; then
  if [[ ! "$LOOP_REF" =~ ^[0-9a-f]{40}$ && ! "$LOOP_REF" =~ ^loop-reviewed-[A-Za-z0-9._-]+$ ]]; then
    echo "refusing: DOLIOS_LOOP_REF must be a full commit SHA or a loop-reviewed-* tag: $LOOP_REF" >&2
    exit 2
  fi
  pinned=$(git -C "$WT_ABS" rev-parse --verify -q "${LOOP_REF}^{commit}") || {
    echo "refusing: DOLIOS_LOOP_REF not found: $LOOP_REF" >&2
    exit 2
  }
  if ! git -C "$WT_ABS" merge-base --is-ancestor "$pinned" origin/main; then
    echo "refusing: DOLIOS_LOOP_REF $LOOP_REF is not on origin/main (not reviewed)" >&2
    exit 2
  fi
  target=$pinned
  echo "loop pinned to $pinned ($LOOP_REF)" >&2
fi
# Stopgap for FU4/T7 (mixed helpers mid-lane): integrate lanes are detached
# units running $WT/scripts/*; a reset under them swaps helpers mid-run.
# While any active dolios-lane-integrate-* unit has this worktree as its
# working directory, leave the tree as it is for this tick. A systemctl
# that cannot answer keeps the old behavior (reset).
# The hold has a time limit: DOLIOS_LOOP_HOLD_MAX_SEC (default 21600, 6
# hours; a non-negative integer, anything else falls back to the default).
# If the holding unit has been active longer than the limit, the reset is
# still held (resetting under a live lane is the FU4 bug) but an ALERT is
# printed to stderr so an operator notices the stuck lane.
HOLD_MAX_SEC=21600
if [[ "${DOLIOS_LOOP_HOLD_MAX_SEC:-}" =~ ^[0-9]+$ ]]; then
  HOLD_MAX_SEC=$DOLIOS_LOOP_HOLD_MAX_SEC
fi
lane_units_on_wt() {
  local sc="${DOLIOS_SYSTEMCTL:-systemctl}" units u wd
  units=$("$sc" --user list-units --type=service --state=active,activating,deactivating \
    --no-legend --plain 'dolios-lane-integrate-*' 2>/dev/null | awk '{print $1}') || return 1
  for u in $units; do
    wd=$("$sc" --user show -p WorkingDirectory --value "$u" 2>/dev/null) || continue
    [[ -n "$wd" && "$(realpath -m -- "$wd")" == "$WT_ABS" ]] && { echo "$u"; return 0; }
  done
  return 1
}
if held_by=$(lane_units_on_wt); then
  echo "loop worktree reset held: $held_by is active on $WT_ABS" >&2
  # Age of the holding unit, from its monotonic start time vs /proc/uptime.
  # Unknown age (empty/zero/non-numeric timestamp, unreadable uptime, or a
  # failing systemctl) keeps the plain hold with no ALERT.
  _sc="${DOLIOS_SYSTEMCTL:-systemctl}"
  _started_us=$("$_sc" --user show -p ActiveEnterTimestampMonotonic --value "$held_by" 2>/dev/null) || _started_us=""
  _uptime_sec=$(awk '{print $1}' /proc/uptime 2>/dev/null) || _uptime_sec=""
  _age=""
  if [[ "$_started_us" =~ ^[0-9]+$ && "$_started_us" != "0" && "$_uptime_sec" =~ ^[0-9]+(\.[0-9]*)?$ || "$_uptime_sec" =~ ^\.[0-9]+$ ]]; then
    _age=$(awk -v s="$_started_us" -v u="$_uptime_sec" 'BEGIN { a = int(u - s / 1000000); if (a < 0) a = 0; print a }' 2>/dev/null) || _age=""
  fi
  if [[ "$_age" =~ ^[0-9]+$ ]] && (( _age > HOLD_MAX_SEC )); then
    echo "ALERT loop worktree reset held too long: $held_by active ${_age}s limit ${HOLD_MAX_SEC}s" >&2
  fi
  unset _sc _started_us _uptime_sec _age
else
  git -C "$WT_ABS" reset -q --hard "$target"
  git -C "$WT_ABS" clean -qfdx -e tmp/
fi

cd "$WT_ABS"
"$@"
