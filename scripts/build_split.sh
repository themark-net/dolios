#!/bin/bash
# Difficulty-aware build entry point (themark-net/dolios#3).
#
# usage: scripts/build_split.sh --wt WORKTREE --prompt FILE [build_lane.sh options]
#                               [--local-build-arg ARG]...
#
# Runs scripts/build_lane.sh with the given arguments. When the route is local,
# build_lane.sh exits 7 without starting the frontier cage; this script then
# runs the local build arm (scripts/dolios_build_local.py --repo WT
# --prompt-file FILE, plus any --local-build-arg values) and exits with its
# status. Any other build_lane.sh exit status is returned unchanged.
# DOLIOS_SPLIT_LOCAL_BUILD overrides the local build command (tests).
set -uo pipefail
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
WT="" PROMPT=""
lane_args=()
local_args=()
need_value() { [ "$1" -ge 2 ] || { echo "build_split.sh: $2 needs a value" >&2; exit 2; }; }
while [ $# -gt 0 ]; do
  case "$1" in
    --wt|--prompt|--local-build-arg) need_value $# "$1" ;;
  esac
  case "$1" in
    --wt) WT=$2; lane_args+=("$1" "$2"); shift 2 ;;
    --prompt) PROMPT=$2; lane_args+=("$1" "$2"); shift 2 ;;
    --local-build-arg) local_args+=("$2"); shift 2 ;;
    *) lane_args+=("$1"); shift ;;
  esac
done
rc=0
bash "$SCRIPT_DIR/build_lane.sh" "${lane_args[@]}" || rc=$?
if [ "$rc" -ne 7 ]; then
  exit "$rc"
fi
[ -n "$WT" ] && [ -n "$PROMPT" ] || { echo "build_split.sh: local route needs --wt and --prompt" >&2; exit 2; }
echo "build-split: route local (exit 7); running the local build arm" >&2
if [ -n "${DOLIOS_SPLIT_LOCAL_BUILD:-}" ]; then
  "$DOLIOS_SPLIT_LOCAL_BUILD" --repo "$WT" --prompt-file "$PROMPT" "${local_args[@]}"
else
  python3 "$SCRIPT_DIR/dolios_build_local.py" --repo "$WT" --prompt-file "$PROMPT" "${local_args[@]}"
fi
exit $?
