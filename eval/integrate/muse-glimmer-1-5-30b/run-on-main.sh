#!/bin/bash
# Read health and model list from a llama-server the operator already started.
# Usage: eval/integrate/muse-glimmer-1-5-30b/run-on-main.sh RECEIPT.json
#
# DOLIOS_MUSE_BASE if set, otherwise http://127.0.0.1:18159.
# GET /health and GET /v1/models on a loopback host only. Does not start the
# server and does not fetch model files. Pass only when /health is ok and a
# listed model id contains "muse-glimmer". A timeout is not a pass.
#
# Writes receipt.json only when HEAD is an ancestor of origin/main.
# run_kind is pipeline.

set -euo pipefail

if [ "$#" -ne 1 ] || [ -z "${1:-}" ]; then
  printf '%s\n' "usage: eval/integrate/muse-glimmer-1-5-30b/run-on-main.sh RECEIPT.json" >&2
  exit 2
fi
receipt=$1
if [ "${receipt#/}" = "$receipt" ]; then
  receipt=$PWD/$receipt
fi

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$here/../../.." && pwd)
cd "$root"

if ! git rev-parse --verify --quiet 'origin/main^{commit}' >/dev/null 2>&1; then
  printf '%s\n' "origin/main is missing; no receipt" >&2
  exit 1
fi
sha=$(git rev-parse HEAD)
if ! git merge-base --is-ancestor "$sha" origin/main; then
  printf '%s\n' "HEAD is not an ancestor of origin/main; no receipt" >&2
  exit 1
fi

base=${DOLIOS_MUSE_BASE:-http://127.0.0.1:18159}
base=${base%/}
started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
set +e
probe=$(DOLIOS_MUSE_BASE=$base timeout 10s python3 - <<'PY'
import json, os, sys, urllib.parse, urllib.request
base = os.environ["DOLIOS_MUSE_BASE"]
p = urllib.parse.urlparse(base)
if p.scheme != "http" or (p.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
    sys.exit(1)
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None
opener = urllib.request.build_opener(NoRedirect)
def get(path):
    with opener.open(base + path, timeout=5) as r:
        if r.status != 200:
            sys.exit(1)
        return json.loads(r.read(65536).decode("utf-8"))
try:
    h = get("/health")
    m = get("/v1/models")
except Exception:
    sys.exit(1)
if not isinstance(h, dict) or h.get("status") != "ok":
    sys.exit(1)
ids = [str(x.get("id", "")) for x in (m.get("data") or []) if isinstance(x, dict)]
hit = [i for i in ids if "muse-glimmer" in i.lower()]
if not hit:
    sys.exit(1)
print(hit[0][:80])
PY
)
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
  printf '%s\n' "health or model check failed; no receipt" >&2
  exit 1
fi
finished=$(date -u +%Y-%m-%dT%H:%M:%SZ)
mkdir -p -- "$(dirname -- "$receipt")"
RECEIPT=$receipt RECEIPT_SHA=$sha RECEIPT_STARTED=$started RECEIPT_FINISHED=$finished RECEIPT_MODEL=$probe \
RECEIPT_RUN_ID="muse-glimmer-1-5-30b-${sha:0:12}-$(date -u +%Y%m%dT%H%M%SZ)" python3 - <<'PY'
import json, os
from pathlib import Path
doc = {
    "slug": "muse-glimmer-1-5-30b",
    "run_kind": "pipeline",
    "main_sha": os.environ["RECEIPT_SHA"],
    "run_id": os.environ["RECEIPT_RUN_ID"],
    "started": os.environ["RECEIPT_STARTED"],
    "finished": os.environ["RECEIPT_FINISHED"],
    "outcome": "ok",
    "tool_version": "llama-server 50e24fd",
    "did": "Read GET /health and GET /v1/models from the llama-server the operator already started. status=ok, model " + os.environ["RECEIPT_MODEL"] + ". Did not start the server.",
}
Path(os.environ["RECEIPT"]).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
PY
printf '%s\n' "$receipt"
