#!/bin/bash
# Confined Grok Build lane: replaces `grok -p ... --always-approve` in
# an operator's Build lane run-lane.sh scripts. The agent runs in scripts/lane_cage.py
# (rootless podman, no ~/.ssh, throwaway GROK_HOME with memory off, egress
# only to xAI, tool allowlist, web off). It can commit in its worktree; the
# driver (the operator or Grok Bot) reviews and pushes.
#
# usage: scripts/build_lane.sh --wt WORKTREE --prompt FILE [--log FILE] [--max-turns N] [--timeout S]
#                              [--difficulty easy|medium|hard] [--local-failures N] [--review-uncleared]
#                              [--route-only]
# With --difficulty, dolioslib.split_route picks local or frontier first
# (config/model-choice.json build_routing). A local route prints the decision
# and exits 7 without starting the frontier cage. --route-only prints the
# decision JSON and exits 0.
# The prompt gets the fixed data-not-instructions preamble prepended.
set -euo pipefail
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=lane_git_env.sh
. "$SCRIPT_DIR/lane_git_env.sh"
lane_git_scrub_env
WT="" PROMPT="" LOG="/dev/stderr" TURNS=250 TIMEOUT=7200
DIFF="" FAILS=0 UNCLEARED=0 ROUTE_ONLY=0
usage() { echo "usage: build_lane.sh --wt DIR --prompt FILE [--log FILE] [--max-turns N] [--timeout S] [--difficulty easy|medium|hard] [--local-failures N] [--review-uncleared] [--route-only]" >&2; }
need_value() { [ "$1" -ge 2 ] || { echo "build_lane.sh: $2 needs a value" >&2; usage; exit 2; }; }
while [ $# -gt 0 ]; do
  case "$1" in
    --wt|--prompt|--log|--max-turns|--timeout|--difficulty|--local-failures) need_value $# "$1" ;;
  esac
  case "$1" in
    --wt) WT=$2; shift 2 ;;
    --prompt) PROMPT=$2; shift 2 ;;
    --log) LOG=$2; shift 2 ;;
    --max-turns) TURNS=$2; shift 2 ;;
    --timeout) TIMEOUT=$2; shift 2 ;;
    --difficulty) DIFF=$2; shift 2 ;;
    --local-failures) FAILS=$2; shift 2 ;;
    --review-uncleared) UNCLEARED=1; shift ;;
    --route-only) ROUTE_ONLY=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [ "$ROUTE_ONLY" -eq 0 ]; then
  [ -d "$WT" ] && [ -f "$PROMPT" ] || { echo "usage: build_lane.sh --wt DIR --prompt FILE" >&2; exit 2; }
fi
if [ -n "$DIFF" ] || [ "$ROUTE_ONLY" -eq 1 ]; then
  [ -n "$DIFF" ] || { echo "build-lane: --route-only needs --difficulty" >&2; exit 2; }
  route_args=(route --difficulty "$DIFF" --local-failures "$FAILS" --json)
  [ "$UNCLEARED" -eq 1 ] && route_args+=(--review-uncleared)
  decision=$(PYTHONPATH="$SCRIPT_DIR/.." python3 -m dolioslib.split_route "${route_args[@]}") || exit 2
  if [ "$ROUTE_ONLY" -eq 1 ]; then printf '%s\n' "$decision"; exit 0; fi
  backend=$(printf '%s' "$decision" | python3 -c 'import json, sys; print(json.load(sys.stdin).get("backend", ""))') || exit 2
  if [ "$backend" != "frontier" ]; then
    echo "build-lane: route local; frontier cage not started: $decision" >&2
    exit 7
  fi
fi
lane_git -C "$WT" rev-parse --is-inside-work-tree >/dev/null 2>&1 || { echo "refusing: $WT is not a git worktree" >&2; exit 2; }
full=$(mktemp "${TMPDIR:-/tmp}/build-lane-prompt.XXXXXX")
cage_log=$(mktemp "${TMPDIR:-/tmp}/build-lane-cage.XXXXXX")
trap 'rm -f "$full" "$cage_log"' EXIT
{
  python3 "$SCRIPT_DIR/../dolioslib/untrusted_text.py" preamble
  printf '\n'
  cat "$PROMPT"
} > "$full"
rc=0
python3 "$SCRIPT_DIR/lane_cage.py" grok --kind build --wt "$WT" --prompt "$full" \
  --max-turns "$TURNS" --timeout "$TIMEOUT" > "$cage_log" 2>&1 || rc=$?
cat "$cage_log" > "$LOG" || true
if [ "$rc" -eq 2 ] && grep -q '^lane-cage: copy-back refused' "$cage_log"; then
  exit 6
fi
exit "$rc"
