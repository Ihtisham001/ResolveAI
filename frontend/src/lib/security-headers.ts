/**
 * HTTP security headers for every page (P2-T7.2; docs/SECURITY_DESIGN.md §5).
 *
 * Set through `next.config.ts` `headers()`, so they need no per-request code and keep partial
 * prerendering / `cacheComponents` intact (pages stay static).
 *
 * **This is a partial Content Security Policy.** `script-src` allows `'unsafe-inline'` because
 * the theme script in <head> and Next.js's own bootstrap scripts are inline, and a nonce-based
 * policy would require dynamic rendering of every page (incompatible with partial prerendering).
 * It does NOT stop injected inline scripts. The strict policy is follow-up SEC-FU-1.
 * HSTS and `upgrade-insecure-requests` are deferred to deployment (Phase 13): local development
 * and CI are served over plain HTTP.
 *
 * Responses proxied from the backend under `/api/*` are not touched: the backend owns its own
 * headers (follow-up SEC-FU-2).
 */

export interface Header {
  key: string;
  value: string;
}

export interface HeaderRule {
  source: string;
  headers: Header[];
}

/** Every path except the backend proxy (`/api/...`). Matches `/` as well. */
export const PAGE_SOURCE = "/((?!api/).*)";

/** Invitation links carry a token in the URL fragment; never send a Referer from that page. */
export const INVITATION_SOURCE = "/invitations/accept";

export interface SecurityHeaderOptions {
  /** `next dev`: React's development tooling needs `eval`. Never true for a production build. */
  dev: boolean;
}

export function contentSecurityPolicy({ dev }: SecurityHeaderOptions): string {
  const directives: [string, string[]][] = [
    ["default-src", ["'self'"]],
    // Partial: 'unsafe-inline' is required without nonces (see the module comment, SEC-FU-1).
    ["script-src", ["'self'", "'unsafe-inline'", ...(dev ? ["'unsafe-eval'"] : [])]],
    ["style-src", ["'self'", "'unsafe-inline'"]],
    ["img-src", ["'self'", "blob:", "data:"]],
    ["font-src", ["'self'"]],
    ["connect-src", ["'self'"]],
    ["object-src", ["'none'"]],
    ["base-uri", ["'self'"]],
    ["form-action", ["'self'"]],
    ["frame-ancestors", ["'none'"]],
  ];
  return directives.map(([name, sources]) => `${name} ${sources.join(" ")}`).join("; ");
}

export const PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()";

export function pageSecurityHeaders(options: SecurityHeaderOptions): Header[] {
  return [
    { key: "Content-Security-Policy", value: contentSecurityPolicy(options) },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
    { key: "Permissions-Policy", value: PERMISSIONS_POLICY },
  ];
}

/**
 * Rules for `next.config.ts` `headers()`. Order matters: when two rules set the same header, the
 * later one wins, so the invitation page's stricter Referrer-Policy comes last.
 */
export function securityHeaderRules(options: SecurityHeaderOptions): HeaderRule[] {
  return [
    { source: PAGE_SOURCE, headers: pageSecurityHeaders(options) },
    {
      source: INVITATION_SOURCE,
      headers: [{ key: "Referrer-Policy", value: "no-referrer" }],
    },
  ];
}
