#!/bin/bash
# Guarded single-turn local review (themark-net/dolios#3).
#
# usage: scripts/local_review.sh --prompt-file FILE [--model ID] [--grok BIN] [--timeout S]
#
# Runs one local review through the grok CLI with the dolioslib.split_route
# guards: a throwaway GROK_HOME holding only the model definitions (no MCP
# servers unless local_review_guard.disable_mcp is false), MCP compat scans
# off, --max-turns 1, and max_completion_tokens capped at <= 1500. The temp
# home is removed when the review exits. Prints the review output and exits
# with the grok exit status.
set -uo pipefail
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROMPT=""
extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    --prompt-file|--model|--grok|--timeout)
      [ $# -ge 2 ] || { echo "local_review.sh: $1 needs a value" >&2; exit 2; } ;;
  esac
  case "$1" in
    --prompt-file) PROMPT=$2; shift 2 ;;
    --model|--grok|--timeout) extra+=("$1" "$2"); shift 2 ;;
    *) echo "local_review.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ -n "$PROMPT" ] && [ -f "$PROMPT" ] || { echo "usage: local_review.sh --prompt-file FILE [--model ID] [--grok BIN] [--timeout S]" >&2; exit 2; }
PYTHONPATH="$SCRIPT_DIR/..${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m dolioslib.split_route review-cmd --exec --prompt-file "$PROMPT" "${extra[@]}"
