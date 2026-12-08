import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import worker from "../src/worker.js";
import { decide, HSTS, CSP } from "../src/logic.js";

const here = dirname(fileURLToPath(import.meta.url));
const pub = join(here, "..", "public");
const env = { ASSETS: { fetch: async () => new Response("<html>ok</html>", { status: 200, headers: { "content-type": "text/html" } }) } };
const get = (u) => worker.fetch(new Request(u), env);

test("canonical https host is served with HSTS and no preload", async () => {
  const r = await get("https://dolios.ai/");
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("strict-transport-security"), HSTS);
  assert.ok(!/preload/i.test(r.headers.get("strict-transport-security")));
});

for (const [from, to] of [
  ["https://www.dolios.ai/a?b=1", "https://dolios.ai/a?b=1"],
  ["https://dolios.net/", "https://dolios.ai/"],
  ["https://www.dolios.net/x/", "https://dolios.ai/x/"],
  ["http://dolios.ai/", "https://dolios.ai/"],
  ["http://dolios.net/p", "https://dolios.ai/p"],
]) {
  test("301 " + from, async () => {
    const r = await get(from);
    assert.equal(r.status, 301);
    assert.equal(r.headers.get("location"), to);
  });
}

test("https redirect hops carry HSTS, preview host is never redirected", async () => {
  assert.equal((await get("https://dolios.net/")).headers.get("strict-transport-security"), HSTS);
  assert.equal(decide(new URL("https://dolios-site.example.workers.dev/")).action, "serve");
});

test("site copy has no legacy names and links to the repo", () => {
  const files = readdirSync(pub);
  const bad = new RegExp(["pf" + "y", "dean" + "ery", "men" + "tat"].join("|"), "i"); // built from parts so the legacy-name checker does not flag this guard
  for (const f of files) assert.ok(!bad.test(readFileSync(join(pub, f), "utf8")), f + " has a legacy name");
  const html = readFileSync(join(pub, "index.html"), "utf8");
  assert.ok(html.includes("https://github.com/themark-net/dolios"));
  assert.ok(html.includes('rel="canonical" href="https://dolios.ai/"'));
  assert.ok(!/\$\d|testimonial|pricing/i.test(html), "no pricing or testimonials");
});

test("every response carries a strict CSP", async () => {
  for (const u of ["https://dolios.ai/", "https://dolios.net/", "http://dolios.ai/", "https://dolios-site.example.workers.dev/"]) {
    const r = await get(u);
    const csp = r.headers.get("content-security-policy") || "";
    assert.equal(csp, CSP, u);
    assert.match(csp, /script-src 'none'/);
    assert.match(csp, /frame-ancestors 'none'/);
  }
});
