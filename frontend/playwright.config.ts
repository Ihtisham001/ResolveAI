import { defineConfig, devices } from "@playwright/test";

// Browser end-to-end tests (P2-T7.1). They run against `next start` (a production build) whose
// `/api/*` proxy forwards to the real FastAPI backend of the Docker Compose stack.
//
// Prerequisites (see frontend/README.md "End-to-end tests"):
// - the Compose stack is running with RESOLVEAI_AUTH_RATE_LIMIT_PER_MINUTE raised in .env;
// - `pnpm build` has run with RESOLVEAI_API_URL pointing at that backend (rewrites are fixed at
//   build time).
//
// Deterministic by design: Chromium only, one worker, no retries (a flaky test must fail, not be
// hidden by a retry).
const PORT = Number(process.env.E2E_PORT ?? 3100);
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "./e2e",
  // Only *.spec.ts are browser tests; *.test.ts under e2e/support are Vitest unit tests.
  testMatch: "**/*.spec.ts",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  outputDir: "test-results",
  use: {
    baseURL: BASE_URL,
    // Evidence is kept only for failing tests (and uploaded by CI only on failure).
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `pnpm exec next start --hostname 127.0.0.1 --port ${PORT}`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: {
      RESOLVEAI_API_URL: process.env.RESOLVEAI_API_URL ?? "http://127.0.0.1:8000",
    },
  },
});
