# site/: dolios.ai

Static landing page + a tiny edge Worker, on Cloudflare Workers static assets.

| Path | What |
|---|---|
| public/ | The page (plain HTML + CSS, no build step) |
| src/logic.js, src/worker.js | dolios.ai is canonical. dolios.net, www.*, and plain http 301 to https://dolios.ai. HSTS on https responses, no preload. |
| wrangler.jsonc | Worker dolios-site, custom domains dolios.ai, www.dolios.ai, dolios.net, www.dolios.net |
| test/ | node --test "site/test/*.test.mjs" (redirects, HSTS, no legacy names, repo link) |

**Deploy:** push to main touching site/** runs .github/workflows/site-deploy.yml (tests, then wrangler deploy).
Repo secrets needed: CLOUDFLARE_API_TOKEN (Workers Scripts:Edit, Workers Routes:Edit, Zone:Read, DNS:Edit) and CLOUDFLARE_ACCOUNT_ID. The zones dolios.ai and dolios.net must be Active in that account first.

**Why here, not a new repo:** one product, one page, public repo, and the code it describes lives here. A new repo only adds a second place to keep in sync.
**Why not the product-site-template stack:** that template is the soap pre-launch kit (Astro, IPFS origin behind a Cloudflare Tunnel, Worker + D1 + KV + Turnstile waitlist). Dolios has no signup, no origin VM and no data, so it keeps the template's rules (no invented claims, pricing or testimonials; no TODOs or other domains in shipped markup) and drops the stack.

**Not done in code (needs the Cloudflare API or dashboard):** zone setting Always Use HTTPS (the Worker already redirects http to https), Email Routing for hello@dolios.ai.
