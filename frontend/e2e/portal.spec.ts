import { readFile } from "node:fs/promises";

import type { APIRequestContext, Page } from "@playwright/test";

import { API, apiRequest } from "./support/api";
import {
  newOrganisation,
  newUser,
  type TestOrganisation,
  type TestUser,
} from "./support/credentials";
import { expect, test } from "./support/fixtures";

// Customer portal pages (P3-T6) against the real backend: create with attachments, list, detail,
// download, reply, reopen, confirm + rate, internal-note privacy, cross-customer isolation,
// oversized uploads, mobile, dark mode and error states. Staff actions (resolve, internal notes)
// are made through the API; the customer uses the UI.

// Anonymous session checks get 401 from /auth/refresh, which Chrome logs as a console error.
test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

interface Customer extends TestUser {
  token: string;
}

interface Tenant {
  org: TestOrganisation;
  adminToken: string;
  customer: Customer;
}

async function tokenOf(response: Awaited<ReturnType<typeof apiRequest>>): Promise<string> {
  expect(response.status()).toBe(201);
  return ((await response.json()) as { access_token: string }).access_token;
}

async function registerCustomer(
  request: APIRequestContext,
  org: TestOrganisation,
): Promise<Customer> {
  const user = newUser("customer");
  const token = await tokenOf(
    await apiRequest(request, "POST", "/auth/register", {
      data: {
        org_slug: org.slug,
        full_name: user.fullName,
        email: user.email,
        password: user.password,
      },
    }),
  );
  return { ...user, token };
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
  return { org, adminToken, customer: await registerCustomer(request, org) };
}

async function portalLogin(page: Page, org: TestOrganisation, user: TestUser) {
  await page.goto(`/portal/${org.slug}/login`);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
}

/** A ticket created by the customer through the API: its id and reference. */
async function apiTicket(request: APIRequestContext, customer: Customer, subject: string) {
  const created = await apiRequest(request, "POST", "/portal/tickets", {
    token: customer.token,
    data: { subject, description: "Created through the API for an end-to-end test." },
  });
  expect(created.status()).toBe(201);
  return (await created.json()) as { id: string; reference: string };
}

/** Move a ticket through statuses as the admin (If-Match from the current version). */
async function staffMove(request: APIRequestContext, tenant: Tenant, id: string, ...to: string[]) {
  for (const status of to) {
    const current = await apiRequest(request, "GET", `/tickets/${id}`, {
      token: tenant.adminToken,
    });
    const { version } = (await current.json()) as { version: number };
    const moved = await apiRequest(request, "POST", `/tickets/${id}/status`, {
      token: tenant.adminToken,
      data: { status },
      headers: { "If-Match": `"${version}"` },
    });
    expect(moved.status()).toBe(200);
  }
}

async function downloadedBytes(page: Page, filename: string): Promise<Buffer> {
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: `Download ${filename}` }).click(),
  ]);
  expect(download.suggestedFilename()).toBe(filename);
  return readFile(await download.path());
}

test("a customer creates a ticket with a file, finds it, downloads it and replies with a file", async ({
  page,
  request,
}) => {
  const { org, customer } = await createTenant(request, "portal-create");
  await portalLogin(page, org, customer);
  await expect(page.getByTestId("empty-state")).toContainText("No tickets here yet");

  // 1. Create with an attachment (one multipart request).
  await page
    .getByRole("navigation", { name: "Portal" })
    .getByRole("link", { name: "New ticket" })
    .click();
  await page.getByLabel("Subject").fill("Charger stopped working");
  await page
    .getByLabel("Description")
    .fill("The charger stopped working after two days. Receipt attached.");
  const receipt = Buffer.from(`Receipt ${Date.now()}\nOrder 1234, paid in full.\n`);
  await page
    .getByLabel("Attachments (optional)")
    .setInputFiles({ name: "receipt.txt", mimeType: "text/plain", buffer: receipt });
  await expect(page.getByRole("list", { name: "Selected files" })).toContainText("receipt.txt");
  await page.getByRole("button", { name: "Submit ticket" }).click();
  const confirmation = page.getByTestId("ticket-created");
  await expect(confirmation).toContainText(/Ticket [A-Z0-9]+-\d{6,} created/);
  const reference = (await confirmation.textContent())!.match(/[A-Z0-9]+-\d{6,}/)![0];

  // 2. Detail, then the list.
  await page.getByRole("link", { name: `View ticket ${reference}` }).click();
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}/tickets/[0-9a-f-]{36}$`));
  await expect(page.getByTestId("ticket-reference")).toHaveText(reference);
  await expect(page.getByRole("heading", { name: "Charger stopped working" })).toBeVisible();
  await expect(page.getByRole("list", { name: "Status timeline" })).toContainText("Submitted");
  const detailUrl = page.url();
  await page.getByRole("link", { name: "My tickets" }).first().click();
  const row = page.getByTestId("ticket-row").filter({ hasText: reference });
  await expect(row).toContainText("Charger stopped working");
  await expect(row).toContainText("Open");
  await row.click();
  await expect(page).toHaveURL(detailUrl);

  // 3. The downloaded bytes are exactly the uploaded bytes.
  expect((await downloadedBytes(page, "receipt.txt")).equals(receipt)).toBe(true);

  // 4. A reply with an attachment appears in the conversation after sending.
  const png = Buffer.from(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000" +
      "1f15c4890000000d49444154789c6360000000000200015e2c3a8c0000000049454e44ae426082",
    "hex",
  );
  await page.getByLabel("Your reply").fill("Here is a photo of the charger.");
  await page
    .getByLabel("Attachments (optional)")
    .setInputFiles({ name: "photo.png", mimeType: "image/png", buffer: png });
  await page.getByRole("button", { name: "Send reply" }).click();
  const messages = page.getByTestId("message");
  await expect(messages).toHaveCount(2);
  await expect(messages.nth(1)).toContainText("Here is a photo of the charger.");
  await expect(page.getByLabel("Your reply")).toHaveValue("");
  expect((await downloadedBytes(page, "photo.png")).equals(png)).toBe(true);
});

test("internal notes and their files never reach the customer", async ({ page, request }) => {
  const tenant = await createTenant(request, "portal-notes");
  const { id } = await apiTicket(request, tenant.customer, "Where is my refund?");
  const secret = `internal-${Date.now()}`;
  const note = await request.fetch(`${API}/tickets/${id}/messages`, {
    method: "POST",
    headers: { Authorization: `Bearer ${tenant.adminToken}` },
    multipart: {
      body: `${secret}: customer is a known chargeback risk`,
      visibility: "internal",
      files: { name: "risk-notes.txt", mimeType: "text/plain", buffer: Buffer.from(secret) },
    },
    failOnStatusCode: false,
  });
  expect(note.status()).toBe(201);
  const noteFile = ((await note.json()) as { attachments: { id: string }[] }).attachments[0].id;
  const reply = await apiRequest(request, "POST", `/tickets/${id}/messages`, {
    token: tenant.adminToken,
    data: { body: "We are looking into your refund." },
  });
  expect(reply.status()).toBe(201);

  await portalLogin(page, tenant.org, tenant.customer);
  await page.goto(`/portal/${tenant.org.slug}/tickets/${id}`);
  await expect(page.getByTestId("message")).toHaveCount(2);
  await expect(page.getByTestId("message").nth(1)).toContainText(
    "We are looking into your refund.",
  );
  const text = await page.locator("main").textContent();
  expect(text).not.toContain(secret);
  expect(text).not.toContain("risk-notes.txt");
  expect(text).not.toContain("chargeback");
  // The note's file is not downloadable by the customer either (404 like a missing file).
  const download = await apiRequest(request, "GET", `/portal/attachments/${noteFile}/download`, {
    token: tenant.customer.token,
  });
  expect(download.status()).toBe(404);
});

test("a customer reopens a resolved ticket with a message", async ({ page, request }) => {
  const tenant = await createTenant(request, "portal-reopen");
  const { id } = await apiTicket(request, tenant.customer, "Login link expired");
  await staffMove(request, tenant, id, "in_progress", "resolved");

  await portalLogin(page, tenant.org, tenant.customer);
  await page.goto(`/portal/${tenant.org.slug}/tickets/${id}`);
  await expect(page.getByTestId("resolved-panel")).toContainText("Is your problem solved?");
  await expect(page.getByRole("list", { name: "Status timeline" })).toContainText("Resolved");
  await expect(page.getByRole("form", { name: "Reply" })).toHaveCount(0);
  await page.getByRole("button", { name: "No, reopen ticket" }).click();
  await page.getByRole("button", { name: "Reopen ticket" }).click();
  await expect(page.getByText("Tell us what is still wrong.")).toBeVisible();
  await page.getByLabel("What is still wrong?").fill("The new link expired as well.");
  await page.getByRole("button", { name: "Reopen ticket" }).click();
  await expect(page.locator("[data-status]").first()).toHaveText("Open");
  await expect(page.getByTestId("resolved-panel")).toHaveCount(0);
  await expect(page.getByTestId("message").last()).toContainText("The new link expired as well.");
  await expect(page.getByRole("form", { name: "Reply" })).toBeVisible();
});

test("a customer confirms the resolution and rates the ticket once", async ({ page, request }) => {
  const tenant = await createTenant(request, "portal-rate");
  const { id } = await apiTicket(request, tenant.customer, "Invoice address wrong");
  await staffMove(request, tenant, id, "in_progress", "resolved");

  await portalLogin(page, tenant.org, tenant.customer);
  await page.goto(`/portal/${tenant.org.slug}/tickets/${id}`);
  await page.getByRole("button", { name: "Yes, this is solved" }).click();
  await expect(page.getByTestId("closed-note")).toBeVisible();
  await expect(page.locator("[data-status]").first()).toHaveText("Closed");
  await expect(page.getByRole("list", { name: "Status timeline" })).toContainText("Closed");

  await page.getByRole("button", { name: "Send rating" }).click();
  await expect(page.getByText("Choose a rating.")).toBeVisible();
  await page.getByLabel("4 out of 5").check({ force: true });
  await page.getByLabel(/Comment/).fill("Quick and friendly.");
  await page.getByRole("button", { name: "Send rating" }).click();
  await expect(page.getByTestId("feedback-given")).toContainText("4 out of 5");
  await expect(page.getByTestId("rating-form")).toHaveCount(0);

  // One rating per ticket: a second one is refused by the server.
  const again = await apiRequest(request, "POST", `/portal/tickets/${id}/feedback`, {
    token: tenant.customer.token,
    data: { rating: 1 },
  });
  expect(again.status()).toBe(409);
  await page.reload();
  await expect(page.getByTestId("feedback-given")).toContainText("4 out of 5");
});

test.describe("isolation and errors", () => {
  test.use({
    allowedConsole:
      /^Failed to load resource: the server responded with a status of (401|404|500) /,
  });

  test("a second customer cannot see the first customer's ticket", async ({ page, request }) => {
    const tenant = await createTenant(request, "portal-isolation");
    const { id, reference } = await apiTicket(request, tenant.customer, "Private matter");
    await staffMove(request, tenant, id, "in_progress", "resolved");
    const other = await registerCustomer(request, tenant.org);

    await portalLogin(page, tenant.org, other);
    await expect(page.getByTestId("empty-state")).toBeVisible();
    await page.getByRole("tab", { name: "All" }).click();
    await expect(page.getByTestId("empty-state")).toBeVisible();
    await page.goto(`/portal/${tenant.org.slug}/tickets/${id}`);
    await expect(page.getByText("Ticket not found")).toBeVisible();
    expect(await page.locator("main").textContent()).not.toContain(reference);

    for (const [method, path, data] of [
      ["GET", `/portal/tickets/${id}`, undefined],
      ["GET", `/portal/tickets/${id}/messages`, undefined],
      ["POST", `/portal/tickets/${id}/feedback`, { rating: 1 }],
      ["POST", `/portal/tickets/${id}/close`, undefined],
    ] as const) {
      const response = await apiRequest(request, method, path, { token: other.token, data });
      expect(response.status(), `${method} ${path}`).toBe(404);
    }
    const owner = await apiRequest(request, "GET", `/portal/tickets/${id}`, {
      token: tenant.customer.token,
    });
    expect(((await owner.json()) as { feedback: unknown; status: string }).feedback).toBeNull();
  });

  test("oversized attachments are refused in the page and by the server", async ({
    page,
    request,
  }) => {
    const tenant = await createTenant(request, "portal-oversize");
    await portalLogin(page, tenant.org, tenant.customer);
    await page.goto(`/portal/${tenant.org.slug}/tickets/new`);
    const big = Buffer.alloc(5 * 1024 * 1024 + 1, 0x61);
    await page
      .getByLabel("Attachments (optional)")
      .setInputFiles({ name: "big.txt", mimeType: "text/plain", buffer: big });
    await expect(page.getByTestId("file-problems")).toContainText("big.txt: larger than 5 MB");
    await expect(page.getByRole("button", { name: "Submit ticket" })).toBeDisabled();
    await page.getByRole("button", { name: "Remove big.txt" }).click();
    await expect(page.getByTestId("file-problems")).toHaveCount(0);

    // The server is authoritative: the same file sent directly is refused, nothing is created.
    const direct = await request.fetch(`${API}/portal/tickets`, {
      method: "POST",
      headers: { Authorization: `Bearer ${tenant.customer.token}` },
      multipart: {
        subject: "Too big",
        description: "This upload is larger than the per-file limit.",
        files: { name: "big.txt", mimeType: "text/plain", buffer: big },
      },
      failOnStatusCode: false,
    });
    expect(direct.status()).toBe(413);
    const list = await apiRequest(request, "GET", "/portal/tickets", {
      token: tenant.customer.token,
    });
    expect(((await list.json()) as { items: unknown[] }).items).toHaveLength(0);
  });

  test("mobile layout, dark mode and an error state with retry", async ({ page, request }) => {
    const tenant = await createTenant(request, "portal-mobile");
    const { reference } = await apiTicket(
      request,
      tenant.customer,
      "A rather long subject line that should wrap nicely on a small phone screen",
    );
    await page.setViewportSize({ width: 375, height: 740 });
    await page.emulateMedia({ colorScheme: "dark" });
    await portalLogin(page, tenant.org, tenant.customer);
    await expect(page.locator("html")).toHaveClass(/\bdark\b/);
    await expect(page.getByTestId("ticket-row").filter({ hasText: reference })).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);

    // A failing list shows the error state; "Try again" recovers once the API answers again.
    let fail = true;
    await page.route("**/api/v1/portal/tickets?*", (route) =>
      fail
        ? route.fulfill({
            status: 500,
            contentType: "application/problem+json",
            headers: { "X-Request-ID": "e2e-request-id" },
            body: JSON.stringify({ type: "about:blank#internal-error", title: "Internal error" }),
          })
        : route.continue(),
    );
    await page.getByRole("tab", { name: "All" }).click();
    const error = page.getByTestId("error-state");
    await expect(error).toContainText("Could not load your tickets");
    await expect(error).toContainText("Request ID: e2e-request-id");
    fail = false;
    await error.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByTestId("ticket-row").filter({ hasText: reference })).toBeVisible();

    // The detail page fits the small screen too.
    await page.getByTestId("ticket-row").filter({ hasText: reference }).click();
    await expect(page.getByTestId("ticket-reference")).toHaveText(reference);
    const detailOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(detailOverflow).toBeLessThanOrEqual(0);
  });
});
