#!/bin/bash
# One catalog loop tick. Idempotent. Does not install units and does not
# pull a model. Before the queue rebuild, new I0 cards are triaged by
# scripts/catalog_fit_triage.py (local model, not a Grok lane, not the
# 20/day lane budget). DOLIOS_LOOP_NO_PUSH=1 and --dry-run push nothing.
# Optional command word: tick (same as no argument).
#
# State: ${DOLIOS_CATALOG_STATE_DIR:-${DOLIOS_LOOP_STATE:-$DOLIOS_TMP/loop}}
# Worktree: ${DOLIOS_LOOP_WT:-$DOLIOS_TMP/loop/wt}
# Lock: STATE/loop.lock. A busy lock exits 0 with status busy.
# STOP and QUOTA_STOP exit 0 with status stopped and launch nothing.
# DOLIOS_CATALOG_OFFLINE=1 skips fetch, regen writes, and push. Tests use it.
# DOLIOS_SUPERSEDE_CHECK, when set, replaces python3 scripts/supersede_check.py.
# Operator queues never go in the public repo. needs-mark.tsv is written to
# $DOLIOS_OPS_ROOT/eval/catalog-queue/needs-mark.tsv and committed in that private
# checkout. Unset, it goes to tmp/ops/ in the worktree (gitignored), uncommitted.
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
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -n "${DOLIOS_CATALOG_STATE_DIR:-}" ]; then
  STATE="$DOLIOS_CATALOG_STATE_DIR"
else
  STATE="${DOLIOS_LOOP_STATE:-$DOLIOS_TMP/loop}"
fi
WT="${DOLIOS_LOOP_WT:-$DOLIOS_TMP/loop/wt}"
REPO="${DOLIOS_LOOP_REPO:-$DOLIOS_ROOT}"
INTEGRATE_ROOT="${DOLIOS_INTEGRATE_ROOT:-$DOLIOS_TMP/integrate}"
INTEGRATE2_ROOT="${DOLIOS_INTEGRATE2_ROOT:-$DOLIOS_TMP/integrate2}"
EVQ_ROOT="${DOLIOS_EVQ_ROOT:-$DOLIOS_TMP/evq}"
SYSTEMD_RUN="${DOLIOS_SYSTEMD_RUN:-systemd-run}"
DRY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY=1
      shift
      ;;
    tick)
      shift
      ;;
    *)
      printf '%s\n' "unknown arg: $1" >&2
      exit 2
      ;;
  esac
done

# shellcheck source=legacy_user_units.sh
. "$SCRIPT_DIR/legacy_user_units.sh"
if ! legacy_systemctl_missing; then
  # A probe error prints legacy-probe-error, so an unreadable state also holds.
  _legacy_hot=$(legacy_hot_units all || true)
  if [ -n "$_legacy_hot" ]; then
    if printf '%s\n' "$_legacy_hot" | grep -qx legacy-probe-error; then
      printf '%s\n' "legacy-probe=failed"
    fi
    printf '%s\n' "status=hold-legacy-timer"
    exit 0
  fi
fi

mkdir -p "$STATE"

OFFLINE=0
if [ "${DOLIOS_CATALOG_OFFLINE:-}" = "1" ]; then
  # No fetch and no regen writes. Isolate marker roots so a live integrate2
  # batch cannot fill the cap or receive a ticket from this test tick.
  OFFLINE=1
  export DOLIOS_LOOP_NO_PUSH=1
  if [ -z "${DOLIOS_LOOP_WT:-}" ]; then
    WT="$STATE/offline-wt"
  fi
  if [ -z "${DOLIOS_INTEGRATE_ROOT:-}" ]; then
    INTEGRATE_ROOT="$STATE/integrate"
  fi
  if [ -z "${DOLIOS_INTEGRATE2_ROOT:-}" ]; then
    INTEGRATE2_ROOT="$STATE/integrate2"
  fi
  if [ -z "${DOLIOS_EVQ_ROOT:-}" ]; then
    EVQ_ROOT="$STATE/evq"
  fi
fi

now_pair() {
  printf '%s' "{\"utc\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"pt\":\"$(TZ=America/Los_Angeles date +%Y-%m-%dT%H:%M:%S%z)\"}"
}

TICK_STARTED=$(now_pair)
export DOLIOS_TICK_STARTED="$TICK_STARTED"
export DOLIOS_TICK_FINISHED="$TICK_STARTED"
export DOLIOS_ORIGIN_MAIN=""
export DOLIOS_STOP_FILES="[]"
export DOLIOS_RUNNING="[]"
export DOLIOS_STARTED_TODAY=0
export DOLIOS_SLOTS=0
export DOLIOS_LAUNCHED="[]"
export DOLIOS_SKIPPED="[]"
export DOLIOS_NEEDS_COUNT=0
export DOLIOS_NEEDS_CHANGED=0
export DOLIOS_APPLIED="[]"
export DOLIOS_RAISED="[]"
export DOLIOS_REFUSED="[]"
export DOLIOS_APPLY_REFUSED="[]"
export DOLIOS_PARKED="[]"
export DOLIOS_ERRORS="[]"
export DOLIOS_SUPERSEDE=""
export DOLIOS_SUPERSEDE_STALE="[]"
export DOLIOS_PARK_RETRY="[]"
export DOLIOS_SKIP_REASONS="[]"
export DOLIOS_CAGE=""
export DOLIOS_I3_RECHECK_STATUS='{"working":0,"flagged":0,"demoted":0,"total":0,"lines":[]}'

write_status() {
  local status="$1"
  local repo_copy="$PWD/pipelines/catalog/loop.latest.json"
  if [ "${DOLIOS_LOOP_IN_WORKTREE:-}" != "1" ]; then
    repo_copy=""
  fi
  DOLIOS_TICK_FINISHED=$(now_pair)
  export DOLIOS_TICK_FINISHED
  python3 - "$STATE/loop.latest.json" "$repo_copy" "$status" <<'PY'
import json, os, sys
from pathlib import Path

state_path, repo_path, status = sys.argv[1:4]

def grab(name, default):
    raw = os.environ.get(name, "")
    if not raw:
        return default
    return json.loads(raw)

doc = {
    "tick_started": grab("DOLIOS_TICK_STARTED", {}),
    "tick_finished": grab("DOLIOS_TICK_FINISHED", {}),
    "origin_main": os.environ.get("DOLIOS_ORIGIN_MAIN", ""),
    "status": status,
    "stop_files": grab("DOLIOS_STOP_FILES", []),
    "running": grab("DOLIOS_RUNNING", []),
    "started_today": int(os.environ.get("DOLIOS_STARTED_TODAY", "0") or "0"),
    "cap": {"running": 4, "daily": 20},
    "slots": int(os.environ.get("DOLIOS_SLOTS", "0") or "0"),
    "launched": grab("DOLIOS_LAUNCHED", []),
    "skipped_taken": grab("DOLIOS_SKIPPED", []),
    "needs_mark_count": int(os.environ.get("DOLIOS_NEEDS_COUNT", "0") or "0"),
    "needs_mark_changed": os.environ.get("DOLIOS_NEEDS_CHANGED", "") == "1",
    "applied": grab("DOLIOS_APPLIED", []),
    "auto_raised": grab("DOLIOS_RAISED", []),
    "refused": grab("DOLIOS_REFUSED", []),
    "apply_refused": grab("DOLIOS_APPLY_REFUSED", []),
    "parked": grab("DOLIOS_PARKED", []),
    "errors": grab("DOLIOS_ERRORS", []),
    "supersede": os.environ.get("DOLIOS_SUPERSEDE", ""),
    "supersede_stale": grab("DOLIOS_SUPERSEDE_STALE", []),
    "park_retry": grab("DOLIOS_PARK_RETRY", []),
    "rule_retry": grab("DOLIOS_RULE_RETRY", []),
    "skip_reasons": grab("DOLIOS_SKIP_REASONS", []),
    "cage": os.environ.get("DOLIOS_CAGE", ""),
    "i3_recheck": grab("DOLIOS_I3_RECHECK_STATUS", {"working": 0, "flagged": 0, "demoted": 0, "outage": 0, "total": 0, "lines": []}),
}
text = json.dumps(doc, indent=2, sort_keys=True) + "\n"
for dest in (state_path, repo_path):
    if not dest:
        continue
    path = Path(dest)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError:
        if dest == state_path:
            raise
PY
}

fail() {
  local msg="$1"
  local code="${2:-1}"
  DOLIOS_ERRORS=$(python3 -c 'import json,sys; print(json.dumps([sys.argv[1]]))' "$msg")
  export DOLIOS_ERRORS
  write_status error || true
  printf '%s\n' "status=error ${msg}" >&2
  exit "$code"
}

drop_supersede_rows() {
  local dest="$1"
  python3 - "$dest" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.is_file():
    raise SystemExit(0)
kept = []
for line in path.read_text(encoding="utf-8").splitlines():
    parts = line.split("\t")
    if len(parts) >= 2 and parts[1] == "supersede-stop":
        continue
    kept.append(line)
body = [line for line in kept if line and not line.startswith("slug\t")]
if not body:
    path.unlink()
    raise SystemExit(0)
path.write_text("\n".join(kept) + "\n", encoding="utf-8")
PY
}

append_supersede_row() {
  local dest="$1"
  local slug="$2"
  local since="$3"
  python3 - "$dest" "$slug" "$since" <<'PY'
import sys
from pathlib import Path

dest, slug, since = sys.argv[1:]
slug = slug.replace("\t", " ").strip() or "supersede-watch"
header = "slug\tkind\treason\tevidence\tsince"
row = "\t".join((
    slug,
    "supersede-stop",
    "supersede check exit 1",
    "scripts/supersede_check.py",
    since or "-",
))
path = Path(dest)
lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
for line in lines:
    parts = line.split("\t")
    if len(parts) >= 2 and parts[0] == slug and parts[1] == "supersede-stop":
        print("kept")
        raise SystemExit(0)
if not lines or not lines[0].startswith("slug\t"):
    lines.insert(0, header)
lines.append(row)
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("added")
PY
}

supersede_project_id() {
  python3 - "$1" "$2" <<'PY'
import re
import sys
from pathlib import Path

def read(path):
    file = Path(path)
    if not file.is_file():
        return []
    return file.read_text(encoding="utf-8", errors="replace").splitlines()

named = []
bare = []
skip = ("projects=", "candidate:", "stale:", "note:")
for raw in read(sys.argv[1]) + read(sys.argv[2]):
    text = raw.strip()
    if not text or text.startswith(skip):
        continue
    if text.startswith("FAIL "):
        body = text[5:].strip()
        if body.startswith("cannot read") or ":" not in body:
            continue
        name = body.split(":", 1)[0].strip()
        if not name or "must be" in name:
            continue
        named.append(name)
        continue
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", text):
        bare.append(text)
if named:
    print(named[0])
elif bare:
    print(bare[0])
else:
    print("supersede-watch")
PY
}

run_supersede_check() {
  local out="$STATE/supersede.out"
  local err="$STATE/supersede.err"
  local rc=0
  local slug=""
  local since=""
  SUPERSEDE_ACTION=error
  DOLIOS_SUPERSEDE=""
  export DOLIOS_SUPERSEDE
  : >"$out"
  : >"$err"
  set +e
  if [ -n "${DOLIOS_SUPERSEDE_CHECK:-}" ]; then
    timeout 60 "$DOLIOS_SUPERSEDE_CHECK" >"$out" 2>"$err"
    rc=$?
  else
    # Reads data/supersede-watchlist.json only. No offline flag exists.
    # Passing one would make argparse exit 2 and stop every tick.
    timeout 60 python3 scripts/supersede_check.py >"$out" 2>"$err"
    rc=$?
  fi
  set -e
  if [ "$rc" -eq 0 ]; then
    DOLIOS_SUPERSEDE_STALE=$(python3 - "$out" <<'PY'
import json
import sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
stale = [line for line in text.splitlines() if line.startswith("stale:")]
print(json.dumps(stale))
PY
)
    export DOLIOS_SUPERSEDE_STALE
    drop_supersede_rows "$STATE/needs-mark.tsv"
    SUPERSEDE_ACTION=continue
    return 0
  fi
  if [ "$rc" -eq 1 ]; then
    slug=$(supersede_project_id "$out" "$err")
    since=$(TZ=America/Los_Angeles date +%Y-%m-%d)
    state_add=$(append_supersede_row "$STATE/needs-mark.tsv" "$slug" "$since")
    repo_add=kept
    if [ "$OFFLINE" -eq 0 ]; then
      repo_add=$(append_supersede_row "$(needs_file)" "$slug" "$since")
    fi
    if [ "$repo_add" = "added" ] || { [ "$OFFLINE" -eq 1 ] && [ "$state_add" = "added" ]; }; then
      DOLIOS_NEEDS_COUNT=$(( ${DOLIOS_NEEDS_COUNT:-0} + 1 ))
      DOLIOS_NEEDS_CHANGED=1
      export DOLIOS_NEEDS_COUNT DOLIOS_NEEDS_CHANGED
    fi
    DOLIOS_SUPERSEDE=stop
    export DOLIOS_SUPERSEDE
    SUPERSEDE_ACTION=stop
    return 0
  fi
  # Exit other than 0 or 1, including timeout 124. No stop row.
  # The tick still exits 0. Grilled tests require that. Status carries error.
  DOLIOS_ERRORS=$(python3 -c 'import json,sys; print(json.dumps([sys.argv[1]]))' "supersede check exit ${rc}")
  export DOLIOS_ERRORS
  SUPERSEDE_ACTION=error
}

# The needs-mark queue path. Private checkout when DOLIOS_OPS_ROOT is set, else a
# gitignored path under the current worktree.
needs_file() {
  if [ -n "${DOLIOS_OPS_ROOT:-}" ]; then
    printf '%s\n' "$DOLIOS_OPS_ROOT/eval/catalog-queue/needs-mark.tsv"
  else
    printf '%s\n' "$PWD/tmp/ops/eval/catalog-queue/needs-mark.tsv"
  fi
}

json_list() {
  python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@"
}

# Opt-out values: 0, false, no, off. Case and surrounding space do not matter.
# Unset and empty stay on. DOLIOS_I3_RECHECK_FORCE stays an exact "1" check.
env_off() {
  local v
  v=$(printf '%s' "${1-}" | tr '[:upper:]' '[:lower:]')
  v="${v#"${v%%[![:space:]]*}"}"
  v="${v%"${v##*[![:space:]]}"}"
  case "$v" in
    0|false|no|off) return 0 ;;
  esac
  return 1
}

# Local catalog-fit before the queue rebuild. Not a Grok lane: it does not
# spend the daily lane-start budget. Cap is DOLIOS_CATFIT_PER_TICK (default 4).
# Exit 1 (Ollama down) logs and the tick continues. DOLIOS_CATALOG_OFFLINE skips
# this with the rest of the regen block. When DOLIOS_MODEL_LOCK is set, hold
# the same lock the lanes use.
catalog_fit_pending() {
  local limit="${DOLIOS_CATFIT_PER_TICK:-4}"
  local fallback_flag deploy_profile
  # Secret-free: reports only whether the opt-in hosted fallback is on.
  # Trim only leading and trailing whitespace, matching Python str.strip().
  fallback_flag="${DOLIOS_FREE_TIER_FALLBACK-}"
  fallback_flag="${fallback_flag#"${fallback_flag%%[![:space:]]*}"}"
  fallback_flag="${fallback_flag%"${fallback_flag##*[![:space:]]}"}"
  deploy_profile="${DEPLOY_PROFILE-}"
  deploy_profile="${deploy_profile#"${deploy_profile%%[![:space:]]*}"}"
  deploy_profile="${deploy_profile%"${deploy_profile##*[![:space:]]}"}"
  if [ "$(printf '%s' "$deploy_profile" | tr '[:upper:]' '[:lower:]')" = "local-only" ]; then
    printf '%s\n' "catalog-fit: free_tier_fallback=off (local-only)" >&2
  elif [ "$fallback_flag" = "1" ]; then
    printf '%s\n' "catalog-fit: free_tier_fallback=on" >&2
  else
    printf '%s\n' "catalog-fit: free_tier_fallback=off" >&2
  fi
  if [ -n "${DOLIOS_MODEL_LOCK:-}" ]; then
    bash "$SCRIPT_DIR/model_lock.sh" \
      python3 scripts/catalog_fit_triage.py pending --limit "$limit" --write \
      || printf '%s\n' "catalog-fit: pending failed" >&2
  else
    python3 scripts/catalog_fit_triage.py pending --limit "$limit" --write \
      || printf '%s\n' "catalog-fit: pending failed" >&2
  fi
  return 0
}

in_prepared_worktree() {
  local here wt_abs lock
  here=$(realpath -m "$PWD")
  wt_abs=$(realpath -m "$WT")
  [ "$here" = "$wt_abs" ] || return 1
  lock="$(dirname "$wt_abs")/loop-worktree.lock"
  if flock -n "$lock" -c true; then
    return 1
  fi
  return 0
}

stop_files=()
[ -f "$STATE/STOP" ] && stop_files+=("$STATE/STOP")
[ -f "$STATE/QUOTA_STOP" ] && stop_files+=("$STATE/QUOTA_STOP")
if [ "${#stop_files[@]}" -gt 0 ] && [ "${DOLIOS_LOOP_IN_WORKTREE:-}" != "1" ]; then
  DOLIOS_STOP_FILES=$(json_list "${stop_files[@]}")
  export DOLIOS_STOP_FILES
  printf '%s\n' "status=stopped"
  write_status stopped
  exit 0
fi

if [ "${DOLIOS_LOOP_IN_WORKTREE:-}" != "1" ]; then
  exec 8>>"$STATE/loop.lock"
  if ! flock -n 8; then
    printf '%s\n' "status=busy"
    write_status busy
    exit 0
  fi
  if [ "$OFFLINE" -eq 1 ]; then
    export DOLIOS_LOOP_IN_WORKTREE=1
  elif ! in_prepared_worktree; then
    export DOLIOS_LOOP_IN_WORKTREE=1
    if [ "$DRY" -eq 1 ]; then
      "$SCRIPT_DIR/loop_worktree.sh" --wt "$WT" -- scripts/catalog_loop.sh --dry-run
    else
      "$SCRIPT_DIR/loop_worktree.sh" --wt "$WT" -- scripts/catalog_loop.sh
    fi
    exit $?
  fi
  export DOLIOS_LOOP_IN_WORKTREE=1
fi

# Inner tick. Parent holds STATE/loop.lock, or this process is already in the worktree.
if [ -f "$SCRIPT_DIR/otel_span.sh" ]; then
  # shellcheck disable=SC1091
  . "$SCRIPT_DIR/otel_span.sh"
  otel_tick_begin
  trap 'otel_tick_finish' EXIT
fi
if [ -f "$STATE/STOP" ] || [ -f "$STATE/QUOTA_STOP" ]; then
  stop_files=()
  [ -f "$STATE/STOP" ] && stop_files+=("$STATE/STOP")
  [ -f "$STATE/QUOTA_STOP" ] && stop_files+=("$STATE/QUOTA_STOP")
  DOLIOS_STOP_FILES=$(json_list "${stop_files[@]}")
  export DOLIOS_STOP_FILES
  printf '%s\n' "status=stopped"
  write_status stopped
  exit 0
fi

export GIT_AUTHOR_NAME=catalog-loop
export GIT_AUTHOR_EMAIL=catalog-loop@localhost
export GIT_COMMITTER_NAME=catalog-loop
export GIT_COMMITTER_EMAIL=catalog-loop@localhost

origin_main=$(git rev-parse origin/main 2>/dev/null || true)
export DOLIOS_ORIGIN_MAIN="$origin_main"

applied=()
refused=()
apply_refused=()
raised=()
retry_lines=()
RETRIED_SLUGS=" "
SUPERSEDE_ACTION=continue
if [ "$OFFLINE" -eq 1 ]; then
  run_supersede_check
else

python3 scripts/catalog_counts.py || fail "catalog_counts failed"
catalog_fit_pending
python3 scripts/catalog_eval_queue.py || fail "catalog_eval_queue failed"
python3 scripts/catalog_apply_verdict.py --scan || fail "ceiling scan failed"

# Ceiling raise before LANDED apply, so a card that just gained an I3 ceiling
# is an integrate lane in the same tick the verdict lands.
today_iso=$(TZ=America/Los_Angeles date +%Y-%m-%d)
raised=()
raise_out=$(python3 scripts/catalog_auto_raise.py --root "$PWD" --date "$today_iso") || fail "auto-raise failed"
while IFS=$'\t' read -r action slug reason; do
  [ -n "${action:-}" ] || continue
  if [ "$action" = "raise" ]; then
    raised+=("$slug")
  elif [ "$action" = "refuse" ]; then
    refused+=("$slug")
  fi
done <<< "$raise_out"

applied=()
apply_verdict() {
  local slug="$1"
  local verdict="$2"
  local card="data/stages/${slug}.json"
  [ -f "$card" ] || return 0
  [ -f "$verdict" ] || return 0
  local log="$STATE/apply-${slug}.log"
  # Land-bound: an integrate main-run receipt counts only with a land_nonce
  # recorded by a land or a main-check re-run (fix-3 FU S1).
  if DOLIOS_APPLY_NONCES="$STATE/integrate/land-nonces" python3 scripts/catalog_apply_verdict.py --card "$card" --verdict "$verdict" >"$log" 2>&1; then
    applied+=("$slug")
  else
    refused+=("$slug")
    apply_refused+=("$slug")
  fi
}

# Re-run flagged integrate main checks (needs-main-check, main-check-failed)
# at this tick's main: 24h backoff, cap 3, an ALERT line per failure and at
# the cap. A pass writes the bound receipt here; the LANDED apply below and
# commit_generated pick it up.
main_check_lines=()
if [ "$DRY" -eq 0 ] && [ -d "$STATE/integrate" ]; then
  if mc_recheck_out=$(python3 scripts/integrate_main_recheck.py --repo "$PWD" --state "$STATE/integrate"); then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      main_check_lines+=("$line")
      printf '%s\n' "$line" >&2
    done <<< "$mc_recheck_out"
  else
    main_check_lines+=("ALERT main-check recheck failed")
    printf '%s\n' "ALERT main-check recheck failed" >&2
  fi
fi

shopt -s nullglob
for base in "$STATE/integrate" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT"; do
  [ -d "$base" ] || continue
  for marker in "$base"/LANDED_*; do
    [ -f "$marker" ] || continue
    slug=${marker##*/LANDED_}
    receipt="eval/integrate/${slug}/receipt.json"
    verdict="eval/integrate/${slug}/VERDICT.json"
    [ -f "$receipt" ] || continue
    # Already at the proposed stage (the lane's bound apply promoted it, e.g.
    # a lane on pre-FU code that recorded no land-nonces line): nothing to
    # apply, and a re-judge would only add a refusal row every tick.
    if [ -f "$verdict" ] && [ -f "data/stages/${slug}.json" ] \
        && python3 scripts/catalog_apply_verdict.py --at-stage --card "data/stages/${slug}.json" --verdict "$verdict" 2>/dev/null; then
      continue
    fi
    # Refuse once (T6): an apply refused on these exact receipt and verdict
    # bytes (e.g. an old I3 card's receipt with no recorded land nonce) is
    # recorded and not re-judged every tick. A new receipt (a main-check
    # re-run) or verdict changes the key and is applied again.
    once="$STATE/integrate/${slug}.landed-refused"
    key=$(cat -- "$receipt" "$verdict" 2>/dev/null | sha256sum | cut -c1-64)
    if [ -f "$once" ] && [ ! -L "$once" ] && [ "$(cat -- "$once" 2>/dev/null)" = "$key" ]; then
      continue
    fi
    n_refused=${#apply_refused[@]}
    apply_verdict "$slug" "$verdict"
    if [ "${#apply_refused[@]}" -gt "$n_refused" ]; then
      python3 scripts/state_write.py "$once" "$key" >/dev/null 2>&1 || true
    else
      rm -f -- "$once"
    fi
  done
done
if [ -d "$STATE/eval" ]; then
  for marker in "$STATE/eval"/LANDED_*; do
    [ -f "$marker" ] || continue
    slug=${marker##*/LANDED_}
    verdict=$(find eval -type f -path "*/${slug}/VERDICT.json" 2>/dev/null | sort | tail -n 1 || true)
    [ -n "${verdict:-}" ] || continue
    apply_verdict "$slug" "$verdict"
  done
fi
shopt -u nullglob

# Rule refusals re-check themselves: a card whose last promotion_history
# entry is a refusal with no hard stop is re-applied once eval-structural is
# green on origin/main (data/promotion-rules.json, "retry").
rule_retry=()
if retry_rules=$(DOLIOS_APPLY_NONCES="$STATE/integrate/land-nonces" python3 scripts/catalog_apply_verdict.py --retry-refused --root "$PWD"); then
  while IFS=$'\t' read -r action slug why; do
    [ -n "${action:-}" ] || continue
    rule_retry+=("$action $slug $why")
    if [ "$action" = "promote" ]; then
      applied+=("$slug")
    fi
  done <<< "$retry_rules"
else
  rule_retry+=("error retry-refused failed")
fi
if [ "${#rule_retry[@]}" -gt 0 ]; then
  DOLIOS_RULE_RETRY=$(json_list "${rule_retry[@]}")
  export DOLIOS_RULE_RETRY
fi

# Re-open parked eval/integrate lanes once main is green (cap 2, backoff
# 2h doubling). Runs before needs-mark so a re-opened slug is not listed
# there, and before launch so the daily and running caps still apply.
# Every park is logged to $STATE/park-history.tsv with its reason.
retry_lines=()
if [ "$DRY" -eq 0 ]; then
  # A lane killed without its EXIT trap (SIGKILL, OOM) keeps its dispatch
  # marker and blocks its relaunch: clear it once its unit is gone (Tester #2).
  if dead_out=$(python3 scripts/lane_dead_sweep.py --dir integrate="$STATE/integrate" \
      --dir integrate="$INTEGRATE_ROOT" --dir integrate="$INTEGRATE2_ROOT" --dir eval="$STATE/eval"); then
    while IFS= read -r line; do
      [ -n "$line" ] && retry_lines+=("$line") && printf '%s\n' "$line" >&2
    done <<< "$dead_out"
  else
    retry_lines+=("error dead-lane sweep failed")
  fi
  if retry_out=$(python3 scripts/catalog_park_retry.py --repo "$PWD" \
      --dir eval="$STATE/eval" --dir integrate="$STATE/integrate" \
      --wt-root integrate="$WT/tmp/integrate/wt" \
      --history "$STATE/park-history.tsv"); then
    while IFS= read -r line; do
      [ -n "$line" ] && retry_lines+=("$line")
    done <<< "$retry_out"
  else
    retry_lines+=("error park-retry failed")
    printf '%s\n' "park-retry failed" >&2
  fi
fi
retry_lines+=("${main_check_lines[@]+"${main_check_lines[@]}"}")
if [ "${#retry_lines[@]}" -gt 0 ]; then
  DOLIOS_PARK_RETRY=$(json_list "${retry_lines[@]}")
  export DOLIOS_PARK_RETRY
  for line in "${retry_lines[@]}"; do
    set -- $line
    if [ "${1:-}" = "retry" ] && [ -n "${3:-}" ]; then
      RETRIED_SLUGS="${RETRIED_SLUGS}${3} "
    fi
  done
fi

parked_args=()
for base in "$STATE/eval" "$STATE/integrate" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT" "$EVQ_ROOT"; do
  parked_args+=(--parked "$base")
done
if ! needs_line=$(python3 scripts/catalog_needs_mark.py --root "$PWD" "${parked_args[@]}"); then
  fail "needs-mark failed"
fi
if printf '%s\n' "$needs_line" | grep -q '^wrote '; then
  DOLIOS_NEEDS_CHANGED=1
else
  DOLIOS_NEEDS_CHANGED=0
fi
needs_count=$(printf '%s\n' "$needs_line" | awk '{print $2}')
DOLIOS_NEEDS_COUNT=${needs_count:-0}
export DOLIOS_NEEDS_CHANGED DOLIOS_NEEDS_COUNT

# Publish the recheck report. The committed file is never a copy of the state
# file: i3_report_schema.py opens the state file O_NOFOLLOW, checks the fd
# (regular, one link, ours, bounded), parses it, rebuilds it from a strict
# schema and writes that through an O_EXCL temp file and a rename. A refusal
# names the path on stderr and publishes nothing. A missing state file is a
# no-op. A helper that cannot run publishes nothing and the tick goes on.
copy_recheck_report() {
  if [ ! -f scripts/i3_report_schema.py ]; then
    [ -e "$1" ] || [ -L "$1" ] || return 0
    printf '%s\n' "refused recheck report $1: publisher missing" >&2
    return 0
  fi
  if ! python3 scripts/i3_report_schema.py publish --root "$PWD" "$1" "$2"; then
    printf '%s\n' "refused recheck report $1: publisher failed" >&2
  fi
  return 0
}

# Weekly I3 recheck. On by default. DOLIOS_I3_RECHECK=0 opts out.
# The report week lives in data/i3-recheck.json, which this tick commits
# with the same fetch/rebase retries as the other generated files.
# A live lane pid is skipped inside the script. Cage-down flags, it does not
# demote. The same week prints "skipped week" unless an I2 card still has
# recheck_failed. DOLIOS_I3_RECHECK_FORCE=1 runs the full scan anyway.
if [ "$DRY" -eq 0 ] && [ -f scripts/catalog_i3_recheck.py ]; then
  if env_off "${DOLIOS_I3_RECHECK:-1}"; then
    export DOLIOS_I3_RECHECK_STATUS='{"working":0,"flagged":0,"demoted":0,"outage":0,"total":0,"lines":["opt-out"]}'
  else
    recheck_out=$(python3 scripts/catalog_i3_recheck.py --root "$PWD" --state "$STATE") || fail "i3 recheck failed"
    copy_recheck_report "$STATE/i3-recheck.json" data/i3-recheck.json
    while IFS=$'\t' read -r action slug _rest; do
      [ -n "${action:-}" ] || continue
      if [ "$action" = "demote" ] || [ "$action" = "promote" ]; then
        applied+=("$slug")
      fi
    done <<< "$recheck_out"
    DOLIOS_I3_RECHECK_STATUS=$(printf '%s\n' "$recheck_out" | python3 -c '
import json, sys
working = flagged = demoted = outage = total = 0
lines = []
for raw in sys.stdin:
    line = raw.rstrip("\n")
    if not line:
        continue
    parts = line.split("\t")
    action = parts[0]
    if action == "summary":
        blob = parts[1] if len(parts) > 1 else ""
        fields = {}
        for item in blob.split():
            if "=" not in item:
                continue
            key, val = item.split("=", 1)
            try:
                fields[key] = int(val)
            except ValueError:
                continue
        working = fields.get("working", 0)
        flagged = fields.get("flagged", 0)
        demoted = fields.get("demoted", 0)
        outage = fields.get("outage", 0)
        total = fields.get("total", 0)
    elif action in ("working", "flag", "demote", "promote", "outage") or line == "skipped week" or line.startswith("ALERT "):
        lines.append(line)
print(json.dumps({"working": working, "flagged": flagged, "demoted": demoted, "outage": outage, "total": total, "lines": lines}))
')
    export DOLIOS_I3_RECHECK_STATUS
  fi
fi

run_supersede_check

allow_args=()
for slug in "${raised[@]+"${raised[@]}"}"; do
  allow_args+=(--allow-ceiling "$slug")
done
for slug in "${applied[@]+"${applied[@]}"}"; do
  allow_args+=(--allow-stage "$slug")
done

path_allowed() {
  case "$1" in
    data/stages/_registry.json|pipelines/catalog/dashboard.latest.md|pipelines/catalog/counts.latest.json|eval/catalog-queue/queue.tsv|eval/catalog-verdicts/CEILING-MISMATCHES.md|eval/catalog-fit/*.json|data/model-prices.json|data/i3-recheck.json)
      return 0
      ;;
    data/stages/*.json)
      case "$1" in
        data/stages/*/*) return 1 ;;
      esac
      return 0
      ;;
    eval/integrate/*/receipt.json)
      # Written only by the tick's main-check re-run (integrate_main_recheck.py).
      case "$1" in
        eval/integrate/*/*/*) return 1 ;;
      esac
      return 0
      ;;
  esac
  return 1
}

# A generated path must be a plain regular file with one link, and a .json
# path must parse. A deletion (path gone) is fine. This keeps a planted
# symlink or hardlink from smuggling other bytes into an allowlisted file.
generated_path_unsafe() {
  local p="$1"
  [ -L "$p" ] && return 0
  [ -e "$p" ] || return 1
  [ -f "$p" ] || return 0
  [ "$(stat -c %h -- "$p" 2>/dev/null || echo 2)" = "1" ] || return 0
  case "$p" in
    *.json)
      python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$p" >/dev/null 2>&1 || return 0
      ;;
  esac
  return 1
}

STRAY_GENERATED=""
commit_generated() {
  local paths=()
  local bad=0
  local line path
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    [ "${#line}" -ge 4 ] || continue
    path=${line:3}
    if [[ "$path" == *" -> "* ]]; then
      path=${path##* -> }
    fi
    paths+=("$path")
    if ! path_allowed "$path"; then
      bad=1
      STRAY_GENERATED+="${STRAY_GENERATED:+ }$path"
    elif generated_path_unsafe "$path"; then
      printf 'unsafe generated path: %s\n' "$path" >&2
      bad=1
      STRAY_GENERATED+="${STRAY_GENERATED:+ }$path"
    fi
  done < <(git status --porcelain -uall)
  if [ "${#paths[@]}" -eq 0 ]; then
    printf '%s\n' "unchanged"
    return 0
  fi
  if [ "$bad" -eq 1 ]; then
    printf '%s\n' "${paths[@]}" >&2
    return 3
  fi
  if [ "$DRY" -eq 1 ] || [ "${DOLIOS_LOOP_NO_PUSH:-}" = "1" ]; then
    printf '%s\n' "${paths[@]}"
    return 0
  fi
  git add -- "${paths[@]}" || return 1
  git commit -m "catalog: regenerate loop outputs" || return 1
  local attempt=1
  while [ "$attempt" -le 3 ]; do
    git fetch -q origin || return 1
    if ! git merge-base --is-ancestor origin/main HEAD; then
      if ! git rebase origin/main; then
        git rebase --abort || true
        return 1
      fi
      if [ "${#allow_args[@]}" -gt 0 ]; then
        python3 scripts/catalog_card_guard.py --worktree "$PWD" "${allow_args[@]}" || return 1
      else
        python3 scripts/catalog_card_guard.py --worktree "$PWD" || return 1
      fi
      if [ -n "$(git status --porcelain)" ]; then
        git add -- data/stages || return 1
        git commit -m "catalog: restore disallowed card fields" || return 1
      fi
    fi
    if git push origin HEAD:refs/heads/main; then
      return 0
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

# Commit the needs-mark queue in the private ops checkout. Only that one path
# is staged, so other work in the ops tree is left alone. No DOLIOS_OPS_ROOT, dry
# run, or no-push: commit nothing. A failure is reported in errors and does not
# stop the tick, because the public outputs already landed.
commit_ops() {
  [ -n "${DOLIOS_OPS_ROOT:-}" ] || { printf '%s\n' "ops unset"; return 0; }
  local ops="$DOLIOS_OPS_ROOT"
  local rel="eval/catalog-queue/needs-mark.tsv"
  [ -d "$ops/.git" ] || [ -f "$ops/.git" ] || { printf '%s\n' "ops not a git checkout: $ops" >&2; return 1; }
  if [ -z "$(git -C "$ops" status --porcelain -- "$rel")" ]; then
    printf '%s\n' "ops unchanged"
    return 0
  fi
  if [ "$DRY" -eq 1 ] || [ "${DOLIOS_LOOP_NO_PUSH:-}" = "1" ]; then
    printf '%s\n' "ops would commit $rel"
    return 0
  fi
  git -C "$ops" add -- "$rel" || return 1
  git -C "$ops" commit -q -m "catalog: needs-mark queue" -- "$rel" || return 1
  local attempt=1
  while [ "$attempt" -le 3 ]; do
    git -C "$ops" fetch -q origin || return 1
    if ! git -C "$ops" merge-base --is-ancestor origin/main HEAD; then
      if ! git -C "$ops" -c rebase.autoStash=true rebase -q origin/main; then
        git -C "$ops" rebase --abort || true
        return 1
      fi
    fi
    if git -C "$ops" push -q origin HEAD:refs/heads/main; then
      return 0
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

# Public price pages only. GET, no auth. A failure must not fail the tick.
# Absent in a test clone: skip. Offline never reaches this line.
if [ -f scripts/model_prices_refresh.py ]; then
  python3 scripts/model_prices_refresh.py --state "$STATE" --root "$PWD" || true
fi

set +e
commit_generated
commit_rc=$?
set -e
if [ "$commit_rc" -eq 3 ]; then
  fail "stray generated paths: ${STRAY_GENERATED:-unknown}" 3
elif [ "$commit_rc" -ne 0 ]; then
  fail "loop commit failed"
fi

set +e
commit_ops
ops_rc=$?
set -e
if [ "$ops_rc" -ne 0 ]; then
  DOLIOS_ERRORS=$(python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1] or "[]") + [sys.argv[2]]))' "${DOLIOS_ERRORS:-[]}" "ops commit failed")
  export DOLIOS_ERRORS
fi

fi # online regeneration. DOLIOS_CATALOG_OFFLINE=1 skips this block.

today=$(TZ=America/Los_Angeles date +%Y%m%d)
counter="$STATE/started-${today}"
started=0
if [ -f "$counter" ]; then
  started=$(tr -cd '0-9' < "$counter" || true)
fi
[ -n "$started" ] || started=0
if [ "$started" -lt 20 ] && [ -f "$STATE/QUOTA_STOP.auto" ]; then
  rm -f "$STATE/QUOTA_STOP.auto"
fi

RUN_JSON=$(python3 - "$STATE" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT" <<'PY'
import json, sys, time
from pathlib import Path
state, integrate, integrate2 = map(Path, sys.argv[1:4])
roots = [
    (state / "eval", "eval", "state"),
    (state / "integrate", "integrate", "state"),
    (integrate, "integrate", "integrate"),
    (integrate2, "integrate", "integrate2"),
]
rows = []
tails_path = state / "tails.json"
prev = {}
if tails_path.is_file():
    try:
        loaded = json.loads(tails_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            prev = loaded
    except (OSError, json.JSONDecodeError):
        prev = {}
new_tails = {}
for root, kind, source in roots:
    if not root.is_dir():
        continue
    for path in sorted(root.glob("*.pid")):
        slug = path.name[:-4]
        # scheduler.pid has no sibling .dispatched, so it is not a lane.
        if not (root / f"{slug}.dispatched").is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip().split()
        except OSError:
            continue
        if not text or not text[0].isdigit():
            continue
        pid = int(text[0])
        if not Path(f"/proc/{pid}").exists():
            continue
        # Same identity rule as pid_alive: a recorded start time (field 22)
        # must match; a bare pid counts only when its cmdline is a lane.
        recorded = text[1] if len(text) > 1 and text[1].isdigit() else ""
        if recorded:
            try:
                stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
                started = stat.rsplit(")", 1)[1].split()[19]
            except (OSError, IndexError):
                continue
            if started != recorded:
                continue
        else:
            try:
                cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            except OSError:
                continue
            if not any(mark in cmd for mark in ("eval_lane", "integrate_lane", "catalog_loop", "lane-eval-marker")):
                continue
        age = max(0, int(time.time() - path.stat().st_mtime))
        log = None
        for candidate in (root / f"{slug}.log", root / f"{slug}-implement.log", root / f"driver-{slug}.out"):
            if candidate.is_file():
                log = candidate
                break
        tail = ""
        if log is not None:
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
            tail = lines[-1] if lines else ""
        key = f"{source}:{slug}"
        new_tails[key] = tail
        row = {
            "slug": slug,
            "kind": kind,
            "unit": f"dolios-lane-{kind}-{slug}",
            "pid": pid,
            "source": source,
            "pid_age_s": age,
        }
        if tail and prev.get(key) == tail:
            row["hang_same_tail"] = True
        rows.append(row)
seen_pids = set()
unique = []
for row in rows:
    if row["pid"] in seen_pids:
        continue
    seen_pids.add(row["pid"])
    unique.append(row)
rows = unique
tails_path.write_text(json.dumps(new_tails, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps(rows))
PY
)
export DOLIOS_RUNNING="$RUN_JSON"
running=$(python3 -c 'import json,sys; print(len(json.loads(sys.argv[1] or "[]")))' "$RUN_JSON")
slots=$((4 - running))
remain=$((20 - started))
if [ "$slots" -gt "$remain" ]; then
  slots=$remain
fi
if [ "$slots" -lt 0 ]; then
  slots=0
fi
status_name=ok
if [ "$started" -ge 20 ]; then
  printf '%s\n' "daily cap 20" > "$STATE/QUOTA_STOP.auto"
  slots=0
  status_name=quota
fi
export DOLIOS_STARTED_TODAY="$started"
export DOLIOS_SLOTS="$slots"
if [ "$SUPERSEDE_ACTION" = "stop" ]; then
  status_name=stopped
elif [ "$SUPERSEDE_ACTION" = "error" ]; then
  status_name=error
fi

# Every cage_health.py call goes through here so none can hang the tick.
cage_health_run() {
  if command -v timeout >/dev/null 2>&1; then
    timeout -k 5 "${DOLIOS_CAGE_HEALTH_TIMEOUT:-120}" python3 "$SCRIPT_DIR/cage_health.py" "$@"
  else
    # Without timeout a hung check could stall the tick. Fail closed: 124 is
    # neither 0 nor 1, so the caller reads it as cage down.
    printf '%s\n' "cage health failed: timeout command missing"
    return 124
  fi
}

# pid_alive-begin
# pid starttime matches field 22. A bare pid matches only a lane cmdline.
pid_alive() {
  local file="$1" pid recorded stat rest now cmd
  [ -f "$file" ] || return 1
  pid=$(awk 'NR==1 { print $1; exit }' "$file" 2>/dev/null || true)
  recorded=$(awk 'NR==1 { print $2; exit }' "$file" 2>/dev/null || true)
  case "$pid" in
    ''|*[!0-9]*) return 1 ;;
  esac
  [ -d "/proc/$pid" ] || return 1
  case "$recorded" in
    ''|*[!0-9]*)
      cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
      case "$cmd" in
        *eval_lane*|*integrate_lane*|*catalog_loop*|*lane-eval-marker*) return 0 ;;
      esac
      return 1
      ;;
  esac
  stat=$(cat "/proc/$pid/stat" 2>/dev/null) || return 1
  rest=${stat##*)}
  now=$(printf '%s\n' "$rest" | awk '{ print $20 }')
  [ -n "$now" ] && [ "$now" = "$recorded" ]
}
# pid_alive-end

# Print a short reason and return 0 when a marker in dir holds slug.
marker_reason() {
  local dir="$1"
  local slug="$2"
  [ -d "$dir" ] || return 1
  if [ -f "$dir/${slug}.dispatched" ]; then printf '%s' dispatched; return 0; fi
  if [ -f "$dir/${slug}.done" ]; then printf '%s' done; return 0; fi
  if [ -f "$dir/${slug}.parked" ]; then printf '%s' parked; return 0; fi
  if [ -f "$dir/LANDED_${slug}" ]; then printf '%s' landed; return 0; fi
  if pid_alive "$dir/${slug}.pid"; then printf '%s' dispatched; return 0; fi
  return 1
}

# Print a reason and return 0 when the slug is taken for this lane kind.
# Integrate ignores eval and legacy evq markers except a live eval pid.
# A legacy evq marker without eval/evals/<slug>/VERDICT.json does not count
# for an eval lane (the caller logs legacy-evq-no-verdict when it launches).
is_taken() {
  local slug="$1"
  local kind="$2"
  local dir reason
  if [ "$kind" = "integrate" ]; then
    for dir in "$STATE/integrate" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT"; do
      if reason=$(marker_reason "$dir" "$slug"); then
        printf '%s\n' "$reason"
        return 0
      fi
    done
    if pid_alive "$STATE/eval/${slug}.pid"; then
      printf '%s\n' dispatched
      return 0
    fi
    return 1
  fi
  for dir in "$STATE/eval" "$STATE/integrate" "$INTEGRATE_ROOT" "$INTEGRATE2_ROOT"; do
    if reason=$(marker_reason "$dir" "$slug"); then
      printf '%s\n' "$reason"
      return 0
    fi
  done
  if reason=$(marker_reason "$EVQ_ROOT" "$slug"); then
    if [ -f "eval/evals/${slug}/VERDICT.json" ]; then
      printf '%s\n' "$reason"
      return 0
    fi
  fi
  return 1
}

evq_legacy_open() {
  local slug="$1"
  marker_reason "$EVQ_ROOT" "$slug" >/dev/null || return 1
  [ -f "eval/evals/${slug}/VERDICT.json" ] && return 1
  return 0
}

# Print the launch-check line and return 0 when the slug may launch.
# Print a skip reason and return 1 when it may not. needs-mark does not
# block a slug whose launch-check says launch (same tick as a park retry).
launch_block_reason() {
  local slug="$1"
  local kind="$2"
  local reason check check_action why
  if reason=$(is_taken "$slug" "$kind"); then
    printf '%s\n' "$reason"
    return 1
  fi
  why=""
  if [ -f "$STATE/cage.reason" ]; then
    why=$(head -n 1 "$STATE/cage.reason" || true)
  fi
  if [ -z "$why" ] && [ -n "${DOLIOS_CAGE_REASON:-}" ]; then
    why=$DOLIOS_CAGE_REASON
  fi
  if [ -n "$why" ] && [ "$why" != "ok" ] && [ "$why" != "unchecked" ]; then
    slug_rc=0
    cage_health_run --root "$PWD" --cage-slug "$slug" >/dev/null 2>&1 || slug_rc=$?
    # Exit 0 is a cage slug. Exit 1 is not. Anything else fails closed.
    if [ "$slug_rc" -eq 0 ] || [ "$slug_rc" -gt 1 ]; then
      printf 'cage-down:%s\n' "$why"
      return 1
    fi
  fi
  if [ "$kind" = "integrate" ] && [ ! -e "$STATE/relaunch/$slug" ]; then
    if python3 - "$STATE" "$slug" "$PWD" <<'PY'
import json
import sys
from pathlib import Path

state, slug, root = sys.argv[1:]
path = Path(state) / "i3-recheck.json"
try:
    data = json.loads(path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError):
    data = {}
slugs = data.get("slugs") if isinstance(data, dict) else None
row = slugs.get(slug) if isinstance(slugs, dict) else None
if isinstance(row, dict) and row.get("demoted_by_recheck"):
    raise SystemExit(0)
card_path = Path(root) / "data" / "stages" / f"{slug}.json"
try:
    body = json.loads(card_path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError):
    raise SystemExit(1)
failed = body.get("recheck_failed") if isinstance(body, dict) else ""
raise SystemExit(0 if isinstance(failed, str) and failed.strip() else 1)
PY
    then
      printf '%s\n' "demoted-by-recheck"
      return 1
    fi
  fi
  check=$(python3 scripts/catalog_auto_raise.py --root "$PWD" --launch-check "$slug" | tail -n 1)
  check_action=${check%%$'\t'*}
  if [ "$check_action" != "launch" ]; then
    case " ${RETRIED_SLUGS} " in
      *" ${slug} "*) printf '%s\n' "launch-check"; return 1 ;;
    esac
    if needs_skip "$slug"; then
      printf '%s\n' "needs-mark"
    else
      printf '%s\n' "launch-check"
    fi
    return 1
  fi
  printf '%s\n' "$check"
  return 0
}

needs_skip() {
  local slug="$1"
  local file
  file=$(needs_file)
  [ -f "$file" ] || return 1
  awk -F '\t' -v slug="$slug" 'NR > 1 && $1 == slug {found=1} END {exit found ? 0 : 1}' "$file"
}

write_integrate_ticket() {
  local slug="$1"
  local dest="$WT/tmp/TICKET-${slug}.md"
  mkdir -p "$WT/tmp"
  python3 "$SCRIPT_DIR/integrate_ticket.py" "$PWD" "$slug" "$dest"
}

lock_env=()
if [ -n "${DOLIOS_MODEL_LOCK:-}" ]; then
  lock_env=(--setenv=DOLIOS_MODEL_LOCK="$DOLIOS_MODEL_LOCK")
fi
# Pass a covering unattended cloud cap into systemd-run lanes. The parent
# unit has EnvironmentFile, but child units only get explicit --setenv.
cloud_env=()
if [ -n "${DOLIOS_CLOUD_MAX_USD:-}" ]; then
  cloud_env=(--setenv=DOLIOS_CLOUD_MAX_USD="$DOLIOS_CLOUD_MAX_USD")
fi
ops_env=()
if [ -n "${DOLIOS_OPS_ROOT:-}" ]; then
  ops_env=(--setenv=DOLIOS_OPS_ROOT="$DOLIOS_OPS_ROOT")
fi
# dolios-catalog-loop.service uses WorkingDirectory=%h. systemd-run inherits that,
# and quarantine_clone then refuses the default root under $HOME/.cache.
# Always start the lane in the loop worktree.

queue_supersede_recheck() {
  local nnames stamp
  [ "$DRY" -eq 0 ] || return 0
  [ "$SUPERSEDE_ACTION" = "continue" ] || return 0
  [ "$slots" -gt 0 ] || return 0
  nnames=$(python3 -c 'import json,os; print(len(json.loads(os.environ.get("DOLIOS_SUPERSEDE_STALE") or "[]")))')
  [ "$nnames" -gt 0 ] || return 0
  mkdir -p "$STATE/supersede"
  stamp="$STATE/supersede/tried-$(TZ=America/Los_Angeles date +%Y%m%d)"
  [ -f "$stamp" ] && return 0
  [ -f "$STATE/supersede/recheck.dispatched" ] && return 0
  [ -f "$STATE/supersede/recheck.parked" ] && return 0
  python3 - "$STATE/supersede/stale.txt" <<'PY'
import json, os, sys
from pathlib import Path
names = []
for line in json.loads(os.environ.get("DOLIOS_SUPERSEDE_STALE") or "[]"):
    text = line.split(":", 1)[1].strip() if line.startswith("stale:") else line.strip()
    if text:
        names.append(text)
Path(sys.argv[1]).write_text("".join(name + "\n" for name in names), encoding="utf-8")
PY
  if ! (set -o noclobber; printf '%s\n' "loop-parent $(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$STATE/supersede/recheck.dispatched") 2>/dev/null; then
    return 0
  fi
  printf '%s\n' "queued" > "$stamp"
  lane_trace_env=()
  if declare -F otel_launch_setenv >/dev/null 2>&1; then
    otel_launch_setenv supersede recheck
    lane_trace_env=("${OTEL_LAUNCH_ENV[@]+"${OTEL_LAUNCH_ENV[@]}"}")
  fi
  if ! "$SYSTEMD_RUN" --user --collect --unit="dolios-lane-supersede-recheck" --property=Nice=10 \
    --working-directory="$WT" \
    --setenv=DOLIOS_LANE_FROM_LOOP=1 \
    --setenv=DOLIOS_LOOP_STATE="$STATE" \
    --setenv=DOLIOS_LOOP_REPO="$REPO" \
    --setenv=DOLIOS_GROK_BIN="${DOLIOS_GROK_BIN:-grok}" \
    "${lock_env[@]+"${lock_env[@]}"}" \
    "${cloud_env[@]+"${cloud_env[@]}"}" \
    "${ops_env[@]+"${ops_env[@]}"}" \
    "${lane_trace_env[@]+"${lane_trace_env[@]}"}" \
    "$WT/scripts/supersede_recheck_lane.sh"; then
    fail "systemd-run failed for supersede recheck"
  fi
  launched+=("supersede-recheck")
  started=$((started + 1))
  printf '%s\n' "$started" > "$counter"
  if [ "$started" -ge 20 ]; then
    printf '%s\n' "daily cap 20" > "$STATE/QUOTA_STOP.auto"
    status_name=quota
    slots=0
  fi
}

launched=()
skipped=()
skip_notes=()
queue_supersede_recheck
# Cage check is on by default. DOLIOS_CAGE_CHECK=0/false/no/off opts out.
# Offline ticks never call docker. A stale reason must not keep parking
# after an opt-out. A crash or an empty reason fails closed: the cage is
# down, so cage lanes do not launch. Exit 1 with a reason is a normal
# down report and is kept.
CAGE_REASON=""
if [ "$OFFLINE" -eq 0 ] && ! env_off "${DOLIOS_CAGE_CHECK:-1}"; then
  if [ -f "$SCRIPT_DIR/cage_health.py" ]; then
    cage_rc=0
    # A hung health check must not stall the tick: cage_health_run kills it
    # after DOLIOS_CAGE_HEALTH_TIMEOUT seconds and the nonzero code fails closed.
    cage_health_run --root "$PWD" --state "$STATE" > "$STATE/cage.reason" || cage_rc=$?
    if [ "$cage_rc" -eq 0 ]; then
      CAGE_REASON=$(head -n 1 "$STATE/cage.reason" 2>/dev/null || true)
      if [ -z "$CAGE_REASON" ]; then
        CAGE_REASON="cage health failed"
        printf '%s\n' "$CAGE_REASON" > "$STATE/cage.reason" 2>/dev/null || true
      fi
    else
      CAGE_REASON=$(head -n 1 "$STATE/cage.reason" 2>/dev/null || true)
      if [ "$cage_rc" -eq 124 ] && [ "$CAGE_REASON" = "cage health failed: timeout command missing" ]; then
        :  # keep the specific reason in the status line
      elif [ "$cage_rc" -ne 1 ] || [ -z "$CAGE_REASON" ]; then
        CAGE_REASON="cage health failed"
      fi
      printf '%s\n' "$CAGE_REASON" > "$STATE/cage.reason" 2>/dev/null || true
    fi
  fi
elif [ -f "$STATE/cage.reason" ]; then
  rm -f "$STATE/cage.reason"
fi
export DOLIOS_CAGE_REASON="$CAGE_REASON"
reserve=0
eval_budget=$slots
integrate_launched=0
eval_launched=0
if [ "$SUPERSEDE_ACTION" = "continue" ] && [ "$DRY" -eq 0 ] && [ -f eval/catalog-queue/queue.tsv ] && [ "$slots" -gt "${#launched[@]}" ]; then
  while IFS=$'\t' read -r n slug mode gap entry card why; do
    [ "${n:-}" = "n" ] && continue
    [ -n "${slug:-}" ] || continue
    kind=$(python3 scripts/catalog_auto_raise.py --root "$PWD" --kind "$slug" | tail -n 1)
    [ "$kind" = "integrate" ] || continue
    if launch_block_reason "$slug" "$kind" >/dev/null; then
      reserve=1
      break
    fi
  done < eval/catalog-queue/queue.tsv
fi
remaining=$((slots - ${#launched[@]}))
if [ "$remaining" -lt 0 ]; then
  remaining=0
fi
eval_budget=$remaining
if [ "$reserve" -eq 1 ] && [ "$remaining" -gt 0 ]; then
  eval_budget=$((remaining - 1))
fi
if [ "$SUPERSEDE_ACTION" = "continue" ] && [ "$DRY" -eq 0 ] && [ -f eval/catalog-queue/queue.tsv ]; then
  while IFS=$'\t' read -r n slug mode gap entry card why; do
    [ "${n:-}" = "n" ] && continue
    [ -n "${slug:-}" ] || continue
    [ "${#launched[@]}" -ge "$slots" ] && break
    kind=$(python3 scripts/catalog_auto_raise.py --root "$PWD" --kind "$slug" | tail -n 1)
    if ! check=$(launch_block_reason "$slug" "$kind"); then
      skipped+=("$slug")
      skip_notes+=("$slug"$'\t'"$check")
      continue
    fi
    # Hold one slot for a launchable integrate so a trial backlog cannot starve it.
    if [ "$kind" != "integrate" ] && [ "$reserve" -eq 1 ] && [ "$integrate_launched" -eq 0 ] && [ "$eval_launched" -ge "$eval_budget" ]; then
      continue
    fi
    marker_dir="$STATE/$kind"
    mkdir -p "$marker_dir"
    marker="$marker_dir/${slug}.dispatched"
    if ! (set -o noclobber; printf '%s\n' "loop-parent $(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$marker") 2>/dev/null; then
      skipped+=("$slug")
      skip_notes+=("$slug"$'\t'"dispatched")
      continue
    fi
    sandbox_env=()
    if [ "${check##*$'\t'}" = "security-sandbox" ]; then
      # Security scanner or guard: the I2 trial runs under sandlock.
      sandbox_env=(--setenv=DOLIOS_LANE_SANDBOX=sandlock)
    fi
    unit="dolios-lane-${kind}-${slug}"
    if [ "$kind" = "integrate" ]; then
      write_integrate_ticket "$slug" || fail "ticket write failed for $slug"
      launch_cmd=("$WT/scripts/integrate_lane.sh" --slug "$slug" --root "$WT" --ticket "$WT/tmp/TICKET-${slug}.md")
    else
      launch_cmd=("$WT/scripts/eval_lane.sh" --slug "$slug" --root "$WT" --state "$STATE/eval")
    fi
    lane_trace_env=()
    if declare -F otel_launch_setenv >/dev/null 2>&1; then
      otel_launch_setenv "$kind" "$slug"
      lane_trace_env=("${OTEL_LAUNCH_ENV[@]+"${OTEL_LAUNCH_ENV[@]}"}")
    fi
    if ! "$SYSTEMD_RUN" --user --collect --unit="$unit" --property=Nice=10 \
      --working-directory="$WT" \
      --setenv=DOLIOS_LANE_FROM_LOOP=1 \
      --setenv=DOLIOS_LOOP_STATE="$STATE" \
      --setenv=DOLIOS_LOOP_REPO="$REPO" \
      --setenv=DOLIOS_GROK_BIN="${DOLIOS_GROK_BIN:-grok}" \
      "${lock_env[@]+"${lock_env[@]}"}" \
      "${cloud_env[@]+"${cloud_env[@]}"}" \
      "${ops_env[@]+"${ops_env[@]}"}" \
      "${sandbox_env[@]+"${sandbox_env[@]}"}" \
      "${lane_trace_env[@]+"${lane_trace_env[@]}"}" \
      "${launch_cmd[@]}"; then
      fail "systemd-run failed for $slug"
    fi
    launched+=("$slug")
    if [ "$kind" = "integrate" ]; then
      integrate_launched=1
    else
      eval_launched=$((eval_launched + 1))
      if evq_legacy_open "$slug"; then
        skip_notes+=("$slug"$'\t'"legacy-evq-no-verdict")
      fi
    fi
    started=$((started + 1))
    printf '%s\n' "$started" > "$counter"
    if [ "$started" -ge 20 ]; then
      printf '%s\n' "daily cap 20" > "$STATE/QUOTA_STOP.auto"
      status_name=quota
      break
    fi
  done < eval/catalog-queue/queue.tsv
fi

if [ "${#launched[@]}" -gt 0 ]; then
  DOLIOS_LAUNCHED=$(json_list "${launched[@]}")
else
  DOLIOS_LAUNCHED="[]"
fi
if [ "${#skipped[@]}" -gt 0 ]; then
  DOLIOS_SKIPPED=$(json_list "${skipped[@]}")
else
  DOLIOS_SKIPPED="[]"
fi
if [ "${#skip_notes[@]}" -gt 0 ]; then
  DOLIOS_SKIP_REASONS=$(printf '%s\n' "${skip_notes[@]}" | python3 -c '
import json, sys
rows = []
for line in sys.stdin:
    line = line.rstrip("\n")
    if not line or "\t" not in line:
        continue
    slug, reason = line.split("\t", 1)
    rows.append({"slug": slug, "reason": reason})
print(json.dumps(rows))
')
  needs=$(needs_file)
  if [ -f "$needs" ]; then
    appended=0
    for note in "${skip_notes[@]}"; do
      slug=${note%%$'\t'*}
      reason=${note#*$'\t'}
      case "$reason" in
        cage-down:*)
          if ! awk -F '\t' -v slug="$slug" 'NR > 1 && $1 == slug && $2 == "cage-down" { found=1 } END { exit found ? 0 : 1 }' "$needs"; then
            printf '%s\tcage-down\t%s\t-\t-\n' "$slug" "$reason" >> "$needs"
            appended=1
          fi
          ;;
      esac
    done
    if [ "$appended" -eq 1 ]; then
      DOLIOS_NEEDS_CHANGED=1
    fi
  fi
fi
if [ -n "${CAGE_REASON:-}" ]; then
  DOLIOS_CAGE=$CAGE_REASON
elif [ -f "$STATE/cage.reason" ]; then
  DOLIOS_CAGE=$(head -n 1 "$STATE/cage.reason" || true)
fi
export DOLIOS_SKIP_REASONS DOLIOS_CAGE
if [ "${#applied[@]}" -gt 0 ]; then
  DOLIOS_APPLIED=$(json_list "${applied[@]}")
else
  DOLIOS_APPLIED="[]"
fi
if [ "${#raised[@]}" -gt 0 ]; then
  DOLIOS_RAISED=$(json_list "${raised[@]}")
else
  DOLIOS_RAISED="[]"
fi
if [ "${#refused[@]}" -gt 0 ]; then
  refused_json=$(json_list "${refused[@]}")
else
  refused_json="[]"
fi
if [ "${#apply_refused[@]}" -gt 0 ]; then
  apply_json=$(json_list "${apply_refused[@]}")
else
  apply_json="[]"
fi
# Drop a slug this tick auto-raised. Keep each remaining slug once.
# apply_refused keeps every apply failure, including one that was raised.
filtered=$(python3 -c '
import json, sys
raised = set(json.loads(sys.argv[1]))
seen = []
for slug in json.loads(sys.argv[2]):
    if slug in raised or slug in seen:
        continue
    seen.append(slug)
apply_seen = []
for slug in json.loads(sys.argv[3]):
    if slug not in apply_seen:
        apply_seen.append(slug)
sys.stdout.write(json.dumps(seen) + "\n" + json.dumps(apply_seen) + "\n")
' "$DOLIOS_RAISED" "$refused_json" "$apply_json")
DOLIOS_REFUSED=$(printf '%s\n' "$filtered" | awk 'NR==1')
DOLIOS_APPLY_REFUSED=$(printf '%s\n' "$filtered" | awk 'NR==2')
export DOLIOS_LAUNCHED DOLIOS_SKIPPED DOLIOS_APPLIED DOLIOS_RAISED DOLIOS_REFUSED DOLIOS_APPLY_REFUSED
export DOLIOS_STARTED_TODAY="$started"
export DOLIOS_SLOTS="$slots"
export DOLIOS_ORIGIN_MAIN
DOLIOS_ORIGIN_MAIN=$(git rev-parse origin/main 2>/dev/null || true)
export DOLIOS_ORIGIN_MAIN
write_status "$status_name"
python3 -c 'import sys; from pathlib import Path; sys.path.insert(0, str(Path("'"$SCRIPT_DIR"'").resolve().parent)); from dolioslib.model_choice import print_compare_reminder; print_compare_reminder()' || true
printf '%s\n' "status=${status_name}"
exit 0
