import { test as base, expect } from "@playwright/test";

/**
 * Shared Playwright fixtures. Import `test` and `expect` from here, not from @playwright/test.
 *
 * `consoleGuard` (automatic): fails the test if the page logs a console error, throws an
 * uncaught exception, or reports a Content Security Policy violation. Problems that only show up
 * in the browser console therefore fail CI instead of going unnoticed.
 */
export const test = base.extend<{ consoleGuard: void }>({
  consoleGuard: [
    async ({ page }, use) => {
      const problems: string[] = [];
      page.on("console", (message) => {
        const text = message.text();
        if (message.type() === "error" || /content security policy/i.test(text)) {
          problems.push(`console.${message.type()}: ${text}`);
        }
      });
      page.on("pageerror", (error) => problems.push(`uncaught: ${error.message}`));
      await use();
      expect(problems, "browser console problems").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
