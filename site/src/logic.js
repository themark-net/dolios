// Dolios site routing rules. Kept out of worker.js: a Worker entry module may only export handlers.
export const CANONICAL_HOST = "dolios.ai";
export const HSTS = "max-age=31536000; includeSubDomains";

export function decide(url) {
  const host = url.hostname.toLowerCase();
  // workers.dev is the pre-DNS preview URL: serve it directly, never redirect it.
  if (host.endsWith(".workers.dev") || host === "localhost" || host === "127.0.0.1") return { action: "serve" };
  if (host !== CANONICAL_HOST || url.protocol !== "https:") {
    return { action: "redirect", location: "https://" + CANONICAL_HOST + url.pathname + url.search };
  }
  return { action: "serve" };
}
// No inline or third-party scripts on the landing page, so scripts are off entirely.
export const CSP = "default-src 'self'; script-src 'none'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'none'";
