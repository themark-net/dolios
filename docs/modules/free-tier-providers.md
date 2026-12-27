# Free-tier providers

Dolios can optionally use OpenRouter, Cohere, and Tavily for public catalog data.
Local inference remains the primary path. Hosted providers are opt-in, and
DEPLOY_PROFILE=local-only disables all of them.

| Provider | Use in Dolios |
|---|---|
| OpenRouter | Free chat fallback after local inference fails, or an explicit second opinion |
| Cohere | Evidence and evaluation-queue reranking, or an explicit second opinion |
| Tavily | One-credit basic web searches for catalog intake and evaluation discovery |

Send only public data to these services. Free providers may retain or use
submitted content. Use Cohere trial keys only for non-commercial evaluation.

## Credentials

The easiest setup is one guided command, which creates a private key
directory and asks for each key at a hidden prompt:

```bash
python3 scripts/free_tier.py keys setup
```

See [key-store.md](key-store.md) for every `keys` command and the security
checks.

For each provider, Dolios checks these sources in order:

1. OPENROUTER_API_KEY, COHERE_API_KEY, or TAVILY_API_KEY
2. The file named by the corresponding *_API_KEY_FILE
3. The key store directory: DOLIOS_KEY_DIR, then DOLIOS_FREE_TIER_KEYS_DIR,
   then $XDG_CONFIG_HOME/dolios/keys or ~/.config/dolios/keys, using
   <directory>/<provider>.key
4. Only when no key directory was set explicitly: the older locations
   $XDG_CONFIG_HOME/free-tier-keys/<provider>.key and
   ~/.config/free-tier-keys/<provider>.key

The provider names are openrouter, cohere, and tavily. Key files must be
regular files owned by you with mode 0600, and the key directory must be
owned by you with mode 0700. Symlinks and keys stored inside a git checkout
are refused. A missing or invalid explicit source is an error; Dolios does
not silently switch to another credential. Never commit keys.

## Usage

```bash
python3 scripts/free_tier.py status
python3 scripts/free_tier.py keys setup
python3 scripts/free_tier.py keys status
python3 scripts/free_tier.py health --provider all

python3 scripts/free_tier.py ask "What is a local-first agent?" --free-tier-fallback
python3 scripts/free_tier.py second-opinion "Describe Ollama." --provider cohere
python3 scripts/free_tier.py search "Ollama documentation" --rerank

python3 scripts/catalog_fit_triage.py triage SLUG --free-tier-fallback
python3 scripts/catalog_fit_triage.py pending --free-tier-fallback
python3 scripts/catalog_fit_triage.py triage SLUG --second-opinion cohere
python3 scripts/catalog_fit_triage.py triage SLUG --web-context

python3 scripts/catalog_intake_dedupe.py owner/repo --web-search --rerank
python3 scripts/catalog_eval_queue.py --rerank "local agent tools" --limit 20
python3 scripts/catalog_eval_queue.py --web-search SLUG
```

status is offline. health makes one live request to each selected provider
and consumes free quota.

The standalone ask command tries Ollama, then Strata when both
DOLIOS_STRATA_URL and DOLIOS_STRATA_MODEL name a local OpenAI-compatible
endpoint and model, and finally free OpenRouter if enabled. Catalog triage
keeps its existing Ollama attempts, then tries configured Strata and free
OpenRouter when fallback is enabled.

Set DOLIOS_FREE_TIER_FALLBACK=1 to enable fallback for default triage and
ask without passing the flag. An explicitly selected triage model still
requires the flag. Replay does not use this environment opt-in.

Second opinions are advisory and are not stored. Intake prints search results
as JSON on stderr and preserves its normal stdout; search results do not become
catalog evidence or change a tier ceiling. The evaluation queue's advisory
options print results without changing the deterministic queue file.

## Limits and failures

- OpenRouter defaults to openrouter/free. DOLIOS_OPENROUTER_MODEL may select
  another model ending in :free. Paid models are rejected.
- Tavily always uses basic search, with generated answers and automatic
  parameter selection disabled.
- A local usage ledger under $XDG_STATE_HOME/dolios/ (default
  ~/.local/state/dolios/) limits each machine to 50 OpenRouter requests per
  UTC day, 1,000 Cohere requests per UTC month, and 1,000 Tavily searches per
  UTC month. It also enforces per-minute limits. Provider-side account limits
  still apply across machines.
- Requests have timeouts and do not follow redirects. The one exception is free
  OpenRouter chat: it sends reasoning {"effort": "none", "exclude": true} and a
  max_tokens of at least 512, and retries once when the free route returns no
  text, a network error, or HTTP 5xx. Auth, payment, rate-limit, quota, and
  paid-model errors are never retried. Each attempt reserves one request in the
  daily ledger.
- When free OpenRouter still fails in the opt-in fallback (ask --free-tier-fallback
  or triage --free-tier-fallback / DOLIOS_FREE_TIER_FALLBACK=1) and a Cohere key is
  configured, Cohere chat answers as the secondary fallback. The result records
  provider and model; triage records fallback_from as "<local model>; openrouter
  failed". If Cohere is not configured or also fails, the call fails closed.
  Nothing hosted is called unless fallback is opted in.
- Intake dedupe treats an http(s) URL as a duplicate when a stage card records the
  same address in source, github, catalog_github, homepage, url, huggingface, or a
  URL evidence item. Scheme, leading www., default ports, fragments, and trailing
  slashes are ignored; different paths or hosts are not duplicates.
- Tavily queries are anchored on the card source (or github) host, or
  github.com/owner/repo, for example "Conifer conifer.build documentation".
  Intake --web-search with a URL input searches that URL's host or repo instead
  of the mangled slug. The query is echoed as "query" in the search output.
- URL credentials (username[:password]@) are stripped from every http(s) URL in
  a name, source, or intake argument before a Tavily query, fallback slug, or
  intake slug is built. A credentialed URL still anchors on its host, for
  example "example.com documentation". A long name is shortened so the anchor
  stays within the 400-character query limit.
- Choice-level OpenRouter errors with code 400, 401, 402, 403, 404, or 429 are
  not retried.
- The loop logs "catalog-fit: free_tier_fallback=off (local-only)" when
  DEPLOY_PROFILE=local-only, and trims only surrounding whitespace from
  DOLIOS_FREE_TIER_FALLBACK, matching the Python check.
- Intake --web-search --rerank keeps "provider": "tavily" and adds
  "reranked_by": "cohere" plus "rerank_model" when Cohere reranks the results.
- scripts/catalog_loop.sh logs "catalog-fit: free_tier_fallback=on|off" before
  the triage step of each tick.
  Missing credentials, rate limits, and malformed responses fail closed.
  Known credentials are removed from outgoing payloads and returned results;
  provider error bodies are not reported.
- Web results are untrusted data and are neutralized before being returned.

## Verification and handoff

Run python3 -m unittest tests.test_free_tier_providers tests.test_key_store for offline tests.
The implementation is in dolioslib/free_tier_providers.py, with the CLI in
scripts/free_tier.py. Each machine that runs these commands needs its own
credential configuration. This change requires Tester and Reviewer approval
before landing because it adds hosted provider and credential-loading code.
