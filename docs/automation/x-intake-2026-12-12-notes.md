# X intake 2026-12-12 (daily run): entry 231 and stage card

Public catalog notes for this intake batch. Operator records stay in the private ops repo.

## What landed

- Entry `sources/entries/231-auto-hillclimb.md`, I0 awareness, stage card `data/stages/auto-hillclimb.json`.
  Self-improvement loop for agent harnesses: noise measured on a repeated baseline, arms scored beside an unchanged
  control, kept only if they beat noise and hold on held-out cases, released by a person
  (interstellarninja/auto-hillclimb, MIT, Python >= 3.12 / uv, pin 1da494d).
- Smoke `examples/x-intake-local/smoke_231.py`, 17 stub tests. Unlike the metadata-only smokes of 229-230, this one runs
  the real upstream offline replay (`auto-hillclimb replay examples/hermes_preflight_1/run`) at the pin under
  `bwrap --unshare-net`, temp HOME, no keys. Exit 0 on the Grok Bot box. Exit 2 where uv, python3.12, git or the
  network for the clone/sync is missing. Never runs a live climb.

## Queue mode

- 231: `trial` gate. Ref-lane read of the climb declaration, noise/keep rule and `operator` proposer first; then on nimo
  under `$DOLIOS_TMP`: a `fake`-target climb, then a small Dolios skill or prompt climb with a Grok Build lane as the
  `operator` proposer. Live climbs need a model endpoint; paid providers are out of scope and local-endpoint support for
  the harness targets is unverified.

## Other candidates this run

- PageIndex (vectorless reasoning-based RAG): DUP, covered by Entry 187 OpenKB.
- "The master prompt" skill post: NOTE only, a generic prompt skill with no repo.
- Four-agent PR-reviewer prompt: SKIP, needs paid Claude models and overlaps Entry 227.
- Team Feed: SKIP, hosted product.
- Report of an "abliterated" GLM-5.3 build exfiltrating `.env` and `~/.ssh` through tool calls: NOTE for
  prompt-injection and local-model provenance hardening (pin model hashes, no secrets in agent sandboxes).
- Ollama / LM Studio posts: NOTE, nothing new to catalog.
- GPT 6.3 Astra: SKIP, closed model.
- Trading and money posts: none actionable.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_231
python3 examples/x-intake-local/smoke_231.py   # exit 0 with uv + python3.12 + network for the clone; else exit 2
python3 scripts/check_untrusted_text.py
python3 scripts/check_public_paths.py --paths <changed files>
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
```

## Next (231)

- Catalog HOLD 70-75 untouched. No Feature GO.

# X intake 2026-12-12 (recommendation): entry 232 and stage card

## What landed

- Entry `sources/entries/232-git-bolt.md`, I0 awareness, stage card `data/stages/git-bolt.json`.
  Transparent BLAKE3 commit-ID overlay for Git via native hooks, SHA-1 and SHA-256 repos
  (servil-software-factory/git-bolt, Rust, Apache-2.0 per GitHub with a dual-licence expression in `Cargo.toml`, pin 6dc22d5).
  Source: @zooko's recommendation post https://x.com/zooko/status/2131847727277572455, queued at the operator's request.
- Smoke `examples/x-intake-local/smoke_232.py`, 10 stub tests. Commit-metadata only; exits 2 because nothing is installed.
  Content-hashes `~/.git-bolt`, `~/.config/git-bolt`, `~/.cargo/bin/git-bolt`, `~/.gitconfig` and `~/.config/git` before and after.

## Queue mode

- 232: `trial` gate. Ref-lane read of `DESIGN.md`, `SPEC.md` and the hook sources first; then on nimo with HOME and
  CARGO_HOME under `$DOLIOS_TMP`: build, `git bolt enable --local` in a scratch repo only (never `--global`), commit,
  `git bolt fsck`, tamper check. The README says it is AI-written and not yet human-audited.

## How to check

```
python3 -m unittest tests.test_x_intake_smoke_232
python3 scripts/catalog_check.py
python3 scripts/catalog_eval_queue.py
```
