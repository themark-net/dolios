# Decision queue dedupe

How `scripts/dolios_jev_230.py` keeps `decision-queue.jsonl` idempotent and crash-safe.

## Dedupe keys

`queue_put` builds a canonical body by dropping volatile fields: `when`, `status`, `issue`, `result_copy`, `claimed_at`, `claimed_by`, `dedupe_key`, `body_sha256`, `timestamp`, `created_at`, `updated_at`. The body is `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)`. The implicit key is the sha256 hex digest of that JSON.

Explicit ids come from `id` or `request_id`, stripped to a non-empty string. If both are set and differ, the put is refused (`ok` false, `conflict` true, reason `id conflict`).

An explicit id is compared with every parsed row, pending or finished. `id` and `request_id` are aliases, so that compare drops both keys. The same id and the same body is a no-op (`added` false, `duplicate` true, copy `already present`). The same id and a different body is refused (`id conflict for <id>`, `existing_job` set).

A job with no explicit id uses the body hash. It matches only pending rows: status `queued`, `claimed`, or `running`, or a missing status. Rows with no stored `dedupe_key` are hashed from their body on read, so an older file still dedupes. A match is a no-op (copy `already queued`).

New rows stay compatible with the old JSONL shape: the job fields, then `when`, `issue`, and `status` `queued`.

## Re-queue

`done` and `fail` rows with no explicit id are not pending. `./dolios decision queue put` can enqueue a fresh run of the same route body. An explicit id stays idempotent after the row is finished.

## Lock, claim, atomic rewrite

`queue_put` and `queue_process_next` take an exclusive `fcntl.flock` on `decision-queue.jsonl.lock` next to the queue file. The process lock covers the whole read, claim, run, and rewrite.

`queue_process_next` keeps raw lines, claims the first row whose status is `queued` or missing, sets `claimed_at` and `claimed_by` (the pid), and rewrites the file before it runs the job. The rewrite replaces that line index. It does not search by `when`. The run is `compact_session`, `cua_s1_forms_plan`, or `route_model_tool`. On success the row becomes `done` when `rec["ok"]` is true, otherwise `fail`, and `result_copy` is `rec["copy"]` or empty. If the run raises, the row is `fail`, `result_copy` is the exception text, the file is rewritten, and the exception propagates.

A crash after the claim leaves the row `claimed`. A later process does not run it again.

The rewrite writes a temp file in the same directory, flushes, `fsync`s, then `os.replace`s it onto `decision-queue.jsonl`. If the replace does not happen, the temp file is removed. A failed replace leaves the previous queue file unchanged.

## Malformed lines

Lines that are not JSON objects are copied through every rewrite. `queue_list` still skips non-JSON lines when it returns parsed rows.

## Callers checked

- `scripts/dolios_jev_230.py` `--queue put`, `--queue next`, and `--selftest`
- `scripts/dolios` `decision queue`, which forwards to `--queue`
- `dolioslib/toolsets.py`, which only records the queue path

`./dolios decision queue put` sends `{kind: route, path: cua-s1-forms}` with no explicit id. A second put is a duplicate while that row is pending, and a new row after `done` or `fail`.
