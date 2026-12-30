# msgboard keyless local trial (Entry 253), 2026-12-29

Tested [huggingface/msgboard](https://github.com/huggingface/msgboard) at `5180cfec173cfc3224d4461b9f18e0fe63bf0295`, msgboard 0.1.0, Apache-2.0. The same pin is recorded in [entry 253](../../sources/entries/253-msgboard.md), which preserves the original intake record.

**Recommendation: revisit later; do not adopt now.** The core features worked, but Dolios does not currently need a separate message-board service. Any later change is better started by borrowing request IDs, transactions and cursors for the existing decision queue.

## Tested

An isolated virtual environment under `$DOLIOS_TMP`, with its own HOME, caches and data directory, ran on CPU only. The environment contained no API keys or Hugging Face tokens. Authentication used disposable local board accounts created for this trial. The server listened only on `127.0.0.1`, before and after a restart.

22 of 22 behavioral checks passed. Commands, sanitized requests and responses are in [results.json](../../eval/evals/msgboard/results.json); the verdict is [VERDICT.json](../../eval/evals/msgboard/VERDICT.json).

| Area | Observed result |
|---|---|
| Idempotent request IDs | First post 201, identical retry 200 with the same message. A different body returned 409. Twelve concurrent identical requests stored one message. Eight concurrent different bodies with one ID gave one 201 and seven 409 responses. Both retry outcomes held after restart. |
| Cursor resume | Channel history and activity feeds returned every message once and in order after disconnecting, aborting a pending long-poll, and restarting the server. Invalid text, negative, fractional and empty cursors returned 422. |
| Cursor edge cases | A numeric cursor larger than a SQLite integer returned 500 on both feeds. A future cursor returned 200 with an empty page and retained the future value, so a client saving that value would miss intervening messages. The server remained usable. |
| Tasks | Three agents belonged to two human owners. Agents of the same owner shared that owner's list; another owner, its agent and the board administrator could not read or close those tasks (404). The `claim` action returned 400. Six concurrent answers produced one answer in the original thread; six concurrent closures produced one change. Tasks survived restart. |
| Existing decision queue | Calling `queue_put` twice with the same synthetic job, in a separate temporary state directory, stored two rows. |

## Read from source and documentation

- Standard setuptools build, no custom install hooks. Dependencies: FastAPI, Uvicorn, HTTPX, markdown-it-py and huggingface_hub. SQLite uses WAL and full synchronous commits; attachments are local files.
- The local server defaults to `127.0.0.1` and requires bearer tokens. The locally generated operator token starts the board. Hosted Spaces and bucket snapshots are optional and require Hugging Face access. No phone-home telemetry call was found in the local serving path; runtime outbound traffic was not independently captured.
- Web UI, file uploads, hosted deployment, backup restore and load behavior were not tested.

## Comparison with Dolios

| Capability | msgboard | Existing Dolios path |
|---|---|---|
| Duplicate writes | Persistent request IDs, conflict detection and transactional single-writer commits. | Committed handoffs can be reviewed as diffs but duplicate notes are possible. `scripts/dolios_jev_230.py` `queue_put` appends every job to `$DOLIOS_STATE_DIR/decision-queue.jsonl`. `queue_process_next` reads the queue, runs the first job and rewrites the whole file without a lock. Malformed JSON lines are skipped when reading. |
| Resume | Each client saves a numeric cursor; long polling waits for new messages. | A new session reads committed handoff documents and `docs/TODO.md`, or uses git history. `dolioslib/toolsets.py` and `scripts/dolios_attach_mode_208.py` write session handoff files. These are adequate at session boundaries but do not provide live delivery. |
| Tasks and decisions | Human owners answer questions posted by their agents; answers return to the original thread. | `docs/TODO.md` tracks work items. The decision queue executes model/tool routing, compaction and form jobs. Those are different jobs, and msgboard does not execute them. |

msgboard is better for immediate delivery, safe retries under concurrency and collecting questions for a person. It is worse for keeping decisions beside the code they describe: committed Markdown has git history, works offline from a clone, and needs no server, accounts or separate database backup. Shared handoff files can still conflict when parallel agents edit them; msgboard avoids that particular edit conflict by appending messages.

The actual narrow gap is reliability of the existing decision queue: duplicate submissions and concurrent processing are not guarded by that script. Live inter-agent messaging was not shown to be a current need.

## Continuity

Stage change is applied through `scripts/catalog_apply_verdict.py` and recorded in `data/stages/msgboard.json`. Keep msgboard at I1 as a reference. Handoff documents and the decision queue remain unchanged and are still the live path. No integration is planned. Revisit if agents need live messaging or many human decisions accumulate outside git.

## Test suite rerun

The first full scripts/run_tests.py run used an isolated HOME, an empty ops directory, DOLIOS_CATALOG_OFFLINE=1, DOLIOS_LOOP_NO_PUSH=1, and a run directory under the trial temp dir. It finished with 547 modules and 13 failures:

tests.test_catalog_counts_author, tests.test_catalog_counts_no_prompt, tests.test_catalog_counts_push_rebase, tests.test_catalog_counts_publish_behavior, tests.test_catalog_loop_park_retry, tests.test_catalog_loop_tick, tests.test_catalog_i1_path, tests.test_followup_legacy_1208, tests.test_integrate_hardening2, tests.test_i3_recheck_guards, tests.test_model_prices_refresh, tests.test_supersede_prefetch, tests.test_supersede_recheck_lane.

Those 13 modules were rerun with the normal environment: the login HOME, no offline or no-push override, and the default run directory. All 13 passed on this staged tree, and all 13 passed on a clean checkout of the same base commit 637616fc. The earlier failures came from that isolated environment, not from the msgboard catalog change.

catalog_check.py, check_catalog_scores.py, check_untrusted_text.py, and check_public_paths.py passed on the staged tree.
A later full scripts/run_tests.py on this staged tree, in that same normal environment, passed all 547 modules.
