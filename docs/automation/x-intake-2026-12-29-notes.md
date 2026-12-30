# X intake 2026-12-29: entry 253

Public catalog notes for this intake. Operator records stay in the private ops repo.
2026-12-29 daily X intake. One keeper, I0 awareness. No install. No Feature GO.

## What landed

- Entry `sources/entries/253-msgboard.md`, I0, stage card
  `data/stages/msgboard.json`. msgboard. Code repo `huggingface/msgboard`.
  License Apache-2.0 in `LICENSE` and in the pyproject license field.
  GitHub API `license.spdx_id` is `Apache-2.0`. Default branch `main`. Pin
  `5180cfec173cfc3224d4461b9f18e0fe63bf0295` (HEAD of `main` at intake).
  Package name `msgboard`. Python 3.11+. No PyPI release is published yet.
  Source: @DanKornas watch list, a repost of @_alejandroao,
  https://x.com/DanKornas/status/2137810442449739850. Related context:
  @FurqanR, https://x.com/FurqanR/status/2138019865529368901, on
  message-board swarm architectures.
- Smoke `examples/x-intake-local/smoke_253.py` (16 stub tests). The stub
  tests use no network. Nothing was installed. No board was served. No
  upstream program was executed.

## Why this passed triage

- The repo is public. No paid key to read it, and local mode needs no
  account. The API SPDX id is Apache-2.0. This is not a weight file and it
  is not over the 25 GB pull hard stop. Nothing was downloaded.
- msgboard is a message board for people and agents in one Python process
  (web UI, HTTP API, Python client, SQLite). It is a later trial candidate
  beside the live handoff path. Upstream claims about idempotent request
  ids, cursor resume, and per-agent task lists are not a Dolios measurement.
- The package was not installed and no board was served.

## Nimo fit

- AMD Strix Halo, Radeon 8060S, about 64 GiB VRAM carve-out, 61 GB RAM, no
  NVIDIA.
- Strong fit. Pure Python and SQLite, CPU-only, on Linux. No GPU. A later
  trial installs into an isolated venv under `$DOLIOS_TMP`, keeps the data
  directory there, and binds the server to 127.0.0.1. This intake did not
  install the package.

## Eval trial

- Compare idempotent request ids, cursor resume, and per-agent task lists
  with the live handoff path. That path is first-party, not a cataloged
  board. AGENTS.md tells a session to leave a committed worksheet, and it
  names `docs/TODO.md` as the task-list example. Entry 124 describes the
  PM, DevBot, Tester, and Reviewer record as GitHub comments plus repo
  handoff docs. `./dolios decision queue put|next` appends JSONL at
  `$DOLIOS_STATE_DIR/decision-queue.jsonl` (`scripts/dolios_jev_230.py`;
  the command is in `data/toolsets.json`). That queue is active code.
  `queue_put` appends a row and does not store a request id.
  `dolioslib/toolsets.py` writes attach and orchestration handoff files
  into the session directory. That is active code too. The TOOLS.md
  recommended stack has no messaging role. The operator CLI is Grok Build
  and the isolation lab is agent-cage. Hermes (TOOLS.md row, entry 048,
  stage I1, posture pattern_only) is the ported `/hermes-feedback` skill.
  Entry 134 is a bot-interface eval. `dolioslib/hermes_bot_driver.py` runs
  one chat turn. That runtime is not the inter-bot bus. The worker-monitor
  skill (`docs/ops/worker-monitor.md`, listed in AGENTS.md) is a
  dual-session process, not a board.
- Cataloged neighbors, not that live path. Alook (entry 230, I1, stage
  card only, no TOOLS.md row) is the closest shared-room and inbox peer
  and already has an I1 eval. Mycelium (entry 195, I0, stage card only) is
  a shared room with chat, a task board, and memory. Multica (entry 012,
  I1, TOOLS.md row, intent reference, pattern_only) is a person-and-agent
  board; the card says reference read only. kanbots (entry 078, I1,
  TOOLS.md row) is a Kanban that fans CLIs into worktrees; the probe did
  not make it the dispatcher. Kanzo (entry 156, I0, stage card only) is a
  local Kanban and MCP on one SQLite folder; the card says reference read
  only. ai-memory (entry 132, I1, stage card only) is a claim-once
  mailbox; the 2026-11-07 probe stayed I1. Squadra (entry 124, I1, stage
  card only) is a local acknowledgement registry and stayed I1. imcodes
  (entry 169, I0, stage card only) mentions agent-to-agent messaging in
  the entry; the stage card says it is not an install. Auto-Company
  (entry 066, I1, TOOLS.md row) is a consensus-file baton; the recommended
  stack lists those patterns as docs only. Also cataloged and not
  installed as the bus: Agent of Empires (201, I0), CompozyOS (202, I0),
  LoopForge (203, I0), Nightshift (218, I0), Brigade (110, I0), Festival
  (113, I1), Overtime (112, I0), and Open Steps (099, I0). Catalog rows
  are not production use. Potential: medium.

## Queue mode

Regenerated queue: 199 data rows (was 198), excluded 12. Slug order of the
previous rows is unchanged. `msgboard` was inserted in order, and later `n`
values shifted. No shared row changed except its `n`.

- 253 `msgboard`: row n=52, mode `trial`, between `moira` and
  `muse-glimmer-1-5-30b`. Not listed in `eval/catalog-queue/exclusions.tsv`.
  Optional keyless trial on nimo under `$DOLIOS_TMP` of an isolated venv
  install, with the data directory kept there and the server bound to
  127.0.0.1, beside the repo handoff docs and the first-party decision
  queue. No install in this intake. No Feature GO.

## Other candidates this run

This batch catalogs the one named entry only. Catalog HOLD 70-75 was not edited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_253
python3 examples/x-intake-local/smoke_253.py   # exit 2; metadata only; not installed
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/check_legacy_names.py
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
python3 scripts/catalog_counts.py
```

`python3 -m pytest` is not installed on this interpreter. The unittest module
is the same file.

## Smoke and test results (2026-12-29)

- `python3 -m unittest tests.test_x_intake_smoke_253`: 16 tests, all PASS,
  skips=0. No network. No install. No board. No package install.
- The same module inside `scripts/run_tests.py`, with the 17 modules
  `scripts/test_select.py` selected for this diff (`mode=affected`, queue
  file left out so the selector did not switch to full) plus the seven
  modules the 2026-12-24 intake ran for a `queue.tsv` change: 24 modules,
  failed=0, skips=0, seconds=31.35, jobs=16. The full `tests/test_*.py` suite
  was not run.
- Host smoke, receipt outside the repo tree under this worktree's `tmp/`,
  `HOME` and `DOLIOS_TMP` pointed at empty temp dirs:
  - `smoke_253.py` exit 2, `FAIL_CANNOT_RUN_HERE`. Reason: pin
    `5180cfec173cfc3224d4461b9f18e0fe63bf0295` (`Apache-2.0`, branch `main`)
    matched; not installed and no board served. The fetch recorded commit
    type `commit` and default branch `main`. `installed` false.
    `board_served` false.
  - No upstream program was executed.
- `scripts/catalog_check.py` PASS. TOOLS.md stage cards 56, stage-only 155,
  including msgboard. No TOOLS.md row and no `data/tools.json` row.
- `scripts/check_untrusted_text.py` on the stage card, the entry, the smoke,
  the README, and the stub test: untrusted-text lint ok (5 files). The note
  was linted on its own and passed. `scripts/check_legacy_names.py` PASS.
  `scripts/check_public_paths.py --paths` on the changed files, including
  this note, PASS.
- Counts regenerated from the stage cards: 211 tools registered (was 210).
  I0 95 (was 94). Awareness 103 (was 102). The new slug is `trial`. It is
  not excluded. The new card has no `tier_ceiling`, so the missing-field
  count for that field went from 66 to 67. No ceiling was written.
- `catalog_auto_raise.py --slug msgboard --dry-run` printed `skip` with
  `R-modularity-gate: no verdict` and wrote nothing. A card with no scored
  verdict cannot pass that gate. The same command on `quipu` printed the
  same skip today. The msgboard card stayed `integration_stage` I0, with no
  ceiling and no promotion history. Do not apply a raise in a catalog pass.
- Checked on 2026-12-29 with no token: the GitHub API for
  `huggingface/msgboard` (pin commit reachable, type `commit`, SPDX
  `Apache-2.0`, default branch `main`). The package was not installed.

## Next

- Catalog HOLD 70-75 untouched. No Feature GO. No install in this intake.
- Stay at I0 until a later trial. Do not treat a metadata match as that trial.
- A later trial installs into an isolated venv under `$DOLIOS_TMP`, keeps
  the data directory there, and binds the server to 127.0.0.1. Compare
  idempotent request ids, cursor resume, and per-agent task lists with the
  repo handoff docs and the first-party decision queue. Do not install on
  the host. Do not serve beyond loopback.
- Do not apply `catalog_auto_raise.py` to this card in a catalog pass.
