import { test as base, expect } from "@playwright/test";

/**
 * Shared Playwright fixtures. Import `test` and `expect` from here, not from @playwright/test.
 *
 * `consoleGuard` (automatic): fails the test if the page logs a console error, throws an
 * uncaught exception, or reports a Content Security Policy violation. Problems that only show up
 * in the browser console therefore fail CI instead of going unnoticed.
 *
 * `allowedConsole` (option, default none): one pattern for console messages a test provokes on
 * purpose, e.g. a CSP violation it is checking for: `test.use({ allowedConsole: /Refused/ })`.
 * (A single RegExp, not an array: Playwright reads an array in `test.use` as [value, options].)
 * Everything else still fails the test.
 */
export const test = base.extend<{ consoleGuard: void; allowedConsole: RegExp | null }>({
  allowedConsole: [null, { option: true }],
  consoleGuard: [
    async ({ page, allowedConsole }, use) => {
      const problems: string[] = [];
      const allowed = (text: string) => allowedConsole !== null && allowedConsole.test(text);
      page.on("console", (message) => {
        const text = message.text();
        if (
          (message.type() === "error" || /content security policy/i.test(text)) &&
          !allowed(text)
        ) {
          problems.push(`console.${message.type()}: ${text}`);
        }
      });
      page.on("pageerror", (error) => {
        if (!allowed(error.message)) problems.push(`uncaught: ${error.message}`);
      });
      await use();
      expect(problems, "browser console problems").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
