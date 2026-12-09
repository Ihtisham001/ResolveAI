import { expect, test } from "./support/fixtures";
import { createTenant, newTicket, staffLogin } from "./support/tenant";

// SLA (P9-T1, P9-T2) against the real backend: an admin sets up a policy in Settings, a new ticket
// gets due times, the inbox and the workspace show them, and the analytics measure compliance.
// Overdue and at-risk tickets need time to pass; they are covered by the backend's tests.

test.use({
  // 409: the duplicate policy this spec submits on purpose.
  allowedConsole: /^Failed to load resource: the server responded with a status of (401|409) /,
});

test("an admin sets up an SLA policy and new tickets get due times", async ({ page, request }) => {
  const tenant = await createTenant(request, "sla");
  await staffLogin(page, tenant.org, tenant.admin);

  await page.goto("/app/settings/sla");
  await expect(page.getByText("No SLA policies yet")).toBeVisible();
  await page.getByRole("button", { name: "New policy" }).click();
  const form = page.getByRole("form", { name: "New SLA policy" });
  await form.getByLabel("Name").fill("Standard");
  await form.getByLabel("Priority").selectOption("medium");
  await form.getByLabel("First response (minutes)").fill("60");
  await form.getByLabel("Resolution (minutes)").fill("480");
  await expect(form.getByText("= 8 h")).toBeVisible();
  await form.getByRole("button", { name: "Add policy" }).click();
  const row = page.getByTestId("sla-row");
  await expect(row).toHaveCount(1);
  await expect(row).toContainText("Medium · Any category");
  await expect(row).toContainText("1 h");
  await expect(row).toContainText("Active");

  // A second active policy for the same target is refused, with the reason.
  await page.getByRole("button", { name: "New policy" }).click();
  await form.getByLabel("Name").fill("Duplicate");
  await form.getByLabel("First response (minutes)").fill("30");
  await form.getByLabel("Resolution (minutes)").fill("240");
  await form.getByRole("button", { name: "Add policy" }).click();
  await expect(form.getByText(/already covers this priority and category/)).toBeVisible();
  await form.getByRole("button", { name: "Cancel" }).click();

  // New tickets are medium priority: they get the policy's due times.
  const ticket = await newTicket(request, tenant, "Order arrived damaged");
  await page.goto("/app/inbox?view=all");
  const inboxRow = page.locator(`[data-reference="${ticket.reference}"]`);
  await expect(inboxRow.locator("[data-sla]")).toHaveAttribute("data-sla", "on_track");
  await expect(inboxRow.locator("[data-sla]")).toHaveText(/^Due in (59 min|1 h)$/);

  await page.getByRole("link", { name: "At risk" }).click();
  await expect(page.getByText("No tickets at risk")).toBeVisible();
  await page.getByRole("link", { name: "Breaching" }).click();
  await expect(page.getByText("No tickets breaching their SLA")).toBeVisible();

  await page.goto(`/app/tickets/${ticket.id}`);
  const sla = page.getByTestId("sla");
  await expect(sla.getByRole("list", { name: "SLA targets" })).toContainText(
    /First response: .+ · on track/,
  );
  await expect(sla.getByRole("list", { name: "SLA targets" })).toContainText(
    /Resolution: .+ · on track/,
  );

  // Analytics: nothing was due yet in the period, so compliance is measured but empty.
  await page.goto("/app/analytics");
  const tile = page.getByRole("region", { name: "Key figures" }).getByText("SLA compliance");
  await expect(tile.locator("..")).toContainText("met of 0 / 0 due");
});
