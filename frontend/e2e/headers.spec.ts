import { contentSecurityPolicy, pageSecurityHeaders } from "../src/lib/security-headers";
import { apiRequest } from "./support/api";
import { expect, test } from "./support/fixtures";

// Security headers and the partial CSP (P2-T7.2), checked against the production build.

test("pages carry the security headers and the production CSP, and stay prerendered", async ({
  page,
}) => {
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  const headers = await response!.allHeaders();
  for (const { key, value } of pageSecurityHeaders({ dev: false, https: false })) {
    expect(headers[key.toLowerCase()], key).toBe(value);
  }
  expect(headers["content-security-policy"]).not.toContain("unsafe-eval");
  expect(headers["strict-transport-security"]).toBeUndefined(); // HSTS: HTTPS-only builds
  // Static configuration must not cost prerendering (cacheComponents / partial prerendering).
  const prerender = (await response!.headersArray()).filter(
    (header) => header.name.toLowerCase() === "x-nextjs-prerender",
  );
  expect(prerender.map((header) => header.value)).toContain("1");
});

test("the page works under the CSP: no violations, and the inline theme script ran", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "ResolveAI" })).toBeVisible();
  // The theme script in <head> sets color-scheme before first paint; it must not be blocked.
  const colorScheme = await page.evaluate(() => document.documentElement.style.colorScheme);
  expect(["light", "dark"]).toContain(colorScheme);
  await page.getByRole("button", { name: "Toggle dark mode" }).click();
  // consoleGuard fails the test on any CSP violation or console error.
});

/**
 * Runs the two CSP probes the way injected markup would run: the page creates the <script>
 * elements, and `eval` is deferred to a later task with setTimeout(fn). Deferring matters:
 * Chrome lets code generation through while a DevTools `Runtime.evaluate` call is in progress,
 * and Playwright's page.evaluate()/addScriptTag() use it, so a synchronous eval inside them would
 * succeed even under this CSP.
 */
async function probeCsp(page: import("@playwright/test").Page) {
  await page.goto("/");
  const dataScript = await page.evaluate(
    () =>
      new Promise<string>((resolve) => {
        const script = document.createElement("script");
        script.src = "data:text/javascript,window.__dataScriptRan=true";
        script.onload = () => resolve("loaded");
        script.onerror = () => resolve("blocked");
        document.head.append(script);
      }),
  );
  await page.evaluate(() => {
    const script = document.createElement("script");
    script.textContent =
      "setTimeout(function(){try{eval('1');window.__evalResult='allowed'}" +
      "catch(e){window.__evalResult='blocked:'+e.name}},0)";
    document.head.append(script);
  });
  const evalResult = await (
    await page.waitForFunction(() => (window as unknown as { __evalResult?: string }).__evalResult)
  ).jsonValue();
  return { dataScript, evalResult };
}

test.describe("the CSP is enforced, not just sent", () => {
  test.use({
    allowedConsole:
      /Loading the script 'data:|Evaluating a string as JavaScript violates|EvalError/,
  });

  test("blocks data: scripts and eval in the production build", async ({ page }) => {
    expect(await probeCsp(page)).toEqual({
      dataScript: "blocked",
      evalResult: "blocked:EvalError",
    });
    // Inline scripts stay allowed ('unsafe-inline', the documented gap SEC-FU-1): the theme
    // script in <head> runs, as the previous test shows.
  });
});

test.describe("control: the same probes without a CSP", () => {
  test.use({ bypassCSP: true });

  test("would succeed, so the enforcement test can detect a missing policy", async ({ page }) => {
    expect(await probeCsp(page)).toEqual({ dataScript: "loaded", evalResult: "allowed" });
  });
});

test("the invitation page never sends a Referer", async ({ request }) => {
  // The page itself arrives in P2-T7.5; the header rule already applies to the path.
  const response = await request.get("/invitations/accept");
  expect(response.headers()["referrer-policy"]).toBe("no-referrer");
  expect(response.headers()["content-security-policy"]).toBe(
    contentSecurityPolicy({ dev: false, https: false }),
  );
});

test("responses proxied from the backend under /api are passed through untouched", async ({
  request,
}) => {
  const response = await apiRequest(request, "GET", "/auth/me");
  expect(response.status()).toBe(401);
  expect(response.headers()["www-authenticate"]).toMatch(/^Bearer\b/);
  // The backend's own API headers (SEC-FU-2) arrive as sent; Next.js adds none of its page
  // headers (its page CSP, Permissions-Policy) on top.
  const headers = response.headers();
  expect(headers["content-security-policy"]).toBe("default-src 'none'; frame-ancestors 'none'");
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(headers["x-frame-options"]).toBe("DENY");
  expect(headers["cache-control"]).toBe("no-store");
  expect(headers["permissions-policy"]).toBeUndefined();
});
