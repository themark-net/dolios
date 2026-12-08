#!/bin/bash
# Drive one I2-to-I3 integration lane. No pull requests.
#
# If tmp/integrate/<slug>.dispatched already exists, a second start exits 2
# before fetch, worktree, grok, or push. Otherwise the stage card, the
# exclusions file, and park files are read first. The marker is created only
# when integration_stage is I2, the slug is not listed in
# eval/catalog-queue/exclusions.tsv, and no <slug>.parked file exists.
# A refusal writes no marker and deletes none. A lost race on the create
# exits 2. Every land attempt rebuilds on fresh origin/main (never a text
# merge of data/stages/*.json; the card is always main's card re-derived by
# catalog_apply_verdict, bound to this land) and fast-forwards; one more
# retry after a land failure. Park instead of pushing when a later step
# fails; "land failed" is mirrored to $DOLIOS_LOOP_STATE/integrate so the
# loop's park-retry can re-open it. No receipt rides the land commit. After
# the land, an unchanged run-on-main.sh or scripts/integrate_main_check.py
# (pinned, sandboxed) writes the receipt bound to the landed SHA + a nonce.
#
#   scripts/integrate_lane.sh --slug <slug> [--root DIR] [--date MMDD] [--ticket FILE]
#   scripts/integrate_lane.sh --dry-run --slug <slug> [--root DIR]
#
# --dry-run prints one line and exits before the card check, the dispatch
# marker, fetch, Grok, apply, and the push. It does not take the model lock.
# The line names each skip. Do not run the default path against the real
# origin from a test. Pass --root.

set -euo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=lane_git_env.sh
. "$SCRIPT_DIR/lane_git_env.sh"
lane_git_scrub_env
# shellcheck source=lane_prefetch.sh
. "$SCRIPT_DIR/lane_prefetch.sh"
DEFAULT_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
GATE_CLOUD_ROOT="${GATE_CLOUD_ROOT:-$DEFAULT_ROOT}"
# shellcheck source=gate_cloud_call.sh
if [ -f "$SCRIPT_DIR/gate_cloud_call.sh" ]; then
  . "$SCRIPT_DIR/gate_cloud_call.sh"
elif [ -f "$GATE_CLOUD_ROOT/scripts/gate_cloud_call.sh" ]; then
  . "$GATE_CLOUD_ROOT/scripts/gate_cloud_call.sh"
else
  printf '%s\n' "gate_cloud_call.sh missing" >&2
  exit 1
fi

# dcg classifies argv and does not run it. Exit 126 denies.
# sandlock and llama-cpp-ngram-mod add their own checks beside this one.
dcg_check() {
  # Missing guard.sh cannot apply the built-in denylist, which lives in that
  # file. Say so and let the command run. A missing dcg binary is different:
  # guard.sh still denies that list.
  local guard="$SCRIPT_DIR/integrations/dcg/guard.sh"
  if [ ! -f "$guard" ]; then
    printf '%s\n' "dcg-fallback: guard.sh missing; built-in denylist not applied; command unchanged" >&2
    return 0
  fi
  bash "$guard" "$@"
}

run_checked() {
  dcg_check "$@" || return $?
  "$@"
}

ROOT=""
SLUG=""
DATE=""
TICKET=""
DRY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --slug)
      SLUG=${2:-}
      shift 2
      ;;
    --root)
      ROOT=${2:-}
      shift 2
      ;;
    --date)
      DATE=${2:-}
      shift 2
      ;;
    --ticket)
      TICKET=${2:-}
      shift 2
      ;;
    --dry-run)
      DRY=1
      shift
      ;;
    --yes)
      export DOLIOS_CLOUD_YES=1
      shift
      ;;
    --max-usd)
      export DOLIOS_CLOUD_MAX_USD=${2:-}
      shift 2
      ;;
    *)
      printf '%s\n' "unknown arg: $1" >&2
      exit 1
      ;;
  esac
done

if [ -z "$SLUG" ]; then
  printf '%s\n' "missing --slug" >&2
  exit 1
fi
if ! printf '%s\n' "$SLUG" | grep -E -q '^[a-z0-9][a-z0-9-]*$'; then
  printf '%s\n' "bad slug: $SLUG" >&2
  exit 1
fi
if [ -z "$ROOT" ]; then
  ROOT=$DEFAULT_ROOT
fi
if [ -z "$DATE" ]; then
  DATE=$(date -u +%m%d)
fi
if ! printf '%s\n' "$DATE" | grep -E -q '^[0-9]{4}$'; then
  printf '%s\n' "bad date: $DATE" >&2
  exit 1
fi
if [ "$DRY" = "1" ]; then
  printf '%s\n' "dry-run slug=${SLUG} skip-card skip-marker skip-fetch skip-grok skip-apply skip-push"
  exit 0
fi
if [ -f "$SCRIPT_DIR/otel_span.sh" ]; then
  # shellcheck disable=SC1091
  . "$SCRIPT_DIR/otel_span.sh"
  otel_span_begin "integrate-lane" \
    "dolios.lane_id=integrate-${SLUG}" \
    "dolios.job_id=integrate-${SLUG}" \
    "dolios.parent_lane=${DOLIOS_PARENT_LANE:-}" \
    dolios.task_class=integrate \
    dolios.route=cloud \
    dolios.iteration=0 \
    llm.provider=xai \
    llm.model_name=grok
fi

# run-on-main runs from a throwaway detached worktree (MC_EXPORT), never the
# lane worktree. It is removed here on any exit; a SIGKILL leaves only a temp
# dir and a prunable worktree entry, swept at the next start.
MC_EXPORT=""
mc_export_cleanup() {
  [ -n "$MC_EXPORT" ] || return 0
  if [ -d "$MC_EXPORT/wt" ]; then
    git -C "$ROOT" worktree remove --force "$MC_EXPORT/wt" >/dev/null 2>&1 || true
  fi
  rm -rf -- "$MC_EXPORT"
  git -C "$ROOT" worktree prune >/dev/null 2>&1 || true
  MC_EXPORT=""
}
lane_exit_trap() {
  local status=$?
  mc_export_cleanup
  if declare -F otel_lane_trap >/dev/null; then
    # otel_lane_trap reads $? and exits with it.
    (exit "$status") && otel_lane_trap || otel_lane_trap
  fi
  exit "$status"
}
trap 'lane_exit_trap' EXIT

MARK_DIR="$ROOT/tmp/integrate"
MARKER="$MARK_DIR/${SLUG}.dispatched"
PARKED="$MARK_DIR/${SLUG}.parked"
DONE="$MARK_DIR/${SLUG}.done"
LANDED="$MARK_DIR/LANDED_${SLUG}"
PROGRESS="$MARK_DIR/progress.md"
WT="$MARK_DIR/wt/${SLUG}"
BRANCH="bot/integrate-${SLUG}-${DATE}"

# Remove a leftover lane worktree only when it is provably ours and empty of
# anything not in git: WT is not a link, its realpath is $MARK_DIR/wt/<slug>,
# git lists exactly that path as a worktree, its branch is
# bot/integrate-<slug>-<MMDD>, and status (untracked and ignored too) is
# empty. Anything else is left alone and the lane parks on it.
remove_stale_wt() {
  [ -e "$WT" ] || return 0
  [ ! -L "$WT" ] || return 1
  local real want listed br
  real=$(realpath -e -- "$WT" 2>/dev/null) || return 1
  want="$(realpath -e -- "$MARK_DIR/wt" 2>/dev/null)/${SLUG}" || return 1
  [ "$real" = "$want" ] || return 1
  listed=$(lane_git -C "$ROOT" worktree list --porcelain 2>/dev/null | awk -v w="worktree $real" '$0==w{f=1;next} f&&/^branch /{print $2; exit} /^$/{f=0}')
  [ -n "$listed" ] || return 1
  br=${listed#refs/heads/}
  [[ "$br" =~ ^bot/integrate-${SLUG//./\\.}-[0-9]{4}$ ]] || return 1
  # Ignored-only leftovers (pycache, tmp/ notes) are archived, then removed;
  # tracked or unignored untracked dirt still refuses (the lane parks).
  local cls
  cls=$(python3 "$SCRIPT_DIR/stale_wt_archive.py" --wt "$real" --classify 2>/dev/null || printf error)
  case "$cls" in
    clean) ;;
    ignored)
      local adir="$MARK_DIR"
      [ -z "${DOLIOS_LOOP_STATE:-}" ] || adir="$DOLIOS_LOOP_STATE/integrate"
      python3 "$SCRIPT_DIR/stale_wt_archive.py" --wt "$real" --slug "$SLUG" --archive-dir "$adir" >&2 || return 1 ;;
    *) return 1 ;;
  esac
  # No --force: git re-checks dirt at removal (ignored files do not block).
  lane_git -C "$ROOT" worktree remove "$real" >/dev/null 2>&1 || return 1
  printf '%s\n' "$br"
}

# Loop state mirrors go through state_write.py (no-follow temp + rename).
state_write() {
  python3 "$SCRIPT_DIR/state_write.py" "$1" "$2" 2>/dev/null
}

# Loop retry handshake. The loop runs this lane with --root at its own
# worktree, so the lane's markers live under $ROOT/tmp/integrate while
# catalog_park_retry.py reads $DOLIOS_LOOP_STATE/integrate. A "land failed" park
# is mirrored there (see park_exit). When park-retry has re-opened it (the
# mirror is renamed and <slug>.retry-count is n), archive this lane's own
# stale park and marker so the relaunch runs instead of exiting 2 forever.
if [ -n "${DOLIOS_LOOP_STATE:-}" ] && [ -f "$PARKED" ] && [ -f "$MARKER" ]; then
  loop_park="$DOLIOS_LOOP_STATE/integrate/${SLUG}.parked"
  retry_n=$(tr -cd '0-9' < "$DOLIOS_LOOP_STATE/integrate/${SLUG}.retry-count" 2>/dev/null || true)
  if [ -n "$retry_n" ] && [ ! -e "$loop_park" ] && [ ! -e "$PARKED.$retry_n" ]; then
    mv "$PARKED" "$PARKED.$retry_n"
    rm -f "$MARKER"
    remove_stale_wt >/dev/null || true
  fi
fi

# Second start: no git and no grok. Leave the marker bytes alone.
if [ -f "$MARKER" ]; then
  printf '%s\n' "already dispatched: $SLUG" >&2
  exit 2
fi

# Refuse before the marker. A miss writes nothing and deletes nothing.
if ! python3 - "$ROOT" "$SLUG" "$MARK_DIR" "$DEFAULT_ROOT" <<'PY'
import json
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
slug = sys.argv[2]
mark_dir = Path(sys.argv[3])
repo = sys.argv[4]
sys.path.insert(0, repo)
from scripts.catalog_eval_queue import QueueError, exclusion_reason


def refuse(msg):
    sys.stderr.write(msg + "\n")
    raise SystemExit(1)


card_path = root / "data" / "stages" / f"{slug}.json"
if not card_path.is_file():
    refuse(f"not I2: {slug} missing-card")
try:
    card = json.loads(card_path.read_text(encoding="utf-8"))
except (OSError, UnicodeError, json.JSONDecodeError):
    refuse(f"not I2: {slug} malformed-card")
if not isinstance(card, dict):
    refuse(f"not I2: {slug} malformed-card")
stage = card.get("integration_stage")
if stage != "I2":
    shown = stage if isinstance(stage, str) else "missing"
    refuse(f"not I2: {slug} stage={shown}")

park_files = [mark_dir / f"{slug}.parked"]
loop = os.environ.get("DOLIOS_LOOP_STATE", "").strip()
if loop:
    park_files.append(Path(loop) / "integrate" / f"{slug}.parked")
for path in park_files:
    if path.is_file():
        refuse(f"parked: {slug}")

try:
    reason = exclusion_reason(root, slug)
except QueueError as exc:
    refuse(f"excluded: {slug} {exc}")
if reason:
    refuse(f"excluded: {slug}")
PY
then
  exit 1
fi

mkdir -p "$MARK_DIR"
if ! (set -o noclobber; printf '%s\n' "pid $$" > "$MARKER") 2>/dev/null; then
  printf '%s\n' "already dispatched: $SLUG" >&2
  exit 2
fi

progress() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$PROGRESS"
}

park_exit() {
  local reason="$1"
  local code="${2:-1}"
  printf '%s\n' "$reason" > "$PARKED"
  # Nothing landed yet: no main check is owed, so no phantom recheck from a
  # stale pending marker. After the land, a park keeps the marker: main has
  # this land's code and the tick recheck must still run its check.
  if [ -n "${DOLIOS_LOOP_STATE:-}" ] && [ "${MAIN_LANDED:-0}" -eq 0 ]; then
    rm -f -- "$DOLIOS_LOOP_STATE/integrate/${SLUG}.main-check-pending"
  fi
  # Mirror a land failure where catalog_park_retry.py looks, so the loop's
  # capped, backed-off retry can re-open it (it never saw lane-root parks).
  if [ "$reason" = "land failed" ] && [ -n "${DOLIOS_LOOP_STATE:-}" ]; then
    state_write "$DOLIOS_LOOP_STATE/integrate/${SLUG}.parked" "$reason" || true
  fi
  progress "$SLUG parked: $reason"
  printf '%s\n' "parked: $reason" >&2
  exit "$code"
}

if [ -f "$ROOT/tmp/STOP" ]; then
  park_exit "STOP file" 0
fi

progress "$SLUG start"

if [ -n "$TICKET" ]; then
  ticket=$TICKET
elif [ -f "$ROOT/tmp/TICKET-${SLUG}.md" ]; then
  ticket=$ROOT/tmp/TICKET-${SLUG}.md
elif [ -n "${DOLIOS_OPS_ROOT:-}" ] && [ -f "$DOLIOS_OPS_ROOT/docs/ops/integrate/tickets/${SLUG}.md" ]; then
  # Lane tickets are operator prose and live in the private ops checkout.
  ticket=$DOLIOS_OPS_ROOT/docs/ops/integrate/tickets/${SLUG}.md
elif [ -f "$ROOT/docs/ops/integrate/tickets/${SLUG}.md" ]; then
  ticket=$ROOT/docs/ops/integrate/tickets/${SLUG}.md
else
  park_exit "missing ticket"
fi
if [ ! -f "$ticket" ]; then
  park_exit "missing ticket"
fi

# Leftovers of a killed main-check export for this root and slug (this lane
# holds the slug's dispatch marker, so none of them is live).
MC_TAG="dolios-mc-${SLUG}-$(printf '%s' "$ROOT" | sha256sum | cut -c1-8)"
for stale in "${TMPDIR:-/tmp}/${MC_TAG}".*; do
  [ -d "$stale" ] && [ ! -L "$stale" ] && [ -O "$stale" ] || continue
  git -C "$ROOT" worktree remove --force "$stale/wt" >/dev/null 2>&1 || true
  rm -rf -- "$stale"
done
git -C "$ROOT" worktree prune >/dev/null 2>&1 || true
run_checked git -C "$ROOT" fetch origin >&2 || park_exit "git fetch failed"
# Main before this lane: run-on-main.sh runs only if it is byte-identical to
# this copy. LAND_NONCE binds the main-check receipt to this land.
PRE_MAIN=$(lane_git_checked -C "$ROOT" rev-parse origin/main) || park_exit "git fetch failed"
LAND_NONCE=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
MAIN_LANDED=0
BOUND_SHA=none
mkdir -p "$MARK_DIR/wt"
if [ -e "$WT" ]; then
  head=$(lane_git -C "$WT" rev-parse --abbrev-ref HEAD 2>/dev/null || true)
  if [ "$head" != "$BRANCH" ]; then
    # A retry on a later day has a new date-suffixed branch. A clean leftover
    # worktree from the old branch is removed; its branch ref (and commits)
    # stay. Dirt, untracked or ignored files, a link, or a path git does not
    # list as ours: left alone, and the lane parks below.
    if old=$(remove_stale_wt); then
      progress "$SLUG removed clean stale worktree for $old (branch kept)"
    fi
  fi
fi
if [ -e "$WT" ]; then
  head=$(lane_git -C "$WT" rev-parse --abbrev-ref HEAD 2>/dev/null || true)
  if [ "$head" != "$BRANCH" ]; then
    park_exit "worktree path exists"
  fi
  if ! python3 "$SCRIPT_DIR/lane_path_guard.py" --commit-allowlist --kind integrate --slug "$SLUG" --wt "$WT" > "$MARK_DIR/${SLUG}.allow" 2>&1; then
    park_exit "worktree path exists"
  fi
elif lane_git -C "$ROOT" rev-parse --verify -q "refs/heads/$BRANCH" >/dev/null 2>&1; then
  run_checked git -C "$ROOT" worktree add "$WT" "$BRANCH" >&2 || park_exit "worktree add failed"
else
  run_checked git -C "$ROOT" worktree add -b "$BRANCH" "$WT" origin/main >&2 || park_exit "worktree add failed"
fi
progress "$SLUG worktree $BRANCH"
skill_reads=""
for skill_name in catalog-intake-dedupe catalog-eval-lane catalog-integrate-lane catalog-apply-and-ceiling catalog-loop-operator; do
  skill_rel="bootstrap/grok-cli/skills/${skill_name}/SKILL.md"
  if [ -f "$WT/$skill_rel" ]; then
    skill_sha=$(lane_git -C "$WT" hash-object "$skill_rel")
  else
    skill_sha="missing"
  fi
  progress "skill=${skill_name} sha=${skill_sha}"
  skill_reads="${skill_reads}Read ${skill_rel}."$'\n'
done

(
  cd "$WT"
  python3 scripts/catalog_check.py
) || park_exit "catalog_check failed"
progress "$SLUG catalog_check ok"

(
  cd "$WT"
  python3 scripts/grill_ticket.py "$ticket"
) || park_exit "grill failed"
progress "$SLUG grill ok"

run_grok() {
  local label="$1"
  local prompt="$2"
  local log="$MARK_DIR/${SLUG}-${label}.log"
  local try=1
  local rc=0
  gate_cloud_call --prompt-file "$prompt" >"$log" 2>&1
  rc=$?
  cat "$log" >&2 || true
  if [ "$rc" -ne 0 ]; then
    progress "$SLUG grok $label skipped (\$0 spend)"
    return "$rc"
  fi
  while [ "$try" -le 3 ]; do
    if declare -F otel_span_begin >/dev/null 2>&1; then
      otel_span_begin "grok-${label}" kind=AGENT \
        "dolios.lane_id=integrate-${SLUG}" \
        "dolios.job_id=integrate-${SLUG}" \
        "dolios.parent_lane=${DOLIOS_PARENT_LANE:-}" \
        dolios.task_class=integrate \
        dolios.route=cloud \
        "dolios.iteration=${try}" \
        llm.provider=xai \
        llm.model_name=grok
    fi
    set +e
    (
      cd "$WT"
      run_checked bash "$SCRIPT_DIR/model_lock.sh" python3 "$SCRIPT_DIR/lane_cage.py" grok --kind integrate --wt "$WT" --quarantine-slug "$SLUG" --prompt "$prompt" --grok "${DOLIOS_GROK_BIN:-grok}"
    ) >"$log" 2>&1
    rc=$?
    set -e
    if declare -F otel_ingest_bg >/dev/null 2>&1; then
      otel_ingest_bg "$log" || true
    fi
    if declare -F otel_span_end >/dev/null 2>&1; then
      otel_span_end "$rc" || true
    fi
    if [ "$rc" -eq 0 ]; then
      progress "$SLUG grok $label ok"
      return 0
    fi
    if [ "$rc" -eq 2 ] && grep -q '^lane-cage: copy-back refused' "$log"; then
      progress "$SLUG grok $label: copy-back refused"
      tail -n 5 "$log" >&2 || true
      return 6
    fi
    if [ "$rc" -eq 2 ] && grep -q '^lane-cage: ' "$log"; then
      progress "$SLUG grok $label: lane cage unavailable"
      tail -n 5 "$log" >&2 || true
      return 5
    fi
    progress "$SLUG grok $label attempt $try failed"
    try=$((try + 1))
  done
  tail -n 40 "$log" >&2 || true
  return 1
}

# systemd-run used to inherit catalog-loop WorkingDirectory=%h, and
# quarantine_clone refuses a default root under $HOME. Always prefetch
# from the worktree, even when started elsewhere.
prefetch_cwd=$PWD
cd "$WT" || park_exit "worktree missing"
lane_host_prefetch "$SLUG" "$WT/data/stages/${SLUG}.json"
cd "$prefetch_cwd" || park_exit "restore cwd failed"
impl="$MARK_DIR/${SLUG}-implement.prompt"
review="$MARK_DIR/${SLUG}-review.prompt"
preamble=$(python3 "$SCRIPT_DIR/../dolioslib/untrusted_text.py" preamble) || park_exit "preamble failed"
{
  printf '%s\n\n' "$preamble"
  printf '%s\n' "$skill_reads"
  printf '%s\n' "$PREFETCH_NOTE"
  printf '%s\n' "Follow those skills, then tmp/TICKET-${SLUG}.md."
  printf '%s\n' "Ticket path: $ticket"
  printf '%s\n' "Write notes, traces, and raw logs under tmp/ops/eval/integrate/${SLUG}/ (gitignored; the lane moves them to the private ops checkout). Commit JSON (VERDICT.json, receipt.json, wiring.json) and the stage card. Do not add new shell or python runners. Evidence items use typed prefixes path:, probe:, make:, or receipt:. No home paths or names."
  printf '\n'
  cat "$ticket"
} > "$impl"
{
  printf '%s\n\n' "$preamble"
  printf '%s\n' "Self-review the integration diff. Fix correctness, scope, secrets, and tests. Do not push."
  printf '%s\n' "$PREFETCH_NOTE"
  printf '%s\n' "$skill_reads"
  printf '%s\n' "Follow those skills, then tmp/TICKET-${SLUG}.md."
  printf '%s\n' "Ticket path: $ticket"
} > "$review"

run_grok implement "$impl" || {
  rc=$?
  if [ "$rc" -eq 4 ]; then park_exit "cloud cost gate skipped (\$0 spend)"; fi
  if [ "$rc" -eq 6 ]; then park_exit "copy-back refused"; fi
  if [ "$rc" -eq 5 ]; then park_exit "lane cage unavailable (no unconfined fallback)"; fi
  park_exit "grok implement failed$(lane_permission_note "$SLUG")"
}
if [ -f "$ROOT/tmp/STOP" ] || [ -f "$WT/tmp/STOP" ]; then
  park_exit "STOP file" 0
fi
run_grok review "$review" || {
  rc=$?
  if [ "$rc" -eq 4 ]; then park_exit "cloud cost gate skipped (\$0 spend)"; fi
  if [ "$rc" -eq 6 ]; then park_exit "copy-back refused"; fi
  if [ "$rc" -eq 5 ]; then park_exit "lane cage unavailable (no unconfined fallback)"; fi
  park_exit "grok self-review failed$(lane_permission_note "$SLUG")"
}
if [ -f "$ROOT/tmp/STOP" ] || [ -f "$WT/tmp/STOP" ]; then
  park_exit "STOP file" 0
fi

# Expected integrate artifacts are committed here. Park only unexpected dirt.
if ! python3 "$SCRIPT_DIR/lane_path_guard.py" --commit-allowlist --kind integrate --slug "$SLUG" --wt "$WT" > "$MARK_DIR/${SLUG}.allow" 2>&1; then
  cat "$MARK_DIR/${SLUG}.allow" >&2 || true
  park_exit "dirty worktree after grok"
fi

# Fix 2: the lane's commits must stay inside its own slug's data. Anything
# else goes to the full Tester + Reviewer gate. This runs before the driver
# executes anything from the worktree on the host.
path_guard() {
  python3 "$SCRIPT_DIR/lane_path_guard.py" --kind integrate --slug "$SLUG" --wt "$WT" > "$MARK_DIR/${SLUG}.paths" 2>&1
}
set +e
path_guard
pg_rc=$?
set -e
if [ "$pg_rc" -ne 0 ]; then
  cat "$MARK_DIR/${SLUG}.paths" >&2 || true
  if [ "$pg_rc" -eq 3 ]; then
    park_exit "path allowlist: full gate needed ($(grep -c 'full gate' "$MARK_DIR/${SLUG}.paths") path(s), see ${SLUG}.paths)"
  fi
  park_exit "path guard failed"
fi
progress "$SLUG path guard ok"

# Operator records (prose report, traces, raw logs) go to the private ops
# checkout. Public keeps the scrubbed VERDICT, receipt, probe, and fixtures.
if ! python3 "$SCRIPT_DIR/lane_ops_sync.py" --worktree "$WT" --subdir "eval/integrate/${SLUG}" --label "integrate ${SLUG}" >"$MARK_DIR/${SLUG}.ops" 2>&1; then
  cat "$MARK_DIR/${SLUG}.ops" >&2 || true
  park_exit "public guard failed"
fi
progress "$SLUG ops $(tail -n 1 "$MARK_DIR/${SLUG}.ops" 2>/dev/null)"

sanity() {
  local rel suffix changed
  changed=$(lane_git_checked -C "$WT" diff --name-only --diff-filter=ACMR origin/main...HEAD) || return 1
  while IFS= read -r rel; do
    [ -n "$rel" ] || continue
    [ -f "$WT/$rel" ] || continue
    suffix=${rel##*.}
    case "$suffix" in
      py)
        python3 -m py_compile "$WT/$rel" || return 1
        ;;
      sh)
        bash -n "$WT/$rel" || return 1
        ;;
      json|yml|yaml)
        python3 - "$WT/$rel" <<'PY' || return 1
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
suf = path.suffix.lower()
if suf == ".json":
    json.loads(text)
    raise SystemExit(0)
try:
    import yaml
except ImportError:
    yaml = None
if yaml is not None:
    loaded = yaml.safe_load(text)
    if loaded is None and text.strip():
        raise SystemExit("yaml: empty document")
    raise SystemExit(0)
body = text.lstrip()
if body.startswith("{") or body.startswith("["):
    raise SystemExit("yaml flow document needs PyYAML")
for n, line in enumerate(text.splitlines(), 1):
    raw = line.split("#", 1)[0].rstrip()
    if not raw.strip():
        continue
    item = raw.lstrip()
    if item.startswith("- ") or item == "-":
        continue
    if ":" not in item:
        raise SystemExit("yaml:%s: expected key" % n)
raise SystemExit(0)
PY
        ;;
    esac
  done <<< "$changed"
}

# The land commit carries no receipt. Whatever is at
# eval/integrate/<slug>/receipt.json (the agent's own, or an older main-run
# one already on main) is removed here; after the land, run-on-main.sh or the
# registry main check writes this land's receipt, bound to the landed SHA and
# LAND_NONCE. A failed or missing check therefore leaves no receipt on main.
lane_receipt="eval/integrate/${SLUG}/receipt.json"
if lane_git -C "$WT" cat-file -e "HEAD:$lane_receipt" 2>/dev/null; then
  run_checked git -C "$WT" rm -q -- "$lane_receipt" >&2 || park_exit "receipt drop failed"
  run_checked git -C "$WT" commit -q -m "lane: drop the receipt; the main check writes this land's" >&2 || park_exit "receipt drop failed"
  progress "$SLUG dropped receipt before land"
fi

sanity || park_exit "sanity failed"
progress "$SLUG sanity ok"

(
  cd "$WT"
  python3 scripts/catalog_check.py
) || park_exit "catalog_check failed"
(
  cd "$WT"
  python3 scripts/check_no_encoded_payloads.py
) || park_exit "encoded payload check failed"

sel="$MARK_DIR/${SLUG}-select.json"
# Three-dot, not `git diff origin/main HEAD`. A lane that is behind main
# must not select files that only changed on main (that forces mode full).
if ! select_list=$(lane_git_checked -C "$WT" diff --name-only --diff-filter=ACMR origin/main...HEAD); then
  park_exit "test_select failed"
fi
select_paths=()
while IFS= read -r rel; do
  [ -n "$rel" ] || continue
  select_paths+=("$rel")
done <<< "$select_list"
if [ "${#select_paths[@]}" -eq 0 ]; then
  printf '%s\n' '{"mode":"none","reason":"lane commits do not change files","modules":[],"changed":[],"source":"lane"}' > "$sel"
else
  (
    cd "$WT"
    python3 scripts/test_select.py --paths "${select_paths[@]}"
  ) > "$sel" || park_exit "test_select failed"
fi
modules=()
while IFS= read -r line; do
  [ -n "$line" ] || continue
  modules+=("$line")
done < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("\n".join(d.get("modules") or []))' "$sel")
mode=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("mode",""))' "$sel")
progress "$SLUG test_select mode=$mode modules=${#modules[@]}"
if [ "${#modules[@]}" -gt 0 ]; then
  (
    cd "$WT"
    # The cage's private object store env would leak into every repo a test
    # creates: `git init --bare` then has no objects dir and pushes fail. The
    # lane commit is already copied to the common store, so plain reads work.
    python3 "$SCRIPT_DIR/lane_cage.py" exec --wt "$WT" -- env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES python3 scripts/run_tests.py "${modules[@]}"
  ) || park_exit "run_tests failed"
fi

# Land on fresh main. A stage card (data/stages/*.json) is never merged as
# text: main's ledger rows and the lane's rows append at the same spot, so a
# rebase conflicts (arize-phoenix 2026-12-06, a69e9b23 vs 981f1f76). Rebuild
# instead: start from origin/main, take the lane's own non-card paths as they
# are on the lane commit, and re-derive the card with catalog_apply_verdict
# on main's current card. Apply never lowers a stage, so this cannot demote.
reapply_card() {
  local verdict="$WT/eval/integrate/${SLUG}/VERDICT.json"
  local card="$WT/data/stages/${SLUG}.json"
  [ -f "$verdict" ] && [ -f "$card" ] || return 0
  # A refusal still writes its ledger row on main's card. Either way the card
  # is main's card plus at most one structural change.
  python3 "$SCRIPT_DIR/catalog_apply_verdict.py" --root "$WT" --card "$card" --verdict "$verdict" \
    --bind-land "${BOUND_SHA}:${LAND_NONCE}" >>"$MARK_DIR/${SLUG}.reapply" 2>&1 || true
}

drop_unbound_receipt() {
  local rel="eval/integrate/${SLUG}/receipt.json"
  [ -e "$WT/$rel" ] || [ -L "$WT/$rel" ] || return 0
  if [ "$BOUND_SHA" != none ] && [ ! -L "$WT/$rel" ] && python3 - "$WT/$rel" "$LAND_NONCE" <<'PY'
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):
    raise SystemExit(1)
raise SystemExit(0 if isinstance(doc, dict) and doc.get("land_nonce") == sys.argv[2] else 1)
PY
  then
    return 0
  fi
  run_checked git -C "$WT" rm -q -f --ignore-unmatch -- "$rel" >&2 || rm -f -- "$WT/$rel"
  rm -f -- "$WT/$rel"
  progress "$SLUG dropped a receipt that is not this land's"
}

rebuild_on_main() {
  local lane_sha="$1" base changed rel card_changed=0
  base=$(lane_git_checked -C "$WT" merge-base origin/main "$lane_sha") || return 1
  changed=$(lane_git_checked -C "$WT" diff --name-only --no-renames "$base" "$lane_sha") || return 1
  run_checked git -C "$WT" checkout -q -B "$BRANCH" origin/main >&2 || return 1
  while IFS= read -r rel; do
    [ -n "$rel" ] || continue
    case "$rel" in
      data/stages/*.json) card_changed=1; continue ;;
    esac
    if lane_git -C "$WT" cat-file -e "${lane_sha}:${rel}" 2>/dev/null; then
      run_checked git -C "$WT" checkout -q "$lane_sha" -- "$rel" >&2 || return 1
    else
      run_checked git -C "$WT" rm -q --ignore-unmatch -- "$rel" >&2 || return 1
    fi
  done <<< "$changed"
  # Only this land's bound receipt may ride a land commit. A receipt main
  # gained after the fork (or any other) is removed here, so a failed or
  # missing check can never land next to an older receipt (fix-3 FU S1).
  drop_unbound_receipt
  if [ "$card_changed" -eq 1 ]; then
    reapply_card
    progress "$SLUG card re-applied on main $(lane_git -C "$WT" rev-parse --short origin/main 2>/dev/null)"
  fi
  run_checked git -C "$WT" add -A >&2 || return 1
  if ! lane_git -C "$WT" diff --cached --quiet; then
    run_checked git -C "$WT" commit -q -m "lane: commit verdict artifacts" >&2 || return 1
  fi
}

# One code path whether or not main moved: every attempt rebuilds from
# origin/main, so the landed card is always main's card plus apply (bound to
# this land), never the lane's card text. A lane that edits its own card to
# I3 with main unmoved lands main's card plus a refused-I3 ledger row.
land() {
  local lane_sha sha attempt
  lane_sha=$(lane_git_checked -C "$WT" rev-parse HEAD)
  attempt=1
  while [ "$attempt" -le 3 ]; do
    run_checked git -C "$ROOT" fetch origin >&2 || return 1
    if ! lane_git -C "$ROOT" merge-base --is-ancestor origin/main "$lane_sha"; then
      progress "$SLUG rebase attempt $attempt (rebuild on fresh main)"
    fi
    rebuild_on_main "$lane_sha" || return 1
    sha=$(lane_git_checked -C "$WT" rev-parse HEAD)
    # Re-check the allowlist on the exact commit that would land.
    path_guard || return 1
    if lane_git_checked -C "$ROOT" merge-base --is-ancestor origin/main "$sha"; then
      if run_checked git -C "$ROOT" push origin "${sha}:refs/heads/main" >&2; then
        printf '%s\n' "$sha"
        return 0
      fi
    fi
    progress "$SLUG land attempt $attempt lost the race (rebuild on fresh main)"
    attempt=$((attempt + 1))
  done
  return 1
}

# One automatic retry after a land failure: fetch fresh main and rebuild.
land_or_retry() {
  local sha
  if sha=$(land); then printf '%s\n' "$sha"; return 0; fi
  progress "$SLUG land retry on fresh main"
  run_checked git -C "$WT" rebase --abort >/dev/null 2>&1 || true
  sha=$(land) || return 1
  printf '%s\n' "$sha"
}

# A crash between this land and its main check would leave no flag: mark it
# pending first; the tick's main recheck picks up a stale pending marker.
if [ -n "${DOLIOS_LOOP_STATE:-}" ]; then
  state_write "$DOLIOS_LOOP_STATE/integrate/${SLUG}.main-check-pending" "$LAND_NONCE" \
    || park_exit "main-check pending marker refused"
fi
sha=$(land_or_retry) || park_exit "land failed"
MAIN_LANDED=1

# After the land, a trusted check writes this land's receipt at the landed
# SHA. eval/integrate/<slug>/run-on-main.sh runs (in the cage) only when it
# is byte-identical to the copy on main before this lane; a lane-added or
# lane-changed one is ignored. Its receipt must name the landed SHA and is
# then bound to LAND_NONCE. Otherwise the registry check
# (scripts/integrate_main_check.py: pinned scripts/main_checks/<slug>.py, in
# a bwrap sandbox) runs. A pass sets BOUND_SHA; anything else removes the
# receipt, flags needs-main-check or main-check-failed (the tick re-runs it
# with a 24h backoff), and the card stays where main has it.
ros_rel="eval/integrate/${SLUG}/run-on-main.sh"
receipt_script="$WT/$ros_rel"
receipt_path="$WT/eval/integrate/${SLUG}/receipt.json"
rm -f -- "$receipt_path"
ros_trusted=0
if [ -e "$receipt_script" ] || [ -L "$receipt_script" ]; then
  ros_pre=$(lane_git -C "$WT" rev-parse -q --verify "${PRE_MAIN}:${ros_rel}" 2>/dev/null || true)
  ros_now=$(lane_git -C "$WT" rev-parse -q --verify "${sha}:${ros_rel}" 2>/dev/null || true)
  if [ -n "$ros_pre" ] && [ "$ros_pre" = "$ros_now" ] && [ -f "$receipt_script" ] && [ ! -L "$receipt_script" ]; then
    ros_trusted=1
  else
    progress "$SLUG run-on-main.sh is new or changed by this lane; not run"
  fi
fi
mc_rc=0
mc_out=""
if [ "$ros_trusted" -eq 1 ]; then
  run_checked git -C "$WT" fetch origin >&2 || progress "$SLUG receipt fetch failed"
  # The script runs in a throwaway detached worktree at the landed SHA whose
  # files are the check tree: the landed tree with PRE_MAIN's copy of every
  # lane-editable path (fixtures, smoke files; integrate_main_check.py
  # --print-tree). HEAD is the landed SHA. A fresh checkout has no ignored or
  # untracked file (no planted __pycache__), bytecode is stripped anyway, and
  # the lane worktree is never touched (fix-3 FU S2, T1, Reviewer B1).
  rom_ok=0
  rom_receipt=""
  if mc_tree=$(python3 "$SCRIPT_DIR/integrate_main_check.py" --print-tree --root "$WT" --slug "$SLUG" \
        --receipt "$receipt_path" --expect-sha "$sha" --nonce "$LAND_NONCE" --pre-main "$PRE_MAIN" 2>/dev/null) \
      && MC_EXPORT=$(mktemp -d "${TMPDIR:-/tmp}/${MC_TAG}.XXXXXX") \
      && chmod 700 "$MC_EXPORT" \
      && run_checked git -C "$ROOT" -c core.hooksPath=/dev/null worktree add -q --detach "$MC_EXPORT/wt" "$sha" >&2 \
      && run_checked git -C "$MC_EXPORT/wt" read-tree -u --reset "$mc_tree" >&2; then
    find "$MC_EXPORT/wt" -path "$MC_EXPORT/wt/.git" -prune -o \( -name __pycache__ -o -name '*.pyc' -o -name '*.pyo' \) \
      -prune -exec rm -rf -- {} + 2>/dev/null || true
    rom_receipt="$MC_EXPORT/wt/eval/integrate/${SLUG}/receipt.json"
    rm -f -- "$rom_receipt"
    PYTHONDONTWRITEBYTECODE=1 PYTHONPYCACHEPREFIX=/tmp/pycache python3 "$SCRIPT_DIR/lane_cage.py" exec --wt "$MC_EXPORT/wt" -- \
      bash "$MC_EXPORT/wt/$ros_rel" "$rom_receipt" && rom_ok=1
    rm -f -- "$receipt_path"
    if [ "$rom_ok" -eq 1 ] && [ -f "$rom_receipt" ] && [ ! -L "$rom_receipt" ]; then
      mkdir -p -- "$(dirname -- "$receipt_path")"
      cp -- "$rom_receipt" "$receipt_path" || rom_ok=0
    else
      rom_ok=0
    fi
  else
    progress "$SLUG run-on-main export failed"
  fi
  mc_export_cleanup
  if [ "$rom_ok" -eq 1 ]; then
    progress "$SLUG receipt wrote"
    mc_out=$(python3 "$SCRIPT_DIR/integrate_main_check.py" --bind-existing --root "$WT" --slug "$SLUG" \
      --receipt "$receipt_path" --expect-sha "$sha" --nonce "$LAND_NONCE" 2>&1) || mc_rc=$?
  else
    mc_rc=1
    mc_out="main-check-failed: run-on-main-refused"
    rm -f -- "$receipt_path"
  fi
else
  mc_out=$(python3 "$SCRIPT_DIR/integrate_main_check.py" --root "$WT" --slug "$SLUG" \
    --receipt "$receipt_path" --expect-sha "$sha" --nonce "$LAND_NONCE" --pre-main "$PRE_MAIN" \
    --export-prefix "${MC_TAG}." 2>&1) || mc_rc=$?
fi
mc_line=$(printf '%s\n' "$mc_out" | tail -n 1)
rm -f "$MARK_DIR/${SLUG}.needs-main-check" "$MARK_DIR/${SLUG}.main-check-failed"
if [ "$mc_rc" -eq 0 ]; then
  BOUND_SHA=$sha
  progress "$SLUG main check ok at $sha"
  # The tick honors this receipt only with its nonce recorded here.
  if [ -n "${DOLIOS_LOOP_STATE:-}" ]; then
    python3 "$SCRIPT_DIR/state_write.py" --append "$DOLIOS_LOOP_STATE/integrate/land-nonces" "$SLUG $LAND_NONCE" \
      || progress "$SLUG land-nonce record refused"
  fi
else
  if [ "$mc_rc" -eq 3 ]; then mc_flag="needs-main-check"; else mc_flag="main-check-failed"; fi
  rm -f -- "$receipt_path"
  progress "$SLUG $mc_flag: $mc_line"
  printf '%s %s\n' "$sha" "$mc_line" > "$MARK_DIR/${SLUG}.${mc_flag}"
  if [ -n "${DOLIOS_LOOP_STATE:-}" ]; then
    state_write "$DOLIOS_LOOP_STATE/integrate/${SLUG}.${mc_flag}" "$sha $mc_line" \
      && rm -f -- "$DOLIOS_LOOP_STATE/integrate/${SLUG}.main-check-pending"
  fi
fi
verdict="$WT/eval/integrate/${SLUG}/VERDICT.json"
card="$WT/data/stages/${SLUG}.json"
if [ "$mc_rc" -eq 0 ] && [ -f "$verdict" ] && [ -f "$card" ] && [ -f "$receipt_path" ]; then
  apply_log="$MARK_DIR/${SLUG}.apply"
  if python3 "$SCRIPT_DIR/catalog_apply_verdict.py" --root "$WT" --card "$card" --verdict "$verdict" \
      --bind-land "${BOUND_SHA}:${LAND_NONCE}" >"$apply_log" 2>&1; then
    progress "$SLUG apply ok"
    # Commit the receipt, the receipt: item, and the stage write only when
    # apply succeeded. A refusal leaves that dirt in the worktree.
    if [ -n "$(lane_git -C "$WT" status --porcelain)" ]; then
      if ! python3 "$SCRIPT_DIR/lane_path_guard.py" --commit-allowlist --kind integrate --slug "$SLUG" --wt "$WT" >"$MARK_DIR/${SLUG}.allow2" 2>&1; then
        cat "$MARK_DIR/${SLUG}.allow2" >&2 || true
        park_exit "dirty worktree after grok"
      fi
      sha=$(land_or_retry) || park_exit "land failed"
    fi
  else
    progress "$SLUG apply refused"
  fi
fi

printf '%s\n' "$sha" > "$LANDED"
printf '%s\n' "$sha" > "$DONE"
if [ -n "${DOLIOS_LOOP_STATE:-}" ]; then
  state_write "$DOLIOS_LOOP_STATE/integrate/LANDED_${SLUG}" "$sha" || progress "$SLUG LANDED mirror refused"
  rm -f -- "$DOLIOS_LOOP_STATE/integrate/${SLUG}.main-check-pending"
fi
progress "$SLUG landed $sha"
printf '%s\n' "landed $SLUG $sha"
