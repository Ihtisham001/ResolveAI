import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Two Vitest projects (P2-T7.1):
// - unit: pure logic (`*.test.ts`) in the Node environment, as before.
// - dom:  React components (`*.test.tsx`) in jsdom with React Testing Library.
// Browser end-to-end tests live in `e2e/` and run with Playwright (`pnpm e2e`), not Vitest.
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    projects: [
      {
        extends: true,
        test: {
          name: "unit",
          environment: "node",
          // Includes the E2E helpers' own unit tests (e2e/support); Playwright runs only *.spec.ts.
          include: ["src/**/*.test.ts", "e2e/support/**/*.test.ts"],
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          environment: "jsdom",
          include: ["src/**/*.test.tsx"],
          setupFiles: ["./vitest.setup.ts"],
        },
      },
    ],
  },
});
