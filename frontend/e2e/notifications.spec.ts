import { apiRequest } from "./support/api";
import { expect, test } from "./support/fixtures";
import { createTenant, newTicket, staffChange, staffLogin } from "./support/tenant";

// In-app notifications (P4-T4, FR-2.13) against the real backend: the bell in the staff top bar.

// Anonymous session checks get 401 from /auth/refresh, which Chrome logs as a console error.
test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

test("an agent is notified of an assignment and a customer reply, and opens the ticket", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "nt-agent");
  const ticket = await newTicket(request, tenant, "Delivery address needs changing");
  await staffChange(request, tenant.admin.token, ticket.id, "POST", "/assign", {
    assignee_id: (await me(request, tenant.agent.token)).id,
  });

  await staffLogin(page, tenant.org, tenant.agent);
  const bell = page.getByRole("button", { name: /^Notifications/ });
  await expect(bell).toHaveAccessibleName("Notifications, 1 unread");
  await bell.click();
  const item = page.getByTestId("notification");
  await expect(item).toHaveCount(1);
  await expect(item).toContainText(`${tenant.admin.fullName} assigned you ${ticket.reference}`);
  await item.click();
  await expect(page.getByTestId("ticket-reference")).toHaveText(ticket.reference);
  await expect(bell).toHaveAccessibleName("Notifications");

  // The customer replies; opening the bell refreshes it. Message text is never shown in it.
  const reply = "The new address is 4 Elm Road, flat 2.";
  const replied = await apiRequest(request, "POST", `/portal/tickets/${ticket.id}/messages`, {
    token: tenant.customer.token,
    data: { body: reply },
  });
  expect(replied.status()).toBe(201);
  await bell.click();
  await expect(page.getByTestId("notification").first()).toContainText(
    `${tenant.customer.fullName} replied on ${ticket.reference}`,
  );
  await expect(bell).toHaveAccessibleName("Notifications, 1 unread");
  await expect(page.getByRole("list", { name: "Notifications" }).getByText(reply)).toHaveCount(0);
  await page.getByRole("button", { name: /mark all read/i }).click();
  await expect(bell).toHaveAccessibleName("Notifications");
  await expect(page.locator("[data-testid=notification][data-unread]")).toHaveCount(0);
});

test("admins are notified of an escalation; the agent who escalated is not", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "nt-admin");
  const ticket = await newTicket(request, tenant, "Charged twice for one order");
  await staffChange(request, tenant.agent.token, ticket.id, "POST", "/escalate", {
    reason: "Needs a finance refund",
  });

  await staffLogin(page, tenant.org, tenant.admin);
  const bell = page.getByRole("button", { name: /^Notifications/ });
  await expect(bell).toHaveAccessibleName("Notifications, 1 unread");
  await bell.click();
  await expect(page.getByTestId("notification")).toContainText(
    `${tenant.agent.fullName} escalated ${ticket.reference}`,
  );
  await expect(page.getByText("Needs a finance refund")).toHaveCount(0);

  const agentCount = await apiRequest(request, "GET", "/notifications/unread-count", {
    token: tenant.agent.token,
  });
  expect(await agentCount.json()).toEqual({ unread: 0 });
});

test("the bell fits a phone screen in dark mode", async ({ page, request }) => {
  const tenant = await createTenant(request, "nt-phone");
  const ticket = await newTicket(request, tenant, "A rather long subject for a small screen");
  await staffChange(request, tenant.agent.token, ticket.id, "POST", "/escalate", {
    reason: "Phone layout check",
  });
  await page.setViewportSize({ width: 375, height: 740 });
  await page.emulateMedia({ colorScheme: "dark" });
  await staffLogin(page, tenant.org, tenant.admin);
  await page.getByRole("button", { name: "Notifications, 1 unread" }).click();
  const item = page.getByTestId("notification");
  await expect(item).toBeVisible();
  const box = await item.boundingBox();
  expect(box && box.x >= 0 && box.x + box.width <= 375).toBe(true);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});

async function me(request: Parameters<typeof apiRequest>[0], token: string) {
  const response = await apiRequest(request, "GET", "/auth/me", { token });
  expect(response.status()).toBe(200);
  return ((await response.json()) as { user: { id: string } }).user;
}
