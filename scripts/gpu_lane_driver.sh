#!/usr/bin/env bash
# Run operator-approved GPU and over-25 GB eval lanes one at a time.
#
#   scripts/gpu_lane_driver.sh --root WT [--state DIR] [--slugs "a b c"] [--once]
#   scripts/gpu_lane_driver.sh --check-lock
#   scripts/gpu_lane_driver.sh --gpu-preflight
#
# --check-lock exits 75 when DOLIOS_MODEL_LOCK_HELD=1 and names DOLIOS_TOOL.
# --gpu-preflight exits 0 when the GPU is under the busy cap and free RAM
# meets the floor. If the probe is still over the cap when
# DOLIOS_GPU_WAIT_BOUND_SEC elapses, it writes a non-pass verdict to
# DOLIOS_VERDICT_PATH and exits 1. Neither flag starts a model.
#
# Slugs default to eval/catalog-queue/approvals.tsv in the private ops
# checkout ($DOLIOS_OPS_ROOT, else $ROOT/tmp/ops), first-seen order. The
# catalog loop skips these slugs (--launch-check prints gpu-driver), so this
# driver is the only thing that starts them, and it starts one lane at a
# time: no two GPU runs compete.
#
# Before each lane:
#   - STOP: $STATE/STOP, $GPU_STATE/STOP, or $ROOT/tmp/STOP stops the driver.
#   - GPU and RAM headroom: three samples DOLIOS_GPU_SAMPLE_SEC apart must all
#     show GPU busy <= DOLIOS_GPU_BUSY_MAX percent (rocm-smi, else
#     /sys/class/drm/card*/device/gpu_busy_percent, else nvidia-smi) and
#     MemAvailable >= DOLIOS_GPU_MIN_RAM_GIB. Otherwise wait DOLIOS_GPU_WAIT_SEC and
#     check again, up to DOLIOS_GPU_MAX_WAITS times, then park "no headroom".
#     The driver never stops, signals, or reconfigures another process.
#   - Disk: a slug approved for pull-over-25gb needs its structured or measured
#     artifact size (default 40 when the card has none) plus DOLIOS_GPU_DISK_MARGIN_GB free under
#     DOLIOS_GPU_PULL_DIR (default ~/.cache/dolios/tools), else park "no disk".
# Then it writes the lane marker (noclobber), a GPU ticket in
# $STATE/tickets/TICKET-<slug>.md, and runs scripts/eval_lane.sh in the
# foreground. The lane writes VERDICT.json, its receipt, and ops traces the
# normal way (lane_ops_sync.py).
#
# Markers in $GPU_STATE (default $STATE/../gpu):
#   driver.pid  driver pid      progress.md  timestamped lines
#   current     slug now running
#   <slug>.started / <slug>.finished (exit code) / <slug>.parked (reason)
#   ALL_DONE    every slug finished or parked
# A slug with .finished or .parked is skipped on a rerun. A second driver
# exits 2 while driver.pid names a live process.
set -u

# Generic path defaults (no private checkout layout).
: "${DOLIOS_ROOT:=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)}"
: "${DOLIOS_TMP:=${DOLIOS_ROOT:-$(git rev-parse --show-toplevel 2>/dev/null || printf %s "${XDG_CACHE_HOME:-${HOME}/.cache}/dolios")}/tmp}"

ROOT=""
STATE="${DOLIOS_LOOP_STATE:-$DOLIOS_TMP/loop}/eval"
SLUGS=""
ONCE=0
CHECK_LOCK=0
GPU_PREFLIGHT=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --root) ROOT=${2:-}; shift 2 ;;
    --state) STATE=${2:-}; shift 2 ;;
    --slugs) SLUGS=${2:-}; shift 2 ;;
    --once) ONCE=1; shift ;;
    --check-lock) CHECK_LOCK=1; shift ;;
    --gpu-preflight) GPU_PREFLIGHT=1; shift ;;
    *) printf 'unknown arg %s\n' "$1" >&2; exit 2 ;;
  esac
done

# Lane checks. They exit before a driver pid, a fetch, or a model start.
# --check-lock: a held model lock is busy for this tool (exit 75).
# --gpu-preflight: a busy GPU past the wait bound writes a non-pass verdict.
if [ "$CHECK_LOCK" -eq 1 ]; then
  if [ "${DOLIOS_MODEL_LOCK_HELD:-}" = "1" ]; then
    printf '%s state is busy\n' "${DOLIOS_TOOL:-}" >&2
    exit 75
  fi
  exit 0
fi

if [ "$GPU_PREFLIGHT" -eq 1 ]; then
  bound="${DOLIOS_GPU_WAIT_BOUND_SEC:-0}"
  busy_max="${DOLIOS_GPU_BUSY_MAX:-30}"
  min_ram="${DOLIOS_GPU_MIN_RAM_GIB:-24}"
  start=$(date +%s)
  while true; do
    if [ -n "${DOLIOS_GPU_USE_PCT:-}" ]; then
      use="$DOLIOS_GPU_USE_PCT"
    else
      use=$(rocm-smi --showuse --showmemuse 2>/dev/null | sed -n 's/.*GPU use (%): *\([0-9][0-9]*\).*/\1/p' | sort -n | tail -n 1)
      if [ -z "$use" ]; then
        use=$(cat /sys/class/drm/card*/device/gpu_busy_percent 2>/dev/null | sort -n | tail -n 1)
      fi
      use="${use:-100}"
    fi
    if [ -n "${DOLIOS_FREE_GIB:-}" ]; then
      free_gib="$DOLIOS_FREE_GIB"
    else
      free_gib=$(free -g | awk '/^Mem:/ {print $7}')
      free_gib="${free_gib:-0}"
    fi
    if [[ "$use" =~ ^[0-9]+$ ]] && [[ "$free_gib" =~ ^[0-9]+$ ]] \
      && [ "$use" -le "$busy_max" ] && [ "$free_gib" -ge "$min_ram" ]; then
      exit 0
    fi
    now=$(date +%s)
    if [ $((now - start)) -ge "$bound" ]; then
      python3 - "$use" "$free_gib" "${DOLIOS_VERDICT_PATH:-}" <<'PY'
import json
import sys

use, free_gib, path = sys.argv[1:]

def as_int(value):
    try:
        return int(value)
    except ValueError:
        return value

doc = {
    "metric": "gpu_headroom",
    "threshold": 30,
    "value_gate": "unscored",
    "modularity_gate": "unscored",
    "proposed_stage": "I0",
    "result": "stay",
    "reason": "gpu busy past wait bound; the tool was not evaluated",
    "gpu_use_pct": as_int(use),
    "free_gib": as_int(free_gib),
}
text = json.dumps(doc, indent=2) + "\n"
if path:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
else:
    sys.stdout.write(text)
PY
      exit 1
    fi
    sleep 1
  done
fi

[ -n "$ROOT" ] || { printf '%s\n' "missing --root" >&2; exit 2; }
ROOT=$(cd "$ROOT" && pwd) || exit 2
HERE=$(cd "$(dirname "$0")" && pwd) || exit 2
GPU_STATE="${DOLIOS_GPU_STATE:-$(dirname "$STATE")/gpu}"
BUSY_MAX="${DOLIOS_GPU_BUSY_MAX:-30}"
MIN_RAM="${DOLIOS_GPU_MIN_RAM_GIB:-24}"
SAMPLE_SEC="${DOLIOS_GPU_SAMPLE_SEC:-10}"
WAIT_SEC="${DOLIOS_GPU_WAIT_SEC:-300}"
MAX_WAITS="${DOLIOS_GPU_MAX_WAITS:-36}"
MARGIN="${DOLIOS_GPU_DISK_MARGIN_GB:-50}"
PULL_DIR="${DOLIOS_GPU_PULL_DIR:-$HOME/.cache/dolios/tools}"
LANE="${DOLIOS_GPU_LANE:-$ROOT/scripts/eval_lane.sh}"
APPROVALS="${DOLIOS_OPS_ROOT:-$ROOT/tmp/ops}/eval/catalog-queue/approvals.tsv"
mkdir -p "$GPU_STATE" "$STATE/tickets" "$PULL_DIR"

progress() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$GPU_STATE/progress.md"; }

if [ -f "$GPU_STATE/driver.pid" ]; then
  old=$(awk 'NR==1{print $1}' "$GPU_STATE/driver.pid")
  if [[ "$old" =~ ^[0-9]+$ ]] && [ "$old" != "$$" ] && [ -d "/proc/$old" ]; then
    printf 'driver already running: %s\n' "$old" >&2
    exit 2
  fi
fi
printf '%s\n' "$$" > "$GPU_STATE/driver.pid"
trap 'rm -f "$GPU_STATE/current"' EXIT

if [ -z "$SLUGS" ]; then
  SLUGS=$(awk -F'\t' 'NR>1 && $1!="" && !seen[$1]++ {print $1}' "$APPROVALS")
fi

stop_now() { [ -f "$(dirname "$STATE")/STOP" ] || [ -f "$GPU_STATE/STOP" ] || [ -f "$ROOT/tmp/STOP" ]; }

gpu_busy() {
  local v=""
  if command -v rocm-smi >/dev/null 2>&1; then
    v=$(rocm-smi --showuse 2>/dev/null | sed -n 's/.*GPU use (%): *\([0-9][0-9]*\).*/\1/p' | sort -n | tail -n 1)
  fi
  if [ -z "$v" ]; then
    v=$(cat /sys/class/drm/card*/device/gpu_busy_percent 2>/dev/null | sort -n | tail -n 1)
  fi
  if [ -z "$v" ] && command -v nvidia-smi >/dev/null 2>&1; then
    v=$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | sort -n | tail -n 1)
  fi
  printf '%s\n' "${v:-100}"
}

ram_gib() { awk '/^MemAvailable:/ {printf "%d\n", $2/1048576}' /proc/meminfo; }

headroom() {
  local i busy ram
  for i in 1 2 3; do
    busy=$(gpu_busy); ram=$(ram_gib)
    HEADROOM_LAST="gpu_busy=${busy}% ram_avail=${ram}GiB"
    if [ "$busy" -gt "$BUSY_MAX" ] || [ "$ram" -lt "$MIN_RAM" ]; then
      return 1
    fi
    [ "$i" -lt 3 ] && sleep "$SAMPLE_SEC"
  done
  return 0
}

approved_pull() { awk -F'\t' -v s="$1" '$1==s && $2=="pull-over-25gb" {f=1} END {exit !f}' "$APPROVALS"; }

need_gb() {
  # Structured or measured artifact size (download_gb, download_bytes,
  # artifact_path, or the same keys in resources / resource_manifest /
  # measured). Card prose is not read. No structured size: 40.
  local n=""
  n=$(python3 "$ROOT/scripts/catalog_auto_raise.py" --root "$ROOT" --disk-need "$1" 2>/dev/null) || n=""
  case "$n" in
    ''|*[!0-9]*) n=40 ;;
  esac
  printf '%s\n' "$n"
}

free_gb() { df -P -BG "$PULL_DIR" | awk 'NR==2 {gsub("G","",$4); print $4}'; }

write_ticket() {
  local slug="$1" t="$STATE/tickets/TICKET-$1.md"
  cat > "$t" <<T
# GPU eval ticket: ${slug}

The operator approved the GPU and over-25 GB runs for this tool on 2026-11-10.
This lane is started by scripts/gpu_lane_driver.sh, one GPU lane at a time.

Write eval/evals/${slug}/VERDICT.json that matches docs/ops/VERDICT.schema.json.
Write the prose report to tmp/ops/eval/evals/${slug}/REPORT.md. Put traces and raw
logs under tmp/ops/eval/evals/${slug}/ too; the lane moves them to the private ops
checkout. Commit only VERDICT.json, receipts, probes, and fixtures, with no home
paths or names in them. Do not hand-edit integration_stage or tier_ceiling.
Read bootstrap/grok-cli/skills/catalog-eval-lane/SKILL.md and
bootstrap/grok-cli/skills/catalog-apply-and-ceiling/SKILL.md first.

## GPU rules

- Use the local GPU for the trial the card's next_gate asks for. Wrap every model
  start and every completion in scripts/model_lock.sh.
- Before starting a model, check rocm-smi --showuse --showmemuse and free -g. If
  GPU use is over ${BUSY_MAX}% or under ${MIN_RAM} GiB RAM is available, wait and
  check again. Do not start the model while the GPU is busy.
- Never stop, signal, restart, or reconfigure a process this lane did not start,
  including ollama serve and every process of the machine owner. No sudo, no
  system packages, no services, no port binds other than 127.0.0.1 on a free port.
- Before any download over 25 GB, run df -h on the target directory. If free
  space is less than the download plus ${MARGIN} GB, do not download: propose STAY
  with the reason "no disk". Put downloads under ~/.cache/dolios/tools/${slug}/.
- Stop every process this lane started before it finishes.
- A timeout is not a pass. Record the measured numbers in VERDICT.json.
T
  printf '%s\n' "$t"
}

total=0; ended=0
for slug in $SLUGS; do
  total=$((total + 1))
  if [ -f "$GPU_STATE/$slug.finished" ] || [ -f "$GPU_STATE/$slug.parked" ]; then
    ended=$((ended + 1)); continue
  fi
  if stop_now; then progress "STOP file, driver exits before $slug"; exit 0; fi
  waits=0
  until headroom; do
    waits=$((waits + 1))
    progress "$slug waiting for headroom ($HEADROOM_LAST) $waits/$MAX_WAITS"
    if [ "$waits" -ge "$MAX_WAITS" ]; then break; fi
    sleep "$WAIT_SEC"
    if stop_now; then progress "STOP file while waiting"; exit 0; fi
  done
  if [ "$waits" -ge "$MAX_WAITS" ]; then
    printf '%s\n' "no headroom ($HEADROOM_LAST)" > "$GPU_STATE/$slug.parked"
    progress "$slug parked: no headroom"; ended=$((ended + 1)); continue
  fi
  if approved_pull "$slug"; then
    need=$(need_gb "$slug"); have=$(free_gb)
    if [ "$have" -lt $((need + MARGIN)) ]; then
      printf 'no disk (free %sG, need %sG + %sG)\n' "$have" "$need" "$MARGIN" > "$GPU_STATE/$slug.parked"
      progress "$slug parked: no disk free=${have}G need=${need}G"; ended=$((ended + 1)); continue
    fi
    progress "$slug disk ok free=${have}G need=${need}G"
  fi
  marker="$STATE/$slug.dispatched"
  if ! (set -o noclobber; printf 'pid %s gpu-driver\n' "$$" > "$marker") 2>/dev/null; then
    printf '%s\n' "already dispatched" > "$GPU_STATE/$slug.parked"
    progress "$slug parked: already dispatched"; ended=$((ended + 1)); continue
  fi
  ticket=$(write_ticket "$slug")
  printf '%s\n' "$slug" > "$GPU_STATE/current"
  date -u +%Y-%m-%dT%H:%M:%SZ > "$GPU_STATE/$slug.started"
  progress "$slug start ($HEADROOM_LAST)"
  if [ "$slug" = "leann" ]; then
    # One leann lane holds scripts/model_lock.sh leann-model.lock across the trial and VERDICT.json.
    # An inherited held flag would skip this flock. The child drops the flag and
    # DOLIOS_MODEL_LOCK so the lane still takes the shared model lock instead of
    # waiting on this same file. Light jobs never set DOLIOS_LEANN_MODEL_LOCK and
    # do not take this flock.
    env -u DOLIOS_MODEL_LOCK_HELD \
      DOLIOS_MODEL_LOCK="${DOLIOS_LEANN_MODEL_LOCK:-$HOME/.cache/dolios/locks/leann-model.lock}" \
      bash "$HERE/model_lock.sh" env -u DOLIOS_MODEL_LOCK_HELD -u DOLIOS_MODEL_LOCK DOLIOS_LEANN_LANE=leann DOLIOS_LANE_FROM_LOOP=1 "DOLIOS_LOOP_STATE=$(dirname "$STATE")" \
      bash "$LANE" --slug leann --root "$ROOT" --state "$STATE" --ticket "$ticket" \
      > "$GPU_STATE/$slug.out" 2>&1
  else
    DOLIOS_LANE_FROM_LOOP=1 DOLIOS_LOOP_STATE="$(dirname "$STATE")" \
      bash "$LANE" --slug "$slug" --root "$ROOT" --state "$STATE" --ticket "$ticket" \
      > "$GPU_STATE/$slug.out" 2>&1
  fi
  rc=$?
  printf '%s\n' "$rc" > "$GPU_STATE/$slug.finished"
  rm -f "$GPU_STATE/current"
  progress "$slug finished rc=$rc"
  ended=$((ended + 1))
  [ "$ONCE" -eq 1 ] && break
done
if [ "$ended" -ge "$total" ]; then
  date -u +%Y-%m-%dT%H:%M:%SZ > "$GPU_STATE/ALL_DONE"
  progress "all done ($total slugs)"
fi
exit 0
