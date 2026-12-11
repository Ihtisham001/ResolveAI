import type { Page } from "@playwright/test";

import { apiRequest } from "./support/api";
import { expect, test } from "./support/fixtures";
import { createTenant, staffLogin } from "./support/tenant";

// The import wizard (P11-T4) against the real API and a worker that runs imports (CI starts one
// that runs nothing else: backend/tests/e2e_import_worker.py). Row rules, duplicate detection and
// rollback are the backend's and are tested there; these specs follow an admin through the pages.

test.use({
  // Refused uploads (413/415/422), 403 for the agent, 404 for another organisation's import.
  allowedConsole: /^Failed to load resource: the server responded with a status of (403|404|422) /,
});

const HEADER = "Ticket ID,Subject,Description,Email,Created";

/** Three good rows, one bad date (spreadsheet row 5), one repeated ticket ID (row 6). */
function ticketsCsv(tag: string): string {
  return [
    HEADER,
    `${tag}-1,Parcel never arrived ${tag},Where is my order?,ana@example.test,2025-02-01 09:00`,
    `${tag}-2,Refund for order ${tag},Please refund the second item.,ben@example.test,2025-02-02 10:30`,
    `${tag}-3,Change my address ${tag},I moved last week.,ana@example.test,2025-02-03 11:15`,
    `${tag}-4,Broken lid ${tag},The lid cracked.,cy@example.test,next tuesday`,
    `${tag}-1,Parcel never arrived again ${tag},Still waiting.,ana@example.test,2025-02-04 08:00`,
    "",
  ].join("\n");
}

async function openImports(page: Page) {
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Imports" })
    .click();
  await expect(page.getByRole("heading", { name: "Imports", level: 1 })).toBeVisible();
}

async function upload(page: Page, name: string, content: string | Buffer) {
  await page.getByLabel("CSV file").setInputFiles({
    name,
    mimeType: "text/csv",
    buffer: typeof content === "string" ? Buffer.from(content) : content,
  });
  await page.getByRole("button", { name: "Upload and map columns" }).click();
}

/** Upload, keep the suggested mapping and wait for the worker's dry run. */
async function uploadAndCheck(page: Page, name: string, content: string) {
  await upload(page, name, content);
  await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible();
  await page.getByRole("button", { name: "Save and check rows" }).click();
  await expect(page.getByRole("heading", { name: "Check results" })).toBeVisible({
    timeout: 30_000,
  });
}

function counts(page: Page) {
  return page.getByLabel("Counts");
}

test("an admin maps, checks and imports a CSV, and the same file again finds only duplicates", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "imports");
  const tag = `E${Date.now().toString(36)}`;
  await staffLogin(page, tenant.org, tenant.admin);
  await openImports(page);
  await expect(page.getByTestId("empty-state")).toContainText("No imports yet");

  // The suggested mapping covers every column; the preview shows the file.
  await upload(page, "history.csv", ticketsCsv(tag));
  await expect(page.getByLabel("Subject (required)")).toHaveValue("Subject");
  await expect(page.getByLabel("Created at (required)")).toHaveValue("Created");
  await expect(page.getByRole("table", { name: "File preview" })).toContainText(
    `Parcel never arrived ${tag}`,
  );
  await page.getByRole("button", { name: "Save and check rows" }).click();
  await expect(page.getByRole("heading", { name: "Check results" })).toBeVisible({
    timeout: 30_000,
  });
  await expect(counts(page)).toContainText("Rows to import3");
  await expect(counts(page)).toContainText("Duplicates1");
  await expect(counts(page)).toContainText("Rows with errors1");

  // Row-level reasons: the bad date, and the repeated ticket ID.
  const errors = page.getByRole("table", { name: "Rows with errors" });
  await expect(errors.getByRole("row").nth(1)).toContainText("5");
  await expect(errors).toContainText('"next tuesday" is not a date and time we understand');
  await page.getByRole("button", { name: "Duplicates (1)" }).click();
  await expect(page.getByRole("table", { name: "Duplicate rows" })).toContainText("repeats row 2");

  // The report downloads as CSV.
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download the report (CSV)" }).click();
  expect((await download).suggestedFilename()).toMatch(/^import-[\w-]+-issues\.csv$/);

  // Confirm, then the worker imports and the page shows the outcome.
  await page.getByRole("button", { name: "Import 3 tickets" }).click();
  const dialog = page.getByRole("dialog", { name: "Import 3 tickets?" });
  await expect(dialog).toContainText("2 rows with duplicates or errors are skipped");
  await dialog.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByText("Import complete")).toBeVisible({ timeout: 30_000 });
  await expect(counts(page)).toContainText("Imported3");
  await expect(counts(page)).toContainText("New customers2");

  await page.getByRole("link", { name: "See them in the inbox" }).click();
  await expect(page.getByText(`Parcel never arrived ${tag}`)).toBeVisible();

  // The same file again: everything is already there.
  await openImports(page);
  await expect(page.getByRole("table", { name: "Recent imports" })).toContainText("Completed");
  await uploadAndCheck(page, "history-again.csv", ticketsCsv(tag));
  await expect(counts(page)).toContainText("Rows to import0");
  await expect(counts(page)).toContainText("Duplicates4");
  await expect(page.getByText("No rows can be imported")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Import \d/ })).toHaveCount(0);
  await page.getByRole("button", { name: "Duplicates (4)" }).click();
  await expect(page.getByRole("table", { name: "Duplicate rows" })).toContainText(
    "a ticket with this ID was already imported",
  );
});

test("files that are not CSV and incomplete mappings are explained", async ({ page, request }) => {
  const tenant = await createTenant(request, "imports-bad");
  await staffLogin(page, tenant.org, tenant.admin);
  await openImports(page);

  // Refused in the browser: the extension.
  await page.getByLabel("CSV file").setInputFiles({
    name: "tickets.xlsx",
    mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    buffer: Buffer.from("PK\u0003\u0004"),
  });
  await expect(page.getByText("Choose a .csv, .tsv or .txt file.")).toBeVisible();

  // Refused by the server: a binary file named .csv.
  await upload(page, "renamed.csv", Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x00, 0x01]));
  await expect(
    page.getByText(/an Excel workbook or ZIP archive; save it as CSV first/),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/app\/imports$/);

  // No date column: the mapping cannot be completed, so the rows are not checked.
  await upload(page, "no-dates.csv", "Title,Body,Email\nHello,World,a@example.test\n");
  await expect(page.getByRole("heading", { name: "no-dates.csv", level: 1 })).toBeVisible();
  const problems = page.getByRole("list", { name: "Mapping problems" });
  await expect(problems).toContainText("created_at must be mapped.");
  await page.getByRole("button", { name: "Save and check rows" }).click();
  await expect(problems).toContainText("created_at must be mapped.");
  await expect(page.getByTestId("import-status")).toHaveText("Mapping");
});

test("an admin cancels an import before it runs; nothing is imported", async ({
  page,
  request,
}) => {
  const tenant = await createTenant(request, "imports-cancel");
  await staffLogin(page, tenant.org, tenant.admin);
  await openImports(page);
  await uploadAndCheck(page, "cancel-me.csv", ticketsCsv(`C${Date.now().toString(36)}`));

  await page.getByRole("button", { name: "Cancel import" }).click();
  const dialog = page.getByRole("dialog", { name: "Cancel this import?" });
  await dialog.getByRole("button", { name: "Cancel import" }).click();
  await expect(page.getByText("Import cancelled")).toBeVisible();
  await expect(page.getByTestId("import-status")).toHaveText("Cancelled");

  await page.getByRole("link", { name: "All imports" }).click();
  const history = page.getByRole("table", { name: "Recent imports" });
  await expect(history).toContainText("Cancelled");
  await expect(history).toContainText("Nothing was imported");
});

test("only admins of the organisation can open imports", async ({ page, request }) => {
  const tenant = await createTenant(request, "imports-perm");
  const other = await createTenant(request, "imports-other");

  // Agents do not see the page, and the API refuses them.
  await staffLogin(page, tenant.org, tenant.agent);
  await expect(
    page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Imports" }),
  ).toHaveCount(0);
  await page.goto("/app/imports");
  await expect(page.getByRole("heading", { name: "No access" })).toBeVisible();
  const refused = await apiRequest(request, "GET", "/imports", { token: tenant.agent.token });
  expect(refused.status()).toBe(403);

  // Another organisation's admin cannot open this organisation's import.
  const uploaded = await apiRequest(request, "POST", "/imports?filename=private.csv", {
    token: tenant.admin.token,
    data: Buffer.from(`${HEADER}\nP-1,Secret,Body,a@example.test,2025-02-01 09:00\n`),
    headers: { "Content-Type": "text/csv" },
  });
  expect(uploaded.status()).toBe(201);
  const { id } = (await uploaded.json()) as { id: string };
  await page.getByRole("button", { name: "Log out" }).click();
  await staffLogin(page, other.org, other.admin);
  await page.goto(`/app/imports/${id}`);
  await expect(page.getByTestId("error-state")).toBeVisible();
  await expect(page.getByText("private.csv")).toHaveCount(0);
  await page.goto("/app/imports");
  await expect(page.getByTestId("empty-state")).toContainText("No imports yet");
});
