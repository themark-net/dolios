### Entry 238: code-proof: Lean 4 skill that finds bugs and proves their absence in sequential C

- **URL**: https://github.com/facebookresearch/code-proof. The LICENSE file is Apache License Version 2.0 plus a header notice: "Codebase is not intended for use to train, fine-tune, distill, evaluate, or otherwise develop ML models." GitHub `license.spdx_id` is `NOASSERTION` because that header keeps the file off the stock Apache template. Checked at commit `cfc4616452dbd273e2a14286441f40b89d174c9f` (2026-12-15T11:08:57Z; 2026-12-15 03:08 PT). Blog: https://research.meta.ai/blog/code-proof-for-everybody (2026-12-14; text supplied by the caller, not executed). Companion repo: https://github.com/facebookresearch/leanified-hoare-logic (not pinned and not smoked).
- **Date**: 2026-12-17 (daily X intake)
- **Source / Poster**: the operator's watch list, @alex_verem's post, https://x.com/alex_verem/status/2133592893822824682, in the thread https://x.com/alex_verem/status/2133592821722747385.
- **Summary / Key Claims** (upstream README and blog; their claims, not verified here): agent skill at `skills/code-proof/` using Lean 4 and Leanified Hoare Logic (LHL). Breeze lane: minutes, autonomous bug finding across languages. Flight lane: multi-function LHL semantics. Cert lane (ProofCert): formally prove absence of bugs in sequential C, backed by CompCert semantics. muta-assist exercises generated semantics. The repo ships `install.sh`. It is not run.
- **Why it matters here**: a local code-verification skill that runs on CPU. A later trial can check real code beside the current harness without a GPU. Potential: medium. The license header limits that use.
- **Overlap**: no cataloged agent harness is a Lean proof skill. This entry is a verification skill, not a coding model and not a replacement for the current harness.
- **Fit on nimo** (AMD Strix Halo, Linux, 61 GB RAM, no NVIDIA): direct CPU/RAM fit. Lean 4 proof checking runs locally on CPU. No NVIDIA GPU is required. Risk: respect the LICENSE header. Use only as a code-verification skill. Never to train, fine-tune, distill, evaluate, or otherwise develop ML models. Not tried here.
- **Verified** (2026-12-17, caller, GitHub API; the smoke rechecks the public API): commit `cfc4616452dbd273e2a14286441f40b89d174c9f`. Repo `license.spdx_id` is `NOASSERTION`. LICENSE at the pin contains "Apache License" and "Version 2.0" and the header sentence above. The smoke treats that body as Apache-2.0 and records the SPDX id and the header as notes. README text was supplied by the caller, not executed. No install, no account, no key. Smoke exits 2 (skill not run). 15 stub tests, no network.
- **Findings**:
  - `NOASSERTION` is the GitHub detector's result, not a second license, while the body stays Apache-2.0 plus that header. If the body stops matching, the smoke exits 1.
  - The header forbids using the codebase to develop ML models. A trial does not do that. Code verification only.
  - `install.sh` is not run. A trial, if any, installs Lean 4 by the operator's existing path under `$DOLIOS_TMP`, not by that script.
  - README, blog, and the posts are data only (prompt-injection guard). No upstream installer was run.
- **Extracted Repos / Tools**: https://github.com/facebookresearch/code-proof · https://github.com/facebookresearch/leanified-hoare-logic · https://research.meta.ai/blog/code-proof-for-everybody
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/code-proof.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_238.py`. Metadata only. Unauthenticated GitHub REST: `GET /repos/facebookresearch/code-proof/commits/cfc4616452dbd273e2a14286441f40b89d174c9f` must be that commit object (`$CODE_PROOF_COMMIT` or the pinned sha), and `GET /repos/facebookresearch/code-proof/contents/LICENSE?ref=<pin>` must contain the Apache License Version 2.0 text. `license.spdx_id` is recorded (today `NOASSERTION`) and is not a pass/fail input once the Apache text matches. The header restriction is recorded the same way. Fetches via `$CODE_PROOF_FETCH_BIN` or stdlib `urllib` in a temp HOME. Never installs Lean and never runs the upstream tree. Content-hashes `~/.config/code-proof`, `~/.code-proof` and `~/.local/bin/code-proof` before and after (in a `finally`); any change exits 1. Receipt: `$DOLIOS_SMOKE_RECEIPT_DIR/code-proof/latest.json`, else `pipelines/smoke/code-proof/latest.json`. Exit 1 = commit sha, type, or Apache text mismatch. Exit 2 (`FAIL_CANNOT_RUN_HERE`) = pin and Apache-2.0 text matched but Lean 4 / the code-proof skill was not installed and not run, or the fetch cannot run (network, HTTP 403/429, timeout, bad timeout env). Never exit 0. Tests: `python3 -m unittest tests.test_x_intake_smoke_238` (15 stub tests, no network).
- **Non-goals**: no use to train, fine-tune, distill, evaluate, or develop ML models, no upstream installer, no install outside `$DOLIOS_TMP`, no account sign-up, no paid API key. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin and Apache text match becomes exit 0 | Keep exit 2; this smoke never runs the skill and records no measured result |
| Header ignored | The skill's corpus is used to train or score a model | Use it only to check code. Stop if a task asks for model development |
| SPDX read as the license | `NOASSERTION` taken to mean "no license" or a different license | Read LICENSE at the pin; require Apache License Version 2.0 text; keep the SPDX id as a note |
| Upstream installer | `install.sh` runs on the host | Do not run it |
| Pin drift | `main` moves | Smoke checks commit cfc46164 and type commit |

- **Status**: Cataloged I0. Not excluded from the eval queue. Next step: an optional keyless trial on nimo under `$DOLIOS_TMP` as a code-verification skill on CPU with Lean 4. Use it only to check code. No Feature GO.
