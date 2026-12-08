// Dolios site edge: one canonical host, always HTTPS, HSTS (no preload), static assets.
import { decide, HSTS, CSP } from "./logic.js";

function secure(res, url) {
  const h = new Headers(res.headers);
  if (url.protocol === "https:" && !url.hostname.endsWith(".workers.dev")) h.set("Strict-Transport-Security", HSTS);
  h.set("X-Content-Type-Options", "nosniff");
  h.set("Content-Security-Policy", CSP);
  h.set("Referrer-Policy", "strict-origin-when-cross-origin");
  return new Response(res.body, { status: res.status, statusText: res.statusText, headers: h });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const d = decide(url);
    if (d.action === "redirect") {
      // HSTS is only honored over HTTPS; the https hops (dolios.net, www) carry it, the plain-http hop cannot.
      const res = new Response(null, { status: 301, headers: { Location: d.location } });
      return secure(res, url);
    }
    return secure(await env.ASSETS.fetch(request), url);
  },
};
