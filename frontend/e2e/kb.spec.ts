import type { Page } from "@playwright/test";

import { expect, test } from "./support/fixtures";
import { createTenant, staffLogin } from "./support/tenant";

// Knowledge base (P7-T1) against the real backend: an admin writes and publishes an article; an
// agent finds and reads it, and never sees a draft.

test.use({
  allowedConsole: /^Failed to load resource: the server responded with a status of 401 /,
});

async function createDraft(page: Page, title: string) {
  const form = page.getByRole("form", { name: "New article" });
  await expect(form).toBeVisible();
  const input = form.getByLabel("Title");
  await input.fill(title);
  await expect(input).toHaveValue(title);
  await form.getByRole("button", { name: "Create draft" }).click();
  await expect(page.getByRole("form", { name: "Edit article" })).toBeVisible();
}

test("an admin publishes an article that agents can read, drafts stay hidden", async ({
  page,
  request,
  browser,
}) => {
  const tenant = await createTenant(request, "kb");

  await staffLogin(page, tenant.org, tenant.admin);
  await page.getByRole("link", { name: "Knowledge base" }).click();
  await expect(page.getByRole("heading", { name: "Knowledge base" })).toBeVisible();
  await page.getByRole("link", { name: /New article/ }).click();
  await createDraft(page, "Refund policy");

  const form = page.getByRole("form", { name: "Edit article" });
  await expect(form).toBeVisible();
  await form
    .getByLabel("Body (Markdown)")
    .fill("## Refunds\n\nWe refund within **30 days** of delivery.");
  await form.getByRole("button", { name: /Preview/ }).click();
  await expect(page.getByTestId("article-preview").locator("strong")).toHaveText("30 days");
  await form.getByRole("button", { name: "Save changes" }).click();
  await expect(form.getByText("Saved.")).toBeVisible();
  await form.getByRole("button", { name: /Publish/ }).click();
  await expect(form.getByText("Published: agents can read it now.")).toBeVisible();

  // A second article stays a draft.
  await page.goto("/app/kb/new");
  await createDraft(page, "Unfinished draft");
  await expect(page.getByRole("form", { name: "Edit article" })).toBeVisible();

  // The agent, in their own browser session.
  const agentContext = await browser.newContext();
  const agentPage = await agentContext.newPage();
  await staffLogin(agentPage, tenant.org, tenant.agent);
  await agentPage.goto("/app/kb");
  const rows = agentPage.getByTestId("kb-article-row");
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("Refund policy");
  await rows.getByRole("link", { name: "Refund policy" }).click();
  await expect(agentPage.getByRole("heading", { name: "Refund policy" })).toBeVisible();
  await expect(agentPage.getByTestId("markdown").locator("strong")).toHaveText("30 days");
  await expect(agentPage.getByRole("textbox")).toHaveCount(0);
  await agentContext.close();
});
