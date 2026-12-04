import type { APIRequestContext, Page } from "@playwright/test";

import { apiRequest } from "./api";
import { newOrganisation, newUser, type TestOrganisation, type TestUser } from "./credentials";
import { expect } from "./fixtures";

/**
 * A test organisation with one admin, one agent and one customer, all signed up through the API
 * (P4 specs). Tokens are for API setup; people use the UI with their credentials.
 */

export interface Member extends TestUser {
  token: string;
}

export interface Tenant {
  org: TestOrganisation;
  admin: Member;
  agent: Member;
  customer: Member;
}

export interface Ticket {
  id: string;
  reference: string;
  subject: string;
}

async function tokenOf(response: Awaited<ReturnType<typeof apiRequest>>): Promise<string> {
  expect(response.status()).toBe(201);
  return ((await response.json()) as { access_token: string }).access_token;
}

export async function createTenant(request: APIRequestContext, label: string): Promise<Tenant> {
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

export async function newTicket(request: APIRequestContext, tenant: Tenant, subject: string) {
  const created = await apiRequest(request, "POST", "/portal/tickets", {
    token: tenant.customer.token,
    data: { subject, description: "Created through the API for an end-to-end test." },
  });
  expect(created.status()).toBe(201);
  const body = (await created.json()) as { id: string; reference: string };
  return { ...body, subject };
}

/** A staff change with If-Match from the ticket's current version. */
export async function staffChange(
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

export async function staffLogin(page: Page, org: TestOrganisation, user: TestUser) {
  await page.goto("/login");
  await page.getByLabel("Organisation", { exact: true }).fill(org.slug);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/app$/);
}

export async function portalLogin(page: Page, org: TestOrganisation, user: TestUser) {
  await page.goto(`/portal/${org.slug}/login`);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(new RegExp(`/portal/${org.slug}$`));
}
