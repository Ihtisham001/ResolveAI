import type { Page } from "@playwright/test";

import { apiRequest } from "./support/api";
import {
  newOrganisation,
  newUser,
  type TestOrganisation,
  type TestUser,
} from "./support/credentials";
import { expect, test } from "./support/fixtures";

// Auth pages against the real backend (P2-T7.5). Every test creates its own organisation and
// users; the console guard fails any test with a CSP violation or console error.

async function signUpViaUi(page: Page, org: TestOrganisation, admin: TestUser) {
  await page.goto("/signup");
  await page.getByLabel("Organisation name", { exact: true }).fill(org.name);
  await page.getByLabel("Organisation address", { exact: true }).fill(org.slug);
  await page.getByLabel("Your name", { exact: true }).fill(admin.fullName);
  await page.getByLabel("Email", { exact: true }).fill(admin.email);
  await page.getByLabel("Password", { exact: true }).fill(admin.password);
  await page.getByRole("button", { name: "Create organisation" }).click();
  await expect(page).toHaveURL(/\/app$/);
  await expect(page.getByTestId("signed-in-as")).toHaveText(`${admin.fullName} · ${org.name}`);
}

async function logOut(page: Page) {
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("heading", { name: "You are signed out" })).toBeVisible();
}

async function staffLogin(page: Page, slug: string, user: TestUser, path = "/login") {
  await page.goto(path);
  await page.getByLabel("Organisation", { exact: true }).fill(slug);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
}

/** The form's error alert (Next's route announcer also has role="alert"). */
function formAlert(page: Page) {
  return page.locator('[data-slot="alert"]');
}

/**
 * Chrome logs every failed request ("Failed to load resource: ... status of 401") as a console
 * error. Tests that provoke such a response on purpose allow exactly that message; everything else
 * still fails them.
 */
const EXPECTED_HTTP_ERRORS =
  /^Failed to load resource: the server responded with a status of (400|401) /;

/** Counts this page's `/auth/refresh` requests. */
function countRefreshes(page: Page): () => number {
  let count = 0;
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/v1/auth/refresh") count += 1;
  });
  return () => count;
}

test("signup lands on /app; a reload restores the session with exactly one refresh", async ({
  page,
}) => {
  const org = newOrganisation("signup");
  const admin = newUser("admin");
  const refreshes = countRefreshes(page);
  await signUpViaUi(page, org, admin);
  expect(refreshes()).toBe(0); // the sign-in itself issued the token
  await page.reload();
  await expect(page.getByTestId("signed-in-as")).toHaveText(`${admin.fullName} · ${org.name}`);
  expect(refreshes()).toBe(1);
});

test.describe(() => {
  test.use({ allowedConsole: EXPECTED_HTTP_ERRORS });

  test("logout, then login with next returns to the page; wrong password gets a generic error", async ({
    page,
  }) => {
    const org = newOrganisation("login");
    const admin = newUser("admin");
    await signUpViaUi(page, org, admin);
    await logOut(page);

    await staffLogin(page, org.slug, { ...admin, password: `${admin.password}-wrong` });
    await expect(formAlert(page)).toHaveText("The organisation, email or password is incorrect.");
    await expect(page).toHaveURL(/\/login$/);

    await staffLogin(page, org.slug, admin, "/login?next=%2Fapp");
    await expect(page).toHaveURL(/\/app$/);
    await expect(page.getByTestId("signed-in-as")).toHaveText(`${admin.fullName} · ${org.name}`);
  });
});

test("a hostile next parameter is ignored", async ({ page }) => {
  const org = newOrganisation("next");
  const admin = newUser("admin");
  await signUpViaUi(page, org, admin);
  await logOut(page);
  await staffLogin(page, org.slug, admin, "/login?next=%2F%2Fevil.example%2Fapp");
  await expect(page).toHaveURL(/127\.0\.0\.1:\d+\/app$/);
});

test("customers register and log in on their portal; staff login sends them to the portal", async ({
  page,
  request,
}) => {
  const org = newOrganisation("portal");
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

  const customer = newUser("customer");
  await page.goto(`/portal/${org.slug}/register`);
  await page.getByLabel("Full name", { exact: true }).fill(customer.fullName);
  await page.getByLabel("Email", { exact: true }).fill(customer.email);
  await page.getByLabel("Password", { exact: true }).fill(customer.password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
  await expect(page.getByTestId("signed-in-as")).toHaveText(`${customer.fullName} · ${org.name}`);
  await logOut(page);

  await page.goto(`/portal/${org.slug}/login`);
  await page.getByLabel("Email", { exact: true }).fill(customer.email);
  await page.getByLabel("Password", { exact: true }).fill(customer.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
  await logOut(page);

  await staffLogin(page, org.slug, customer, "/login?next=%2Fapp");
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
});

test.describe(() => {
  test.use({ allowedConsole: EXPECTED_HTTP_ERRORS });

  test("an invited agent accepts the invitation; the token leaves the address bar", async ({
    page,
    request,
  }) => {
    const org = newOrganisation("invite");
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
    const fragment = new URL(acceptUrl).hash;
    expect(fragment).toMatch(/^#token=/);

    await page.goto(`/invitations/accept${fragment}`);
    await expect(page.getByLabel("Full name", { exact: true })).toBeVisible();
    expect(new URL(page.url()).hash).toBe("");
    await page.getByLabel("Full name", { exact: true }).fill(agent.fullName);
    await page.getByLabel("Password", { exact: true }).fill(agent.password);
    await page.getByRole("button", { name: "Accept invitation" }).click();
    await expect(page).toHaveURL(/\/app$/);
    await expect(page.getByTestId("signed-in-as")).toHaveText(`${agent.fullName} · ${org.name}`);

    // The link works once.
    await logOut(page);
    await page.goto(`/invitations/accept${fragment}`);
    await page.getByLabel("Full name", { exact: true }).fill(agent.fullName);
    await page.getByLabel("Password", { exact: true }).fill(agent.password);
    await page.getByRole("button", { name: "Accept invitation" }).click();
    await expect(formAlert(page)).toContainText("has already been used");
  });
});

test.describe(() => {
  test.use({ allowedConsole: EXPECTED_HTTP_ERRORS });

  test("signed-out visitors of /app get a login link", async ({ page }) => {
    await page.goto("/app");
    await expect(page.getByRole("heading", { name: "You are signed out" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Log in" })).toHaveAttribute(
      "href",
      "/login?next=%2Fapp",
    );
  });
});
