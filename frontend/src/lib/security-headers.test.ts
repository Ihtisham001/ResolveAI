import { describe, expect, it } from "vitest";

import {
  HSTS,
  INVITATION_SOURCE,
  PAGE_SOURCE,
  contentSecurityPolicy,
  httpsOnlyBuild,
  pageSecurityHeaders,
  securityHeaderRules,
} from "./security-headers";

const PRODUCTION_CSP =
  "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; " +
  "img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; object-src 'none'; " +
  "base-uri 'self'; form-action 'self'; frame-ancestors 'none'";

function directives(csp: string): Map<string, string[]> {
  return new Map(
    csp.split(";").map((part) => {
      const [name, ...sources] = part.trim().split(/\s+/);
      return [name, sources];
    }),
  );
}

describe("contentSecurityPolicy", () => {
  it("is exactly the approved production policy", () => {
    expect(contentSecurityPolicy({ dev: false, https: false })).toBe(PRODUCTION_CSP);
  });

  it("adds only 'unsafe-eval' to script-src in development", () => {
    const dev = directives(contentSecurityPolicy({ dev: true, https: false }));
    const prod = directives(contentSecurityPolicy({ dev: false, https: false }));
    expect(dev.get("script-src")).toEqual([...prod.get("script-src")!, "'unsafe-eval'"]);
    dev.delete("script-src");
    prod.delete("script-src");
    expect(dev).toEqual(prod);
  });

  it("never allows eval in production", () => {
    expect(contentSecurityPolicy({ dev: false, https: false })).not.toContain("unsafe-eval");
  });

  it.each([
    ["object-src", ["'none'"]],
    ["frame-ancestors", ["'none'"]],
    ["base-uri", ["'self'"]],
    ["form-action", ["'self'"]],
    ["default-src", ["'self'"]],
  ])("keeps %s locked down", (name, sources) => {
    for (const dev of [false, true]) {
      expect(directives(contentSecurityPolicy({ dev, https: false })).get(name)).toEqual(sources);
    }
  });

  it("does not pretend to be strict (partial CSP, SEC-FU-1)", () => {
    const csp = contentSecurityPolicy({ dev: false, https: false });
    expect(csp).toContain("script-src 'self' 'unsafe-inline'");
    expect(csp).not.toMatch(/nonce-|sha256-|strict-dynamic|require-trusted-types/);
  });

  it("leaves out upgrade-insecure-requests on builds served over HTTP", () => {
    expect(contentSecurityPolicy({ dev: false, https: false })).not.toContain(
      "upgrade-insecure-requests",
    );
  });
});

describe("pageSecurityHeaders", () => {
  it("sets the approved headers and no HSTS on builds served over HTTP", () => {
    const headers = Object.fromEntries(
      pageSecurityHeaders({ dev: false, https: false }).map(({ key, value }) => [key, value]),
    );
    expect(headers).toEqual({
      "Content-Security-Policy": PRODUCTION_CSP,
      "X-Frame-Options": "DENY",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "strict-origin-when-cross-origin",
      "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    });
    expect(Object.keys(headers)).not.toContain("Strict-Transport-Security");
  });
});

describe("securityHeaderRules", () => {
  it("covers every path except the /api proxy, then tightens the invitation page", () => {
    const rules = securityHeaderRules({ dev: false, https: false });
    expect(rules.map((rule) => rule.source)).toEqual([PAGE_SOURCE, INVITATION_SOURCE]);
    // Later rules win in Next.js, so the invitation override must come after the page rule.
    expect(rules[1].headers).toEqual([{ key: "Referrer-Policy", value: "no-referrer" }]);
  });

  it.each([
    ["/", true],
    ["/login", true],
    ["/invitations/accept", true],
    ["/_next/static/chunk.js", true],
    ["/apis", true],
    ["/api/v1/auth/me", false],
    ["/api/", false],
  ])("page rule pattern on %s applies=%s", (path, applies) => {
    // Next.js compiles `source` with path-to-regexp; this pattern is a plain regex group, so the
    // equivalent JavaScript regex is anchored on both ends.
    const regex = new RegExp(`^${PAGE_SOURCE.replace(/^\//, "\\/")}$`);
    expect(regex.test(path)).toBe(applies);
  });
});

describe("HTTPS-only builds (Phase 13)", () => {
  it("add only upgrade-insecure-requests to the production CSP", () => {
    expect(contentSecurityPolicy({ dev: false, https: true })).toBe(
      `${PRODUCTION_CSP}; upgrade-insecure-requests`,
    );
  });

  it("add only HSTS for one year on this host, without includeSubDomains or preload", () => {
    const http = pageSecurityHeaders({ dev: false, https: false });
    const https = pageSecurityHeaders({ dev: false, https: true });
    expect(HSTS).toBe("max-age=31536000");
    expect(https.filter(({ key }) => key !== "Content-Security-Policy")).toEqual([
      ...http.filter(({ key }) => key !== "Content-Security-Policy"),
      { key: "Strict-Transport-Security", value: HSTS },
    ]);
  });

  it.each([
    [{ VERCEL: "1" }, true],
    [{ RESOLVEAI_HTTPS: "true" }, true],
    [{ VERCEL: "1", RESOLVEAI_HTTPS: "false" }, false],
    [{ VERCEL: "1", NODE_ENV: "development" }, false],
    [{ RESOLVEAI_HTTPS: "true", NODE_ENV: "development" }, false],
    [{}, false],
    [{ RESOLVEAI_HTTPS: "1" }, false],
  ])("httpsOnlyBuild(%j) is %s", (env, expected) => {
    expect(httpsOnlyBuild(env)).toBe(expected);
  });
});
