import type { APIRequestContext, Page } from "@playwright/test";

import { apiRequest } from "./support/api";
import {
  newOrganisation,
  newUser,
  type TestOrganisation,
  type TestUser,
} from "./support/credentials";
import { expect, test } from "./support/fixtures";

// Route guards and shells (P2-T7.6) against the real backend: the login flow per role (admin,
// agent, customer) and every guard redirect. Users are created through the API (Playwright's
// `request` fixture has its own cookie jar, so the browser starts signed out) and sign in through
// the UI.

// Anonymous session checks get 401 from /auth/refresh, which Chrome logs as a console error.
test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

interface Tenant {
  org: TestOrganisation;
  admin: TestUser;
  agent: TestUser;
  customer: TestUser;
}

async function createTenant(request: APIRequestContext, label: string): Promise<Tenant> {
  const org = newOrganisation(label);
  const admin = newUser("admin");
  const created = await apiRequest(request, "POST", "/auth/organizations", {
    data: {
      organization_name: org.name,
      organization_slug: org.slug,
      full_name: admin.fullName,
      email: admin.email,
      password: admin.password,
    },
  });
  expect(created.status()).toBe(201);
  const { access_token: token } = (await created.json()) as { access_token: string };

  const agent = newUser("agent");
  const invited = await apiRequest(request, "POST", "/invitations", {
    token,
    data: { email: agent.email, role: "agent" },
  });
  expect(invited.status()).toBe(201);
  const { accept_url: acceptUrl } = (await invited.json()) as { accept_url: string };
  const invitationToken = new URLSearchParams(new URL(acceptUrl).hash.slice(1)).get("token");
  const accepted = await apiRequest(request, "POST", "/auth/invitations/accept", {
    data: { token: invitationToken, full_name: agent.fullName, password: agent.password },
  });
  expect(accepted.status()).toBe(201);

  const customer = newUser("customer");
  const registered = await apiRequest(request, "POST", "/auth/register", {
    data: {
      org_slug: org.slug,
      full_name: customer.fullName,
      email: customer.email,
      password: customer.password,
    },
  });
  expect(registered.status()).toBe(201);
  return { org, admin, agent, customer };
}

async function staffLogin(page: Page, slug: string, user: TestUser) {
  await expect(page).toHaveURL(/\/login(\?|$)/);
  await page.getByLabel("Organisation", { exact: true }).fill(slug);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
}

async function portalLogin(page: Page, user: TestUser) {
  await expect(page).toHaveURL(/\/portal\/[^/]+\/login(\?|$)/);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
}

test("admin and agent log in to the staff app shell", async ({ page, request }) => {
  const { org, admin, agent } = await createTenant(request, "staff");
  for (const [user, role] of [
    [admin, "admin"],
    [agent, "agent"],
  ] as const) {
    await page.goto("/login");
    await staffLogin(page, org.slug, user);
    await expect(page).toHaveURL(/\/app$/);
    await expect(page.getByTestId("signed-in-as")).toHaveText(`${user.fullName} · ${org.name}`);
    await expect(page.getByTestId("signed-in-role")).toHaveText(role);
    const nav = page.getByRole("navigation", { name: "Main" });
    // Both staff roles hold tickets.read.all and kb.read, so both see the inbox (P4-T1) and the
    // knowledge base (P7-T1); only admins hold tickets.assign.any (Workload, P9-T3), analytics.view (Analytics, P8-T3; Insights, P10-T3), imports.manage (Imports, P11-T4) and the settings
    // permissions (P4-T6).
    await expect(nav.getByRole("link")).toHaveText(
      role === "admin"
        ? [
            "Home",
            "Inbox",
            "Knowledge base",
            "Workload",
            "Analytics",
            "Insights",
            "Imports",
            "Settings",
          ]
        : ["Home", "Inbox", "Knowledge base"],
    );
    await expect(page.getByRole("heading", { name: `Welcome, ${user.fullName}` })).toBeVisible();
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(page).toHaveURL(/\/login\?next=%2Fapp$/);
  }
});

test("a customer logs in to the portal shell", async ({ page, request }) => {
  const { org, customer } = await createTenant(request, "customer");
  await page.goto(`/portal/${org.slug}/login`);
  await portalLogin(page, customer);
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
  await expect(page.getByRole("heading", { name: "My tickets" })).toBeVisible();
  await expect(page.getByTestId("signed-in-role")).toHaveText("customer");
  await expect(page.getByRole("link", { name: "My tickets" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(
    new RegExp(`/portal/${org.slug}/login\\?next=%2Fportal%2F${org.slug}$`),
  );
});

test("a deep link survives the login round trip", async ({ page, request }) => {
  const { org, admin, customer } = await createTenant(request, "deeplink");
  await page.goto("/app?view=mine");
  await expect(page).toHaveURL(/\/login\?next=%2Fapp%3Fview%3Dmine$/);
  await staffLogin(page, org.slug, admin);
  await expect(page).toHaveURL(/\/app\?view=mine$/);
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login\?next=/);

  await page.goto(`/portal/${org.slug}`);
  await portalLogin(page, customer);
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
});

test("each role is sent to its own area", async ({ page, request }) => {
  const { org, admin, customer } = await createTenant(request, "areas");
  const other = await createTenant(request, "other");

  // Staff in a portal go to /app.
  await page.goto("/login");
  await staffLogin(page, org.slug, admin);
  await expect(page).toHaveURL(/\/app$/);
  await page.goto(`/portal/${org.slug}`);
  await expect(page).toHaveURL(/\/app$/);
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login\?next=%2Fapp$/);

  // A customer in the staff app, or in another organisation's portal, goes to their own portal.
  await page.goto(`/portal/${org.slug}/login`);
  await portalLogin(page, customer);
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
  await page.goto("/app");
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
  await page.goto(`/portal/${other.org.slug}`);
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
});

test("logging out in one tab sends the other tab to the login page", async ({
  page,
  context,
  request,
}) => {
  const { org, admin } = await createTenant(request, "tabs");
  await page.goto("/login");
  await staffLogin(page, org.slug, admin);
  await expect(page).toHaveURL(/\/app$/);

  const second = await context.newPage();
  await second.goto("/app");
  await expect(second.getByTestId("signed-in-as")).toHaveText(`${admin.fullName} · ${org.name}`);

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/login\?next=%2Fapp$/);
  await expect(second).toHaveURL(/\/login\?next=%2Fapp$/);
});
