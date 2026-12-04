import type { APIRequestContext, Page } from "@playwright/test";

import { apiRequest } from "./support/api";
import {
  newOrganisation,
  newUser,
  type TestOrganisation,
  type TestUser,
} from "./support/credentials";
import { expect, test } from "./support/fixtures";

// Agent inbox (P4-T1) against the real backend: the built-in views, filters kept in the URL,
// search, sorting, the admins' named-assignee filter, the customer guard, and mobile, dark mode
// and error states. Tickets are created and moved through the API; staff use the UI.

// Anonymous session checks get 401 from /auth/refresh, which Chrome logs as a console error.
test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

interface Member extends TestUser {
  token: string;
}

interface Tenant {
  org: TestOrganisation;
  admin: Member;
  agent: Member;
  customer: Member;
}

interface Ticket {
  id: string;
  reference: string;
  subject: string;
}

/** The tickets of a seeded tenant, by what makes them different. */
interface Seeded {
  mine: Ticket; // assigned to the agent, open, critical
  mineClosed: Ticket; // assigned to the agent, closed
  unassigned: Ticket; // nobody, open
  escalated: Ticket; // escalated
  admins: Ticket; // assigned to the admin
}

async function tokenOf(response: Awaited<ReturnType<typeof apiRequest>>): Promise<string> {
  expect(response.status()).toBe(201);
  return ((await response.json()) as { access_token: string }).access_token;
}

async function createTenant(request: APIRequestContext, label: string): Promise<Tenant> {
  const org = newOrganisation(label);
  const admin = newUser("admin");
  const adminToken = await tokenOf(
    await apiRequest(request, "POST", "/auth/organizations", {
      data: {
        organization_name: org.name,
        organization_slug: org.slug,
        full_name: admin.fullName,
        email: admin.email,
        password: admin.password,
      },
    }),
  );

  const agent = { ...newUser("agent"), fullName: "Avery Agent" };
  const invited = await apiRequest(request, "POST", "/invitations", {
    token: adminToken,
    data: { email: agent.email, role: "agent" },
  });
  expect(invited.status()).toBe(201);
  const { accept_url: acceptUrl } = (await invited.json()) as { accept_url: string };
  const invitationToken = new URLSearchParams(new URL(acceptUrl).hash.slice(1)).get("token");
  const agentToken = await tokenOf(
    await apiRequest(request, "POST", "/auth/invitations/accept", {
      data: { token: invitationToken, full_name: agent.fullName, password: agent.password },
    }),
  );

  const customer = newUser("customer");
  const customerToken = await tokenOf(
    await apiRequest(request, "POST", "/auth/register", {
      data: {
        org_slug: org.slug,
        full_name: customer.fullName,
        email: customer.email,
        password: customer.password,
      },
    }),
  );
  return {
    org,
    admin: { ...admin, token: adminToken },
    agent: { ...agent, token: agentToken },
    customer: { ...customer, token: customerToken },
  };
}

async function newTicket(request: APIRequestContext, tenant: Tenant, subject: string) {
  const created = await apiRequest(request, "POST", "/portal/tickets", {
    token: tenant.customer.token,
    data: { subject, description: "Created through the API for an end-to-end test." },
  });
  expect(created.status()).toBe(201);
  const body = (await created.json()) as { id: string; reference: string };
  return { ...body, subject };
}

/** A staff change with If-Match from the ticket's current version. */
async function staffChange(
  request: APIRequestContext,
  token: string,
  id: string,
  method: "POST" | "PATCH",
  path: string,
  data: unknown,
) {
  const current = await apiRequest(request, "GET", `/tickets/${id}`, { token });
  const { version } = (await current.json()) as { version: number };
  const changed = await apiRequest(request, method, `/tickets/${id}${path}`, {
    token,
    data,
    headers: { "If-Match": `"${version}"` },
  });
  expect(changed.status()).toBe(200);
}

async function seed(request: APIRequestContext, tenant: Tenant): Promise<Seeded> {
  const { admin, agent } = tenant;
  const mine = await newTicket(request, tenant, "Mine: charger stopped working");
  await staffChange(request, agent.token, mine.id, "POST", "/assign", { assignee_id: "me" });
  await staffChange(request, admin.token, mine.id, "PATCH", "", { priority: "critical" });

  const mineClosed = await newTicket(request, tenant, "Mine closed: invoice copy");
  await staffChange(request, agent.token, mineClosed.id, "POST", "/assign", { assignee_id: "me" });
  for (const status of ["in_progress", "resolved", "closed"]) {
    await staffChange(request, agent.token, mineClosed.id, "POST", "/status", { status });
  }

  const unassigned = await newTicket(request, tenant, "Unassigned: password reset email");
  const escalated = await newTicket(request, tenant, "Escalated: refund not received");
  await staffChange(request, agent.token, escalated.id, "POST", "/escalate", {
    reason: "Customer was charged twice.",
  });

  const admins = await newTicket(request, tenant, "Admin's: delivery address change");
  await staffChange(request, admin.token, admins.id, "POST", "/assign", { assignee_id: "me" });
  return { mine, mineClosed, unassigned, escalated, admins };
}

async function staffLogin(page: Page, org: TestOrganisation, user: TestUser) {
  await page.goto("/login");
  await page.getByLabel("Organisation", { exact: true }).fill(org.slug);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/app$/);
}

function rows(page: Page) {
  return page.getByTestId("inbox-row");
}

/** The references shown, in order. */
async function shownReferences(page: Page): Promise<string[]> {
  await expect(rows(page).first()).toBeVisible();
  return rows(page).evaluateAll((elements) =>
    elements.map((element) => element.getAttribute("data-reference") ?? ""),
  );
}

/** Waits until exactly `tickets` are shown (a debounced search can briefly show older rows). */
async function expectExactly(page: Page, tickets: Ticket[]) {
  await expect
    .poll(async () => (await shownReferences(page)).sort())
    .toEqual(tickets.map((ticket) => ticket.reference).sort());
}

test("an agent works through the built-in views", async ({ page, request }) => {
  const tenant = await createTenant(request, "inbox-views");
  const t = await seed(request, tenant);
  await staffLogin(page, tenant.org, tenant.agent);

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Inbox" }).click();
  await expect(page).toHaveURL(/\/app\/inbox$/);
  await expect(page.getByRole("heading", { name: "Inbox" })).toBeVisible();

  // Mine (default): assigned to me and not closed.
  await expectExactly(page, [t.mine]);

  await page.getByRole("link", { name: "Unassigned" }).click();
  await expect(page).toHaveURL(/view=unassigned/);
  // Escalating does not assign, so the escalated ticket is unassigned too.
  await expectExactly(page, [t.unassigned, t.escalated]);

  await page.getByRole("link", { name: "Escalated" }).click();
  await expectExactly(page, [t.escalated]);
  await expect(rows(page).first()).toContainText("Escalated");

  await page.getByRole("link", { name: "All" }).click();
  await expectExactly(page, [t.mine, t.mineClosed, t.unassigned, t.escalated, t.admins]);
});

test("filters, search and sorting live in the URL", async ({ page, request }) => {
  const tenant = await createTenant(request, "inbox-filters");
  const t = await seed(request, tenant);
  await staffLogin(page, tenant.org, tenant.agent);
  await page.goto("/app/inbox?view=all");
  await expectExactly(page, [t.mine, t.mineClosed, t.unassigned, t.escalated, t.admins]);

  // Highest priority first by default: the only critical ticket leads.
  expect((await shownReferences(page))[0]).toBe(t.mine.reference);

  // A priority filter is part of the URL: it survives a reload and the back button undoes it.
  await page
    .getByRole("group", { name: "Priority" })
    .getByRole("button", { name: "Critical" })
    .click();
  await expect(page).toHaveURL(/priority=critical/);
  await expectExactly(page, [t.mine]);
  await page.reload();
  await expectExactly(page, [t.mine]);
  await expect(
    page.getByRole("group", { name: "Priority" }).getByRole("button", { name: "Critical" }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.goBack();
  await expect(page).not.toHaveURL(/priority=/);
  await expect(rows(page)).toHaveCount(5);

  // Status filter.
  await page.getByRole("group", { name: "Status" }).getByRole("button", { name: "Closed" }).click();
  await expectExactly(page, [t.mineClosed]);
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(rows(page)).toHaveCount(5);

  // Assignee: Unassigned (agents get Anyone, Me and Unassigned only).
  const assignee = page.getByLabel("Assignee");
  await expect(assignee.locator("option")).toHaveText(["Anyone", "Me", "Unassigned"]);
  await assignee.selectOption("none");
  await expectExactly(page, [t.unassigned, t.escalated]);
  await assignee.selectOption("any");

  // Search by reference and by words.
  const search = page.getByLabel("Search tickets");
  await search.fill(t.escalated.reference);
  await expect(page).toHaveURL(new RegExp(`q=${t.escalated.reference}`));
  await expectExactly(page, [t.escalated]);
  await search.fill("password reset");
  await expectExactly(page, [t.unassigned]);
  await search.fill("");
  await expect(rows(page)).toHaveCount(5);

  // Sorting: oldest first lists the tickets in creation order.
  await page.getByLabel("Sort").selectOption("created_at");
  await expect(page).toHaveURL(/sort=created_at/);
  await expect
    .poll(() => shownReferences(page))
    .toEqual([t.mine, t.mineClosed, t.unassigned, t.escalated, t.admins].map((x) => x.reference));

  // A date range that ends before it starts is flagged and not applied.
  await page.getByLabel("Created from").fill("2030-01-02");
  await page.getByLabel("Created to").fill("2030-01-01");
  await expect(page.getByText("The end date is before the start date.")).toBeVisible();
  await expect(rows(page)).toHaveCount(5);
  // A range in the future matches nothing.
  await page.getByLabel("Created to").fill("2030-01-03");
  await expect(page.getByText("No tickets match your filters")).toBeVisible();
});

test("admins can filter by a named colleague", async ({ page, request }) => {
  const tenant = await createTenant(request, "inbox-admin");
  const t = await seed(request, tenant);
  await staffLogin(page, tenant.org, tenant.admin);
  await page.goto("/app/inbox?view=all");
  await expect(rows(page)).toHaveCount(5);

  const assignee = page.getByLabel("Assignee");
  await expect(assignee.locator("option", { hasText: "Avery Agent" })).toHaveCount(1);
  await assignee.selectOption({ label: "Avery Agent" });
  await expect(page).toHaveURL(/assignee=[0-9a-f-]{36}/);
  await expectExactly(page, [t.mine, t.mineClosed]);
});

test("a customer cannot reach the inbox", async ({ page, request }) => {
  const tenant = await createTenant(request, "inbox-customer");
  await page.goto(`/portal/${tenant.org.slug}/login`);
  await page.getByLabel("Email", { exact: true }).fill(tenant.customer.email);
  await page.getByLabel("Password", { exact: true }).fill(tenant.customer.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(new RegExp(`/portal/${tenant.org.slug}$`));
  await page.goto("/app/inbox");
  await expect(page).toHaveURL(new RegExp(`/portal/${tenant.org.slug}$`));
  // And the API refuses the staff list to a customer.
  const direct = await apiRequest(request, "GET", "/tickets", { token: tenant.customer.token });
  expect(direct.status()).toBe(403);
});

test.describe("layout and errors", () => {
  // The error state is provoked with a faked 500, which Chrome logs as a console error.
  test.use({
    allowedConsole: /^Failed to load resource: the server responded with a status of (401|500) /,
  });

  test("mobile layout, dark mode and an error state with retry", async ({ page, request }) => {
    const tenant = await createTenant(request, "inbox-mobile");
    const t = await seed(request, tenant);
    await page.setViewportSize({ width: 375, height: 740 });
    await page.emulateMedia({ colorScheme: "dark" });
    await staffLogin(page, tenant.org, tenant.agent);
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    await page.goto("/app/inbox?view=all");
    await expect(rows(page)).toHaveCount(5);
    await expect(rows(page).filter({ hasText: t.mine.reference })).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);

    // A failing list shows the error state; "Try again" recovers once the API answers again.
    let fail = true;
    await page.route("**/api/v1/tickets?*", (route) =>
      fail
        ? route.fulfill({
            status: 500,
            contentType: "application/problem+json",
            headers: { "X-Request-ID": "e2e-request-id" },
            body: JSON.stringify({ type: "about:blank#internal-error", title: "Internal error" }),
          })
        : route.continue(),
    );
    await page.getByRole("link", { name: "Escalated" }).click();
    const error = page.getByTestId("error-state");
    await expect(error).toContainText("Could not load the tickets");
    await expect(error).toContainText("Request ID: e2e-request-id");
    fail = false;
    await error.getByRole("button", { name: "Try again" }).click();
    await expectExactly(page, [t.escalated]);
  });
});
