import type { Page } from "@playwright/test";

import { apiRequest } from "./support/api";
import { expect, test } from "./support/fixtures";
import {
  createTenant,
  newTicket,
  portalLogin,
  staffChange,
  staffLogin,
  type Ticket,
} from "./support/tenant";

// Ticket workspace (P4-T2) against the real backend. Includes the Phase 4 DoD flow: an agent
// replies in the workspace and the customer sees the reply in the portal, but never the note.

// Anonymous session checks get 401 from /auth/refresh, which Chrome logs as a console error.
test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

async function openWorkspace(page: Page, ticket: Ticket) {
  await page.goto(`/app/tickets/${ticket.id}`);
  await expect(page.getByTestId("ticket-reference")).toHaveText(ticket.reference);
}

function composer(page: Page) {
  return page.getByRole("form", { name: "Write a message" });
}

async function historyLines(page: Page): Promise<string[]> {
  await page.getByRole("tab", { name: "History" }).click();
  await expect(page.getByTestId("event").first()).toBeVisible();
  return page.getByTestId("event").allTextContents();
}

test("an agent replies from the workspace and the customer sees it, but not the note", async ({
  page,
  browser,
  request,
}) => {
  const tenant = await createTenant(request, "ws-reply");
  const ticket = await newTicket(request, tenant, "Charger stopped working");
  await staffLogin(page, tenant.org, tenant.agent);

  // From the inbox to the workspace.
  await page.goto("/app/inbox?view=unassigned");
  await page.getByRole("link", { name: ticket.subject }).click();
  await expect(page).toHaveURL(new RegExp(`/app/tickets/${ticket.id}$`));
  await expect(page.getByTestId("ticket-reference")).toHaveText(ticket.reference);

  // Take it and start working on it.
  await page.getByRole("button", { name: "Assign to me" }).click();
  await expect(page.getByTestId("assignee")).toHaveText("Avery Agent (you)");
  await page.getByLabel("Change status").selectOption("in_progress");
  await expect(page.getByRole("status")).toHaveText("Status changed.");
  await expect(
    page.getByRole("complementary", { name: "Ticket details" }).getByText("In progress"),
  ).toBeVisible();

  // A public reply and an internal note.
  const form = composer(page);
  await form.getByLabel("Reply to the customer").fill("A replacement charger is on its way.");
  await form.getByRole("button", { name: "Send reply" }).click();
  await expect(form.getByText("Reply sent.")).toBeVisible();
  await form.getByRole("radio", { name: "Internal note" }).click();
  await form
    .getByLabel("Note for the team (not visible to the customer)")
    .fill("Known batch issue: internal only.");
  await form.getByRole("button", { name: "Add note" }).click();
  await expect(form.getByText("Note added.")).toBeVisible();

  const messages = page.getByTestId("message");
  await expect(messages).toHaveCount(3);
  await expect(messages.nth(1)).toHaveAttribute("data-visibility", "public");
  await expect(messages.nth(2)).toHaveAttribute("data-visibility", "internal");
  await expect(messages.nth(2)).toContainText("Internal note");
  // The first public reply is the first response.
  await expect(
    page.getByRole("complementary", { name: "Ticket details" }).getByText("First response"),
  ).toBeVisible();

  // The customer, in their own browser session, sees the reply and never the note.
  const customerContext = await browser.newContext();
  const customerPage = await customerContext.newPage();
  await portalLogin(customerPage, tenant.org, tenant.customer);
  await customerPage.getByTestId("ticket-row").filter({ hasText: ticket.reference }).click();
  const conversation = customerPage.getByTestId("message");
  await expect(conversation).toHaveCount(2);
  await expect(conversation.nth(1)).toContainText("A replacement charger is on its way.");
  await expect(conversation.nth(1)).toContainText("Avery Agent");
  await expect(customerPage.getByText("Known batch issue")).toHaveCount(0);
  await customerContext.close();
});

test("priority, category and status changes are recorded in the history", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "ws-history");
  const ticket = await newTicket(request, tenant, "Invoice shows the wrong address");
  const categories = (await (
    await apiRequest(request, "GET", "/ticket-categories", { token: tenant.admin.token })
  ).json()) as { id: string; name: string; is_active: boolean }[];
  const category = categories.find((item) => item.is_active);
  expect(category).toBeDefined();

  await staffLogin(page, tenant.org, tenant.agent);
  await openWorkspace(page, ticket);

  // Only the moves the server allows are offered: from Open, just In progress.
  await expect(page.getByLabel("Change status").locator("option:not([disabled])")).toHaveText([
    "In progress",
  ]);

  await page.getByLabel("Priority").selectOption("high");
  await expect(page.getByRole("status")).toHaveText("Ticket updated.");
  await page.getByLabel("Category").selectOption(category!.id);
  await expect(page.getByLabel("Category")).toHaveValue(category!.id);
  await page.getByLabel("Change status").selectOption("in_progress");
  await expect(page.getByLabel("Change status").locator("option:not([disabled])")).toHaveText([
    "Pending",
    "Resolved",
  ]);

  await expect
    .poll(() => historyLines(page))
    .toEqual([
      expect.stringContaining("created the ticket"),
      expect.stringContaining("You changed the priority from Medium to High"),
      expect.stringContaining(`You changed the category from none to ${category!.name}`),
      expect.stringContaining("You changed the status from Open to In progress"),
    ]);
});

test("a closed ticket takes internal notes only", async ({ page, request }) => {
  const tenant = await createTenant(request, "ws-closed");
  const ticket = await newTicket(request, tenant, "Delivery was late");
  for (const status of ["in_progress", "resolved", "closed"]) {
    await staffChange(request, tenant.admin.token, ticket.id, "POST", "/status", { status });
  }
  await staffLogin(page, tenant.org, tenant.agent);
  await openWorkspace(page, ticket);
  await expect(page.getByText(/Closed tickets cannot be changed/)).toBeVisible();
  await expect(page.getByLabel("Change status")).toHaveCount(0);
  const form = composer(page);
  await expect(form.getByRole("radio", { name: "Reply" })).toBeDisabled();
  await form
    .getByLabel("Note for the team (not visible to the customer)")
    .fill("Customer called again; nothing to do.");
  await form.getByRole("button", { name: "Add note" }).click();
  await expect(form.getByText("Note added.")).toBeVisible();
  await expect(page.getByTestId("message").last()).toHaveAttribute("data-visibility", "internal");
});

test.describe("conflicts, errors and layout", () => {
  // These tests provoke 404, 409 and 500 answers on purpose; Chrome logs each as a console error.
  test.use({
    allowedConsole:
      /^Failed to load resource: the server responded with a status of (401|404|409|500) /,
  });

  test("a change based on an old version is refused and the page reloads", async ({
    page,
    request,
  }) => {
    const tenant = await createTenant(request, "ws-conflict");
    const ticket = await newTicket(request, tenant, "Refund not received");
    await staffLogin(page, tenant.org, tenant.agent);
    await openWorkspace(page, ticket);
    await expect(page.getByLabel("Priority")).toHaveValue("medium");

    // Someone else changes the ticket after the page loaded it.
    await staffChange(request, tenant.admin.token, ticket.id, "PATCH", "", {
      priority: "critical",
    });

    await page.getByLabel("Change status").selectOption("in_progress");
    await expect(
      page.getByText("The ticket was changed by someone else. Reload it and try again."),
    ).toBeVisible();
    // The page reloaded the ticket: it shows the other change, and the retry succeeds.
    await expect(page.getByLabel("Priority")).toHaveValue("critical");
    await page.getByLabel("Change status").selectOption("in_progress");
    await expect(page.getByRole("status")).toHaveText("Status changed.");
  });

  test("unknown tickets, failing loads, phone width and dark mode", async ({ page, request }) => {
    const tenant = await createTenant(request, "ws-layout");
    const ticket = await newTicket(
      request,
      tenant,
      "A rather long subject line that should wrap nicely on a small phone screen",
    );
    await page.setViewportSize({ width: 375, height: 740 });
    await page.emulateMedia({ colorScheme: "dark" });
    await staffLogin(page, tenant.org, tenant.agent);
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);

    await page.goto("/app/tickets/0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b");
    await expect(page.getByText("Ticket not found")).toBeVisible();

    await openWorkspace(page, ticket);
    await expect(page.getByTestId("message")).toHaveCount(1);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);

    // A failing load shows the error state; "Try again" recovers once the API answers again.
    let fail = true;
    await page.route(`**/api/v1/tickets/${ticket.id}`, (route) =>
      fail
        ? route.fulfill({
            status: 500,
            contentType: "application/problem+json",
            headers: { "X-Request-ID": "e2e-request-id" },
            body: JSON.stringify({ type: "about:blank#internal-error", title: "Internal error" }),
          })
        : route.continue(),
    );
    await page.reload();
    const error = page.getByTestId("error-state");
    await expect(error).toContainText("Could not load this ticket");
    await expect(error).toContainText("Request ID: e2e-request-id");
    fail = false;
    await error.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByTestId("ticket-reference")).toHaveText(ticket.reference);
  });
});
