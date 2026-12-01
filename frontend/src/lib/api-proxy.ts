/**
 * Same-origin API proxy (docs/SYSTEM_ARCHITECTURE.md §2).
 *
 * The browser only ever talks to the Next.js origin. Requests to `/api/*` are rewritten to the
 * FastAPI backend, so auth cookies (Phase 2) stay first-party and the backend needs no CORS.
 *
 * The backend URL is read from `RESOLVEAI_API_URL` on the server only. It is deliberately not a
 * `NEXT_PUBLIC_*` variable, so it is never shipped to the browser. Rewrites are resolved when
 * `next dev` starts and when `next build` runs, so a production build must have it set at build time.
 */

export const DEFAULT_API_URL = "http://127.0.0.1:8000";

/** Path prefix proxied to the backend. The backend serves its versioned API under `/api/v1`. */
export const API_PROXY_SOURCE = "/api/:path*";

/**
 * Validate and normalise the backend base URL.
 *
 * Only an origin is accepted (scheme, host, optional port). A path, query, fragment or
 * credentials would silently change where every API request goes, so they are rejected.
 */
export function resolveApiUrl(raw: string | undefined): string {
  const value = raw?.trim() || DEFAULT_API_URL;

  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`RESOLVEAI_API_URL is not a valid URL: "${value}"`);
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    throw new Error("RESOLVEAI_API_URL must use http or https");
  }
  if (url.username || url.password) {
    throw new Error("RESOLVEAI_API_URL must not contain credentials");
  }
  if (url.pathname !== "/" || url.search || url.hash) {
    throw new Error(
      "RESOLVEAI_API_URL must be an origin only, e.g. http://127.0.0.1:8000 (no path, query or fragment)",
    );
  }
  return url.origin;
}

export interface ProxyRewrite {
  source: string;
  destination: string;
}

/** The rewrite rule that forwards `/api/*` to the backend, path unchanged. */
export function apiProxyRewrite(raw: string | undefined): ProxyRewrite {
  return {
    source: API_PROXY_SOURCE,
    destination: `${resolveApiUrl(raw)}/api/:path*`,
  };
}
