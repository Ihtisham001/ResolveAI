import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";

import { expect, test } from "./support/fixtures";
import { createTenant, newTicket, portalLogin, staffLogin } from "./support/tenant";

// Accessibility audit (P12): axe-core's WCAG 2.1 A and AA rules on the main pages, in the light
// theme, after each page has loaded its data. A violation fails with the rule, its impact and the
// offending elements. Interaction states (open dialogs, menus) are covered by the component tests'
// role queries, not here.

test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

async function audit(page: Page, label: string) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const found = results.violations.map(
    (v) =>
      `${v.id} (${v.impact ?? "?"}): ${v.help}\n    ${v.nodes
        .slice(0, 5)
        .map((n) => `${n.target.join(" ")}: ${n.html.slice(0, 160)} ${n.failureSummary ?? ""}`)
        .join("\n    ")}`,
  );
  expect(found, `${label}: accessibility violations`).toEqual([]);
}

test("public pages have no WCAG 2.1 AA violations", async ({ page }) => {
  for (const [path, heading] of [
    ["/login", "Log in"],
    ["/signup", /Create/],
  ] as const) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible();
    await audit(page, path);
  }
});

test("staff pages have no WCAG 2.1 AA violations", async ({ page, request }) => {
  const tenant = await createTenant(request, "a11y");
  const ticket = await newTicket(request, tenant, "Accessibility check ticket");
  await staffLogin(page, tenant.org, tenant.admin);
  await audit(page, "/app");

  const pages: [string, string | RegExp][] = [
    ["/app/inbox?view=all", "Inbox"],
    [`/app/tickets/${ticket.id}`, "Accessibility check ticket"],
    ["/app/kb", "Knowledge base"],
    ["/app/workload", "Workload"],
    ["/app/analytics", "Analytics"],
    ["/app/insights", "Insights"],
    ["/app/settings/team", /Team/],
    ["/app/settings/categories", "Categories"],
    ["/app/settings/sla", /SLA/],
    ["/app/settings/ai", /AI/],
  ];
  for (const [path, heading] of pages) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible();
    // Let the page's queries settle (skeletons are replaced by content).
    await expect(page.getByRole("status", { name: /^Loading/ })).toHaveCount(0);
    await audit(page, path);
  }
});

test("customer portal pages have no WCAG 2.1 AA violations", async ({ page, request }) => {
  const tenant = await createTenant(request, "a11y-portal");
  const ticket = await newTicket(request, tenant, "Portal accessibility ticket");
  await portalLogin(page, tenant.org, tenant.customer);
  await audit(page, "portal home");
  for (const [path, heading] of [
    [`/portal/${tenant.org.slug}/tickets/new`, /New|ticket/i],
    [`/portal/${tenant.org.slug}/tickets/${ticket.id}`, "Portal accessibility ticket"],
  ] as const) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible();
    await audit(page, path);
  }
});
