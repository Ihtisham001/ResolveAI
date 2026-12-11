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
  await expect(page.getByRole("status").filter({ hasText: "Status changed." })).toHaveText(
    "Status changed.",
  );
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

  await page.getByLabel("Priority", { exact: true }).selectOption("high");
  await expect(page.getByRole("status").filter({ hasText: "Ticket updated." })).toHaveText(
    "Ticket updated.",
  );
  await page.getByLabel("Category", { exact: true }).selectOption(category!.id);
  await expect(page.getByLabel("Category", { exact: true })).toHaveValue(category!.id);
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

// ------------------------------------------------------- P4-T3: assigning others, escalation

test("an admin assigns a ticket to an agent with the picker, and the agent finds it in Mine", async ({
  page,
  browser,
  request,
}) => {
  const tenant = await createTenant(request, "ws-assign");
  const ticket = await newTicket(request, tenant, "Parcel delivered to the wrong address");
  await staffLogin(page, tenant.org, tenant.admin);
  await openWorkspace(page, ticket);

  await page.getByRole("button", { name: "Assign to…" }).click();
  const dialog = page.getByRole("dialog");
  const staffList = dialog.getByRole("list", { name: "Staff" });
  await expect(staffList.getByRole("button")).toHaveCount(2); // the admin and Avery
  await dialog.getByLabel("Search staff").fill("avery");
  await expect(staffList.getByRole("button")).toHaveCount(1);
  await staffList.getByRole("button", { name: /Avery Agent/ }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByTestId("assignee")).toHaveText("Avery Agent");
  await expect(page.getByRole("status").filter({ hasText: "Assignment changed." })).toHaveText(
    "Assignment changed.",
  );
  await expect
    .poll(() => historyLines(page))
    .toContainEqual(expect.stringContaining("You assigned the ticket to Avery Agent"));

  // Avery, in their own session, has it in Mine and cannot reassign it to others.
  const agentContext = await browser.newContext();
  const agentPage = await agentContext.newPage();
  await staffLogin(agentPage, tenant.org, tenant.agent);
  await agentPage.goto("/app/inbox?view=mine");
  await agentPage.getByRole("link", { name: ticket.subject }).click();
  await expect(agentPage.getByTestId("assignee")).toHaveText("Avery Agent (you)");
  await expect(agentPage.getByRole("button", { name: "Unassign" })).toBeVisible();
  await expect(agentPage.getByRole("button", { name: "Assign to…" })).toHaveCount(0);
  await agentContext.close();
});

test("an agent escalates with a reason; admins see it, the customer sees In progress", async ({
  page,
  browser,
  request,
}) => {
  const tenant = await createTenant(request, "ws-escalate");
  const ticket = await newTicket(request, tenant, "Charged twice for one order");
  const reason = "Duplicate charge needs a finance refund.";
  await staffLogin(page, tenant.org, tenant.agent);
  await openWorkspace(page, ticket);
  await page.getByRole("button", { name: "Assign to me" }).click();
  await expect(page.getByTestId("assignee")).toHaveText("Avery Agent (you)");

  await page.getByRole("button", { name: "Escalate" }).click();
  const form = page.getByRole("form", { name: "Escalate ticket" });
  await form.getByRole("button", { name: "Escalate" }).click();
  await expect(form.getByText("Give a reason for the escalation.")).toBeVisible();
  await form.getByLabel("Reason").fill(reason);
  await form.getByRole("button", { name: "Escalate" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();
  await expect(page.getByRole("status").filter({ hasText: "Ticket escalated." })).toHaveText(
    "Ticket escalated.",
  );
  const details = page.getByRole("complementary", { name: "Ticket details" });
  await expect(details.getByText("Escalated", { exact: true })).toBeVisible();
  // The assignee stays (D-P4T3-3) and a second escalation is not offered.
  await expect(page.getByTestId("assignee")).toHaveText("Avery Agent (you)");
  await expect(page.getByRole("button", { name: "Escalate" })).toHaveCount(0);
  await expect
    .poll(() => historyLines(page))
    .toContainEqual(expect.stringMatching(/You escalated the ticket.*Duplicate charge/));

  // The customer sees In progress, never the escalation or its reason.
  const customerContext = await browser.newContext();
  const customerPage = await customerContext.newPage();
  await portalLogin(customerPage, tenant.org, tenant.customer);
  const row = customerPage.getByTestId("ticket-row").filter({ hasText: ticket.reference });
  await expect(row).toContainText("In progress");
  await expect(row).not.toContainText("Escalated");
  await row.click();
  await expect(customerPage.getByTestId("message").first()).toBeVisible();
  await expect(customerPage.getByText("Escalated")).toHaveCount(0);
  await expect(customerPage.getByText(reason)).toHaveCount(0);
  await customerContext.close();

  // An admin finds it in the Escalated view and moves it back to In progress.
  const adminContext = await browser.newContext();
  const adminPage = await adminContext.newPage();
  await staffLogin(adminPage, tenant.org, tenant.admin);
  await adminPage.goto("/app/inbox?view=escalated");
  await adminPage.getByRole("link", { name: ticket.subject }).click();
  await expect(adminPage.getByTestId("ticket-reference")).toHaveText(ticket.reference);
  await adminPage.getByLabel("Change status").selectOption("in_progress");
  await expect(adminPage.getByRole("status").filter({ hasText: "Status changed." })).toHaveText(
    "Status changed.",
  );
  const adminDetails = adminPage.getByRole("complementary", { name: "Ticket details" });
  await expect(adminDetails.getByText("Earlier")).toBeVisible();
  await expect(adminPage.getByRole("button", { name: "Escalate" })).toBeVisible();
  await adminPage.goto("/app/inbox?view=escalated");
  await expect(adminPage.getByTestId("empty-state")).toBeVisible();
  await adminContext.close();
});

test("the picker and the escalation dialog fit a phone screen in dark mode", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "ws-dialogs");
  const ticket = await newTicket(request, tenant, "Screen flickers after the update");
  await page.setViewportSize({ width: 375, height: 740 });
  await page.emulateMedia({ colorScheme: "dark" });
  await staffLogin(page, tenant.org, tenant.admin);
  await openWorkspace(page, ticket);
  const overflow = () =>
    page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );

  await page.getByRole("button", { name: "Assign to…" }).click();
  await expect(page.getByRole("dialog").getByRole("list", { name: "Staff" })).toBeVisible();
  expect(await overflow()).toBeLessThanOrEqual(0);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();

  await page.getByRole("button", { name: "Escalate" }).click();
  await expect(page.getByRole("form", { name: "Escalate ticket" })).toBeVisible();
  expect(await overflow()).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();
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
    await expect(page.getByLabel("Priority", { exact: true })).toHaveValue("medium");

    // Someone else changes the ticket after the page loaded it.
    await staffChange(request, tenant.admin.token, ticket.id, "PATCH", "", {
      priority: "critical",
    });

    await page.getByLabel("Change status").selectOption("in_progress");
    await expect(
      page.getByText("The ticket was changed by someone else. Reload it and try again."),
    ).toBeVisible();
    // The page reloaded the ticket: it shows the other change, and the retry succeeds.
    await expect(page.getByLabel("Priority", { exact: true })).toHaveValue("critical");
    await page.getByLabel("Change status").selectOption("in_progress");
    await expect(page.getByRole("status").filter({ hasText: "Status changed." })).toHaveText(
      "Status changed.",
    );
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
    // The customer panel (P4-T3b) is loaded before the width is measured.
    await expect(page.getByText("No other tickets.")).toBeVisible();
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

test("an agent sees the customer's profile, other tickets and past CSAT beside the ticket", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "ws-customer");
  const earlier = await newTicket(request, tenant, "Wrong size delivered");
  await staffChange(request, tenant.admin.token, earlier.id, "POST", "/status", {
    status: "in_progress",
  });
  await staffChange(request, tenant.admin.token, earlier.id, "POST", "/status", {
    status: "resolved",
  });
  const rated = await apiRequest(request, "POST", `/portal/tickets/${earlier.id}/feedback`, {
    token: tenant.customer.token,
    data: { rating: 4, comment: "Swapped quickly, thanks" },
  });
  expect(rated.status()).toBe(201);
  const current = await newTicket(request, tenant, "Parcel marked delivered but missing");

  await staffLogin(page, tenant.org, tenant.agent);
  await openWorkspace(page, current);
  const panel = page.getByTestId("customer-panel");
  await expect(panel.getByTestId("customer-name")).toHaveText(tenant.customer.fullName);
  await expect(panel.getByRole("link", { name: tenant.customer.email })).toBeVisible();
  await expect(panel.getByTestId("customer-ticket-counts")).toHaveText("Tickets2Open1Resolved1");
  const csat = panel.getByTestId("customer-csat");
  await expect(csat.getByText("100%")).toBeVisible();
  await expect(csat.getByText("1 of 1 rating at 4 or 5 · average 4.0 / 5")).toBeVisible();
  await expect(csat.getByText("Swapped quickly, thanks")).toBeVisible();

  // The other ticket is listed (the current one is not) and opens in the workspace.
  const others = panel.getByRole("list", { name: "Other tickets" });
  await expect(others.getByRole("link")).toHaveText(["Wrong size delivered"]);
  await others.getByRole("link", { name: "Wrong size delivered" }).click();
  await expect(page.getByTestId("ticket-reference")).toHaveText(earlier.reference);
  await expect(panel.getByRole("list", { name: "Other tickets" }).getByRole("link")).toHaveText([
    "Parcel marked delivered but missing",
  ]);
});

test("an agent links a possible duplicate after confirming, and both histories show it", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "ws-similar");
  const earlier = await newTicket(request, tenant, "Charged twice for one order");
  const current = await newTicket(request, tenant, "Double charge on my card");

  // CI's stack runs no worker, so nothing is embedded: the similar list is the one stubbed call.
  // Links, history and permissions are the real API.
  await page.route(`**/api/v1/tickets/${current.id}/similar`, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ticket_id: current.id,
        state: "ready",
        model: { name: "all-minilm-l6-v2-onnx", version: "emb-e2e" },
        duplicate_threshold: 0.95,
        suggestions_enabled: true,
        window_days: 365,
        items: [
          {
            ticket: {
              id: earlier.id,
              reference: earlier.reference,
              subject: earlier.subject,
              status: "open",
              priority: "medium",
              category: null,
              created_at: new Date().toISOString(),
              resolved_at: null,
              latest_agent_reply: null,
            },
            similarity: 0.97,
            possible_duplicate: true,
            links: [],
          },
        ],
      }),
    }),
  );

  await staffLogin(page, tenant.org, tenant.agent);
  await openWorkspace(page, current);
  const panel = page.getByTestId("similar-panel");
  const item = panel.getByTestId("similar-item");
  await expect(item).toContainText(earlier.reference);
  await expect(item).toContainText("97%");
  await expect(item.getByTestId("possible-duplicate")).toBeVisible();
  await expect(panel.getByTestId("similar-caption")).toContainText("not proof of a duplicate");

  await item.getByRole("button", { name: "Mark as duplicate" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("nothing is closed, merged or deleted");
  await dialog.getByRole("button", { name: "Link as duplicate" }).click();
  await expect(dialog).toBeHidden();

  const linked = panel.getByTestId("linked-tickets");
  await expect(linked).toContainText(earlier.reference);
  await expect(linked).toContainText("Duplicate, linked by");
  expect(await historyLines(page)).toContainEqual(
    expect.stringContaining(`linked this ticket to ${earlier.reference} as a duplicate`),
  );

  // The other ticket shows the link too, and neither ticket's status changed.
  await openWorkspace(page, earlier);
  await expect(page.getByTestId("linked-tickets")).toContainText(current.reference);
  expect(await historyLines(page)).toContainEqual(
    expect.stringContaining(`linked this ticket to ${current.reference} as a duplicate`),
  );
  const after = await apiRequest(request, "GET", `/tickets/${earlier.id}`, {
    token: tenant.admin.token,
  });
  expect(((await after.json()) as { status: string }).status).toBe("open");
});

test("a suggested reply is never sent until the agent sends it, and its use is recorded", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "ws-assist");
  const ticket = await newTicket(request, tenant, "Where is my refund?");
  const suggestionId = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a77";

  // CI's stack has no LLM or models: the draft is the one stubbed call. Sending is the real API.
  await page.route(`**/api/v1/tickets/${ticket.id}/reply-suggestions`, (route) =>
    route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        id: suggestionId,
        ticket_id: ticket.id,
        outcome: "answered",
        draft: "Card refunds take 5 to 10 working days after we confirm your return [1].",
        message: "Review the draft and its sources before sending.",
        sources: [
          {
            number: 1,
            article_id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a88",
            title: "Refund policy",
            heading_path: "Refund timing",
            snippet: "Card refunds appear within 5 to 10 working days.",
            similarity: 0.7,
          },
        ],
        validation: { ok: true, cited: [1], invalid_citations: [], uncited_claims: [] },
        model: "qwen2.5:7b",
        prompt_version: "reply-v1",
        status: "generated",
        sent_message_id: null,
        latency_ms: 3000,
        created_at: new Date().toISOString(),
      }),
    }),
  );
  const decisions: unknown[] = [];
  await page.route(`**/api/v1/reply-suggestions/${suggestionId}/decision`, (route) => {
    decisions.push(route.request().postDataJSON());
    return route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });

  await staffLogin(page, tenant.org, tenant.agent);
  await openWorkspace(page, ticket);
  const messages = page.getByTestId("message");
  await expect(messages).toHaveCount(1);

  const form = composer(page);
  await form.getByRole("button", { name: /Suggest reply/ }).click();
  const suggestion = page.getByTestId("reply-suggestion");
  await expect(suggestion).toContainText("Card refunds take 5 to 10 working days");
  await expect(suggestion.getByTestId("suggestion-sources")).toContainText("Refund policy");
  await suggestion.getByRole("button", { name: "Use draft" }).click();

  // The draft is in the reply box, without the source marker, and nothing was sent.
  const box = form.getByLabel("Reply to the customer");
  await expect(box).toHaveValue(
    "Card refunds take 5 to 10 working days after we confirm your return.",
  );
  await expect(messages).toHaveCount(1);
  expect(decisions).toEqual([]);

  await box.fill("Hi! Card refunds take 5 to 10 working days after we confirm your return.");
  await form.getByRole("button", { name: "Send reply" }).click();
  await expect(form.getByText("Reply sent.")).toBeVisible();
  await expect(messages).toHaveCount(2);
  await expect(messages.nth(1)).toContainText("Hi! Card refunds take 5 to 10 working days");
  await expect.poll(() => decisions.length).toBe(1);
  expect(decisions[0]).toMatchObject({ status: "used" });
});
