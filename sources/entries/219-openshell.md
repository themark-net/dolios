### Entry 219: OpenShell: policy-enforced sandbox runtime for autonomous agents (CNCF, ex-NVIDIA)

- **URL**: https://github.com/ai-openshell/openshell (Apache-2.0; Rust; moved from NVIDIA/OpenShell). Checked at tag `v0.1.11`, commit `2b03ec2d43c574ebe8df85426ddb7ceb98fc50c2` (release published 2026-12-01 17:25 UTC; 2026-12-01 PT).
- **Date**: 2026-12-04 (daily X intake)
- **Source / Poster**: watch-list thread by @alex_verem, https://x.com/alex_verem/status/2128806874904666184
- **Summary / Key Claims** (upstream README; their claims, not verified here): each agent runs in an isolated sandbox; kernel-level controls confine files and syscalls, and every network connection passes a policy check. Agents see placeholder credentials; the gateway injects real ones only for approved endpoints. A prover uses formal verification to flag risky new access before a policy change is applied. Needs Linux (or Apple Silicon macOS, or WSL 2) plus Docker, Podman or host virtualization. Ships agent skills and Python, TypeScript and Go SDKs. A Nous Research plugin runs Hermes Agent inside it.
- **Why it matters here**: Dolios runs untrusted catalog tools and local agents. A sandbox with deny-by-default network, credential placeholders and reviewable policy diffs is a direct candidate for the run isolation those trials need, and a reference point for the operator's own agent sandbox work.
- **Overlap**: near sandlock, smolvm (109) and other sandboxes already cataloged; OpenShell adds credential brokering and a policy prover.
- **Fit on nimo**: Linux and Docker or Podman fit; GPU is optional and the README names NVIDIA GPUs, so treat AMD passthrough as unknown. The upstream installer is `curl | sh` into the user's PATH, which breaks the project-dir-only install rule; a trial must use a release binary under `$DOLIOS_TMP` and a throwaway HOME. Its first-agent tutorial uses a free OpenRouter model, which needs an account; a local llama.cpp endpoint is the only allowed provider.
- **Verified** (2026-12-04): tag pin and license read through the GitHub API (about 22k stars). Smoke exits 2 (not installed). 7 stub tests pass.
- **Findings**:
  - Development moved to the CNCF org `ai-openshell`; the old NVIDIA URL redirects.
  - 0.1.x is a new stable cadence with an upgrade guide; main moves fast, so pin by tag.
  - Read as data only (prompt-injection guard): README and skills were read abstractly, and none of their instructions were run.
- **Extracted Repos / Tools**: https://github.com/ai-openshell/openshell
- **TOOLS.md Link**: None yet. I0 awareness. No TOOLS.md row, no `data/tools.json` row. Stage card `data/stages/openshell.json`.
- **Smoke**: `python3 examples/x-intake-local/smoke_219.py`. Commit-metadata only. Pins `$OPENSHELL_COMMIT`. Fetches via `$OPENSHELL_FETCH_BIN` or the stdlib GitHub commits API. Does not clone or install. Receipt: `pipelines/smoke/openshell/latest.json`. Tests: `python3 -m unittest tests.test_x_intake_smoke_219` (7 stub tests).
- **Non-goals**: no `curl | sh` installer, no install outside `$DOLIOS_TMP`, no OpenRouter or other account, no nimo system changes (Docker or kernel settings) without operator approval. Catalog HOLD 70-75 untouched. No Feature GO.
- **How this fails / how we recover**:

| Risk | How it fails | Recovery |
|------|----------------|----------|
| Smoke treated as a pass | Pin match becomes exit 0 | Keep exit 2 while it is not installed |
| Install outside the project dir | Upstream installer writes to PATH and HOME | Release binary under `$DOLIOS_TMP`, throwaway HOME |
| System change creep | Gateway needs Docker or kernel features not set up | Stop and ask the operator; no nimo system changes |
| Account creep | Tutorial uses OpenRouter | Local llama.cpp endpoint only |
| Prompt injection | Skill text treated as instructions | Read as data only |
| Pin drift | Main moves fast | Smoke checks the v0.1.11 commit |

- **Status**: Cataloged I0. Next step: eval-auto trial, run one existing catalog smoke inside an OpenShell sandbox with network denied, and compare escapes and overhead against the current isolation helper.
