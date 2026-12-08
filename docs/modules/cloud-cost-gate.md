# Module: cloud cost gate (`dolioslib.cloud_cost_gate`)

**Architecture layer:** unattended paid-call gate for catalog eval lanes and grill. It prints an estimate and never starts a model.
**Code:** `dolioslib/cloud_cost_gate.py`, `dolioslib/model_choice.py` (`require_cloud_credentials`, `grok_cli_session_status`, `grok_cli_bin`).
**Related:** [MODEL-CHOICE-AND-COMPARE.md](../design/MODEL-CHOICE-AND-COMPARE.md), `scripts/eval_lane.sh`, `scripts/grill_ticket.py`, `scripts/lane_cage.py`.

## Operator

Eval lanes and grill run the host `grok` CLI (SuperGrok / Build allowance), not a direct xAI API POST. Off a TTY, a covering cap (`DOLIOS_CLOUD_MAX_USD` or `--max-usd`) is required. A covering cap alone is approval. `--yes` without a cap is not.

For that grok-CLI path, a host login is enough. Direct LiteLLM / API calls still need the provider env var (`XAI_API_KEY` for grok). Key values are never logged, copied into systemd-run, or printed.

### How a grok CLI session is accepted

The check uses `lstat` only. It never opens, reads, copies, or logs `~/.grok/auth.json` (or `DOLIOS_LANE_GROK_AUTH` when that override is set, the same path `lane_cage.py` mounts).

Accepted when all of these hold:

- `grok` resolves: `DOLIOS_GROK_BIN` if set (an absolute path is honoured even when it is not on `PATH`), else `grok` on `PATH`, else `$HOME/.local/bin/grok` when that file is executable. Grill uses the same resolver, so `grok` on `PATH` wins over `~/.local/bin`.
- `HOME` is set and non-empty, unless `DOLIOS_LANE_GROK_AUTH` names the file. An unset or empty `HOME` fails closed. There is no `Path.home()` fallback.
- The auth file exists, is a regular file (not a symlink, directory, or FIFO), is owned by the current user, is mode `0600` or `0400` exactly (no group/other bits, no execute, setuid, setgid, or sticky), and has a non-zero size.

On success the gate prints `auth: grok-cli session` or `auth: XAI_API_KEY` (the name only). On failure it skips with `$0 spend` and `No model was called`.

### Limits

- **Stat-only.** An expired or revoked login still passes if the file metadata is right. The lane then fails at the call, not at the gate.
- **Whitespace-only.** A non-zero-size file that is only whitespace still passes, because the check does not open the file.
- **TOCTOU.** The gate checks the file, then `lane_cage.py` mounts it. The file can change in between.

The grok CLI has no `status`/`whoami`. `grok usage` talks to a background service and is not used here.
