import { expect, test } from "./support/fixtures";
import { createTenant, newTicket, staffLogin } from "./support/tenant";

// Workload and auto-assignment (P9-T3) against the real backend: an admin turns auto-assignment
// on, a new ticket goes to the only available agent, who is notified; the workload shows it and
// the admin changes the agent's capacity.

test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

test("an admin turns on auto-assignment and new tickets go to the available agent", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "workload");
  await staffLogin(page, tenant.org, tenant.admin);
  await page.getByRole("link", { name: "Workload" }).click();
  await expect(page.getByRole("heading", { name: "Workload" })).toBeVisible();

  const agentRow = page.getByTestId("workload-row").filter({ hasText: tenant.agent.fullName });
  await expect(agentRow).toContainText("Available");
  await expect(agentRow).toContainText("0 / 10");

  const toggle = page.getByLabel("Assign new tickets automatically");
  await expect(toggle).not.toBeChecked();
  await toggle.click(); // saves at once; the state follows the server
  await expect(toggle).toBeChecked();

  const ticket = await newTicket(request, tenant, "Lamp arrived broken");
  await page.reload();
  await expect(agentRow).toContainText("1 / 10");

  await agentRow.getByRole("button", { name: `Edit ${tenant.agent.fullName}` }).click();
  const form = page.getByRole("form", { name: `Assignment settings for ${tenant.agent.fullName}` });
  await form.getByLabel("Capacity (open tickets)").fill("5");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(agentRow).toContainText("1 / 5");

  await page.goto(`/app/tickets/${ticket.id}`);
  await expect(page.getByTestId("assignee")).toContainText(tenant.agent.fullName);
});
