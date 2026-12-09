import { expect, test } from "./support/fixtures";
import { createTenant, newTicket, staffLogin } from "./support/tenant";

// Analytics dashboard (P8-T3) against the real backend: an admin sees this organisation's figures,
// filters them and downloads a CSV; an agent has no Analytics page.

test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of (401|403) /,
});

test("an admin reads, filters and exports the analytics; agents have no access", async ({
  page,
  request,
  browser,
}) => {
  const tenant = await createTenant(request, "an");
  await newTicket(request, tenant, "Parcel never arrived");
  await newTicket(request, tenant, "Charged twice");

  await staffLogin(page, tenant.org, tenant.admin);
  await page.getByRole("link", { name: "Analytics" }).click();
  await expect(page.getByRole("heading", { name: "Analytics" })).toBeVisible();
  const figures = page.getByRole("region", { name: "Key figures" });
  const created = figures.getByText("Tickets created").locator("..");
  await expect(created).toContainText("2");
  await expect(created).toContainText("new");
  await expect(figures.getByText("SLA compliance").locator("..")).toContainText("Not configured");
  await expect(page.getByRole("cell", { name: tenant.agent.fullName })).toBeVisible();

  await page.getByLabel("Priority").selectOption("critical");
  await expect(created).toContainText("0");

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: /Summary CSV/ }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(
    /^analytics-summary-\d{4}-\d{2}-\d{2}-\d{4}-\d{2}-\d{2}\.csv$/,
  );

  const agentContext = await browser.newContext();
  const agentPage = await agentContext.newPage();
  await staffLogin(agentPage, tenant.org, tenant.agent);
  await expect(agentPage.getByRole("link", { name: "Analytics" })).toHaveCount(0);
  await agentContext.close();
});
