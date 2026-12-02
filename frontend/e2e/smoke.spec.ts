import { apiRequest } from "./support/api";
import { expect, test } from "./support/fixtures";

// Smoke tests for the E2E foundation (P2-T7.1): the production build serves pages, the same-origin
// `/api` proxy reaches the real backend, and the CI-only auth rate limit is in effect.

test("the placeholder home page renders without console errors", async ({ page }) => {
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  await expect(page.getByRole("heading", { level: 1, name: "ResolveAI" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Toggle dark mode" })).toBeVisible();
  // consoleGuard (automatic fixture) fails the test on any console error.
});

test("the API proxy reaches the backend: /auth/me without a token is 401", async ({ request }) => {
  const response = await apiRequest(request, "GET", "/auth/me");
  expect(response.status()).toBe(401);
  expect(response.headers()["www-authenticate"]).toMatch(/^Bearer\b/);
  expect(response.headers()["content-type"]).toContain("application/problem+json");
  const body = await response.json();
  expect(body.status).toBe(401);
  expect(body.type).toMatch(/not-authenticated$/);
});

test("the CI-only auth rate limit is raised: 15 rapid refreshes are 401, never 429", async ({
  request,
}) => {
  // The default limit is 10 requests/min per client IP on public auth endpoints, so with the
  // default these 15 calls would include 429s. A 401 (no refresh cookie) proves each request
  // passed the rate limiter and the CSRF check and reached the session check.
  const responses = await Promise.all(
    Array.from({ length: 15 }, () => apiRequest(request, "POST", "/auth/refresh", { csrf: true })),
  );
  const statuses = responses.map((response) => response.status());
  expect(statuses, "set RESOLVEAI_AUTH_RATE_LIMIT_PER_MINUTE in .env (see README)").toEqual(
    Array(15).fill(401),
  );
});
