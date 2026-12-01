import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

// Unit tests only (pure logic, Node environment). Component tests with a DOM and Playwright E2E
// are added when there are real screens to test.
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
