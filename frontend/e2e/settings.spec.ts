import { apiRequest } from "./support/api";
import { newUser } from "./support/credentials";
import { expect, test } from "./support/fixtures";
import { createTenant, staffLogin } from "./support/tenant";

// Admin settings (P4-T6) against the real backend: Team & invitations, and Categories.

// Anonymous session checks get 401 from /auth/refresh, which Chrome logs as a console error.
test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

test("an admin invites an agent who joins, then disables and enables them", async ({
  page,
  browser,
  request,
}) => {
  const tenant = await createTenant(request, "st-team");
  await staffLogin(page, tenant.org, tenant.admin);
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Settings" })
    .click();
  await expect(page).toHaveURL(/\/app\/settings\/team$/);
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();

  // The admin's own row has no actions; the agent from the fixture is listed.
  const own = page.locator(`[data-testid=staff-row][data-email="${tenant.admin.email}"]`);
  await expect(own).toContainText("You");
  await expect(own.getByRole("button")).toHaveCount(0);

  // Invite: the link is shown to the admin once (whether or not email is set up).
  const joiner = newUser("joiner");
  await page.getByRole("button", { name: "Invite" }).click();
  const form = page.getByRole("form", { name: "Invite a team member" });
  await form.getByLabel("Email").fill(joiner.email);
  await form.getByRole("button", { name: "Send invitation" }).click();
  const link = page.getByLabel("Invitation link");
  await expect(link).toHaveValue(/\/invitations\/accept#token=/);
  const acceptUrl = new URL(await link.inputValue());
  await page.getByRole("button", { name: "Done" }).click();
  const invitationRow = page.locator(`[data-testid=invitation-row][data-email="${joiner.email}"]`);
  await expect(invitationRow).toContainText("Pending");

  // They accept in their own browser.
  const theirs = await browser.newContext();
  const joinerPage = await theirs.newPage();
  await joinerPage.goto(`/invitations/accept${acceptUrl.hash}`);
  await joinerPage.getByLabel("Full name", { exact: true }).fill(joiner.fullName);
  await joinerPage.getByLabel("Password", { exact: true }).fill(joiner.password);
  await joinerPage.getByRole("button", { name: "Accept invitation" }).click();
  await expect(joinerPage).toHaveURL(/\/app$/);
  await theirs.close();

  await page.reload();
  await expect(invitationRow).toContainText("Accepted");
  await expect(invitationRow.getByRole("button")).toHaveCount(0);
  const joinerRow = page.locator(`[data-testid=staff-row][data-email="${joiner.email}"]`);
  await expect(joinerRow).toContainText("Active");

  // Disabling signs the agent out at once: their token stops working.
  const agentRow = page.locator(`[data-testid=staff-row][data-email="${tenant.agent.email}"]`);
  await agentRow.getByRole("button", { name: "Disable" }).click();
  const dialog = page.getByRole("dialog", { name: `Disable ${tenant.agent.fullName}?` });
  await dialog.getByRole("button", { name: "Disable" }).click();
  await expect(dialog).toBeHidden();
  await expect(agentRow).toContainText("Disabled");
  const refused = await apiRequest(request, "GET", "/auth/me", { token: tenant.agent.token });
  expect(refused.status()).toBe(401);

  await agentRow.getByRole("button", { name: "Enable" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Enable" }).click();
  await expect(agentRow).toContainText("Active");
});

test("an admin promotes an agent and back, and revokes a pending invitation", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "st-roles");
  const pending = newUser("pending");
  const invited = await apiRequest(request, "POST", "/invitations", {
    token: tenant.admin.token,
    data: { email: pending.email, role: "admin" },
  });
  expect(invited.status()).toBe(201);

  await staffLogin(page, tenant.org, tenant.admin);
  await page.goto("/app/settings/team");

  const agentRow = page.locator(`[data-testid=staff-row][data-email="${tenant.agent.email}"]`);
  await agentRow.getByRole("button", { name: "Make admin" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Make admin" }).click();
  await expect(agentRow.getByRole("button", { name: "Make agent" })).toBeVisible();
  const promoted = await apiRequest(request, "GET", "/users?role=admin", {
    token: tenant.admin.token,
  });
  const admins = ((await promoted.json()) as { items: { email: string }[] }).items;
  expect(admins.map((user) => user.email)).toContain(tenant.agent.email);

  await agentRow.getByRole("button", { name: "Make agent" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Make agent" }).click();
  await expect(agentRow.getByRole("button", { name: "Make admin" })).toBeVisible();

  const row = page.locator(`[data-testid=invitation-row][data-email="${pending.email}"]`);
  await expect(row).toContainText("Pending");
  await row.getByRole("button", { name: "Revoke" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Revoke" }).click();
  await expect(row).toHaveCount(0);
});

test.describe(() => {
  // The duplicate key is refused with 409 on purpose, which Chrome also logs.
  test.use({
    allowedConsole: /^Failed to load resource: the server responded with a status of (401|409) /,
  });

  test("an admin adds, renames, deactivates and reactivates a category", async ({
    page,
    request,
  }) => {
    const tenant = await createTenant(request, "st-cats");
    await staffLogin(page, tenant.org, tenant.admin);
    await page.goto("/app/settings/team");
    await page
      .getByRole("navigation", { name: "Settings" })
      .getByRole("link", { name: "Categories" })
      .click();
    await expect(page).toHaveURL(/\/app\/settings\/categories$/);
    await expect(page.getByTestId("category-row")).toHaveCount(8); // the defaults of a new organisation

    await page.getByRole("button", { name: "New category" }).click();
    const form = page.getByRole("form", { name: "New category" });
    await form.getByLabel("Name").fill("Warranty Claims");
    await expect(form.getByLabel("Key")).toHaveValue("warranty_claims");
    await form.getByRole("button", { name: "Add category" }).click();
    const row = page.locator("[data-testid=category-row][data-key=warranty_claims]");
    await expect(row).toContainText("Active");

    // A second category with the same key is refused by the server.
    await page.getByRole("button", { name: "New category" }).click();
    await form.getByLabel("Name").fill("Warranty claims");
    await form.getByRole("button", { name: "Add category" }).click();
    await expect(form).toContainText("A category with this key already exists.");
    await page.getByRole("button", { name: "Cancel" }).click();

    await row.getByRole("button", { name: "Rename Warranty Claims" }).click();
    const rename = page.getByRole("form", { name: "Rename category" });
    await rename.getByLabel("Name").fill("Warranty & Repairs");
    await rename.getByRole("button", { name: "Save" }).click();
    await expect(row).toContainText("Warranty & Repairs");
    await expect(row).toContainText("warranty_claims");

    // Customers are offered active categories only.
    const offered = async () => {
      const response = await apiRequest(request, "GET", "/portal/categories", {
        token: tenant.customer.token,
      });
      expect(response.status()).toBe(200);
      return ((await response.json()) as { key: string }[]).map((category) => category.key);
    };
    expect(await offered()).toContain("warranty_claims");
    await row.getByRole("button", { name: "Deactivate Warranty & Repairs" }).click();
    await expect(row).toContainText("Inactive");
    expect(await offered()).not.toContain("warranty_claims");
    await row.getByRole("button", { name: "Reactivate Warranty & Repairs" }).click();
    await expect(row).toContainText("Active");
    expect(await offered()).toContain("warranty_claims");
  });
});

test("agents have no settings", async ({ page, request }) => {
  const tenant = await createTenant(request, "st-agent");
  await staffLogin(page, tenant.org, tenant.agent);
  await expect(
    page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Settings" }),
  ).toHaveCount(0);
  for (const path of ["/app/settings", "/app/settings/team", "/app/settings/categories"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { name: "No access" })).toBeVisible();
  }
});

test("the settings pages and dialogs fit a phone screen in dark mode", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "st-phone");
  await page.setViewportSize({ width: 375, height: 740 });
  await page.emulateMedia({ colorScheme: "dark" });
  await staffLogin(page, tenant.org, tenant.admin);
  const overflow = () =>
    page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );

  await page.goto("/app/settings/team");
  await expect(page.getByTestId("staff-row")).toHaveCount(2);
  expect(await overflow()).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "Invite" }).click();
  const box = await page.getByRole("dialog").boundingBox();
  expect(box && box.x >= 0 && box.x + box.width <= 375).toBe(true);
  await page.keyboard.press("Escape");

  await page.goto("/app/settings/categories");
  await expect(page.getByTestId("category-row")).toHaveCount(8);
  expect(await overflow()).toBeLessThanOrEqual(0);
});
