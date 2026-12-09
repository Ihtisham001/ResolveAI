import { expect, test } from "./support/fixtures";
import { createTenant, staffLogin } from "./support/tenant";

// Insights (P10-T3) against the real backend: a new organisation has none yet; an admin runs the
// check now, which finds nothing without history, and a second run inside the cooldown is refused.
// Insight cards, status changes and evidence are covered by the component tests.

test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of (401|429) /,
});

test("an admin opens insights, runs the check and is told to wait before the next", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "insights");
  await staffLogin(page, tenant.org, tenant.admin);
  await page.getByRole("link", { name: "Insights" }).click();
  await expect(page.getByRole("heading", { name: "Insights" })).toBeVisible();
  await expect(page.getByTestId("empty-state")).toContainText("No new insights");

  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByRole("status")).toHaveText(/^Checked up to .+: no new insights\.$/);

  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.getByText(/^Too many requests\. Try again in \d+ s\.$/)).toBeVisible();
  await page.getByRole("button", { name: "All" }).click();
  await expect(page.getByTestId("empty-state")).toContainText("No insights yet");
});
