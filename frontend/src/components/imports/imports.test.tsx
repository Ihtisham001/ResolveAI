import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/app/imports",
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "me", email: "ada@example.test", full_name: "Ada Admin", role: "admin" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: ["imports.manage"],
    session_id: "s",
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));
const saved = vi.hoisted(() => ({ saveBlob: vi.fn() }));
vi.mock("@/components/portal/hooks", () => ({ saveBlob: saved.saveBlob }));

import { DataProvider } from "@/components/data/query-provider";
import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";
import { ApiError } from "@/lib/api/problem";
import type {
  ImportField,
  ImportJobDetail,
  ImportMappingIn,
  ImportRowIssue,
  ImportStatus,
} from "@/lib/api/types";
import { cleanMapping, fileProblem, progressPercent, summary } from "@/lib/imports/format";

import { ImportPage } from "./import-page";
import { ImportsPage } from "./imports-page";

const JOB = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a51";
const OLD = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a52";

const FIELDS: ImportField[] = [
  { key: "external_id", label: "Ticket ID", required: false, description: "Id in the old tool." },
  { key: "subject", label: "Subject", required: true, description: "One line." },
  { key: "description", label: "Description", required: true, description: "The question." },
  { key: "customer_email", label: "Customer email", required: false, description: "Email." },
  { key: "created_at", label: "Created", required: true, description: "When it was opened." },
];

function job(overrides: Partial<ImportJobDetail> = {}): ImportJobDetail {
  return {
    id: JOB,
    original_filename: "tickets.csv",
    file_size: 2048,
    status: "uploaded",
    counts: {
      total: 1000,
      processed: 0,
      valid: 0,
      duplicates: 0,
      errors: 0,
      imported: 0,
      new_customers: 0,
    },
    failure_reason: null,
    uploaded_by: "me",
    created_at: "2026-12-11T09:00:00Z",
    updated_at: "2026-12-11T09:00:00Z",
    validated_at: null,
    started_at: null,
    finished_at: null,
    encoding: "utf-8",
    delimiter: ",",
    headers: ["Ticket", "Title", "Body", "Email", "Opened"],
    preview: [["T1", "Late order", "Where is it?", "a@ex.io", "2025-02-01"]],
    mapping: {
      external_id: "Ticket",
      description: "Body",
      customer_email: "Email",
      created_at: "Opened",
    },
    suggested_mapping: {
      external_id: "Ticket",
      description: "Body",
      customer_email: "Email",
      created_at: "Opened",
    },
    mapping_problems: ["subject must be mapped."],
    options: { day_first: true, analyse: false },
    ...overrides,
  };
}

const ISSUES: Record<string, ImportRowIssue[]> = {
  error: [
    {
      import_id: JOB,
      row_number: 7,
      kind: "error",
      errors: [
        { field: "created_at", message: "is not a date" },
        { field: "subject", message: "is empty" },
      ],
      values: { Title: "", Opened: "soon" },
    },
  ],
  duplicate: [
    {
      import_id: JOB,
      row_number: 9,
      kind: "duplicate",
      errors: [{ field: "external_id", message: "repeats row 4" }],
      values: { Ticket: "T3" },
    },
  ],
};

function conflict(detail: string) {
  return new ApiError({
    kind: "problem",
    status: 409,
    code: null,
    title: "Conflict",
    detail,
    requestId: "req-1",
    retryAfterSeconds: null,
    fieldErrors: [],
  });
}

/** A fake API with one stored job; `server.next` is what the next GET of the job returns. */
function fakeApi(initial: ImportJobDetail = job()) {
  const calls: { key: string; body: unknown; contentType?: string }[] = [];
  const server = { job: initial, next: null as ImportJobDetail | null };
  const set = (status: ImportStatus, extra: Partial<ImportJobDetail> = {}) => {
    server.job = { ...server.job, status, updated_at: `${Date.now()}-${calls.length}`, ...extra };
    return server.job;
  };
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path}`;
    calls.push({ key, body: options.body, contentType: options.contentType });
    if (key === "GET /imports/fields") return FIELDS;
    if (key === "GET /imports")
      return [
        server.job,
        {
          ...job({ id: OLD, status: "completed", original_filename: "old.csv" }),
          counts: { ...server.job.counts, imported: 12, new_customers: 3 },
        },
      ];
    if (key.startsWith("POST /imports?filename=")) return set("uploaded");
    if (key === `GET /imports/${JOB}`) {
      if (server.next) [server.job, server.next] = [server.next, null];
      return server.job;
    }
    if (key === `PUT /imports/${JOB}/mapping`) {
      const { mapping } = options.body as ImportMappingIn;
      return set("uploaded", {
        mapping,
        mapping_problems: mapping.subject ? [] : ["subject must be mapped."],
      });
    }
    if (key === `POST /imports/${JOB}/validate`) return set("validating");
    if (key === `POST /imports/${JOB}/start`)
      return set("importing", { counts: { ...server.job.counts, processed: 0 } });
    if (key === `POST /imports/${JOB}/cancel`) {
      if (server.job.status === "completed")
        throw conflict("A completed import cannot be cancelled.");
      return set("cancelled");
    }
    const issues = /^GET \/imports\/[\w-]+\/issues\?kind=(\w+)$/.exec(key);
    if (issues) return ISSUES[issues[1]];
    if (key === `GET /imports/${JOB}/errors.csv`) return new Blob(["row,kind"]);
    throw new Error(`unexpected call ${key}`);
  });
  return { api: api as unknown as ApiFetch, calls, server };
}

function renderWith(api: ApiFetch, ui: React.ReactNode) {
  return render(<DataProvider api={api}>{ui}</DataProvider>);
}

const READY = job({
  status: "ready",
  mapping_problems: [],
  counts: {
    total: 10,
    processed: 10,
    valid: 8,
    duplicates: 1,
    errors: 1,
    imported: 0,
    new_customers: 0,
  },
});

afterEach(() => {
  vi.useRealTimers();
  nav.push.mockReset();
  saved.saveBlob.mockReset();
});

describe("import format helpers", () => {
  it("checks the picked file only for what the browser can see", () => {
    const file = (name: string, size: number) => new File(["x".repeat(size)], name);
    expect(fileProblem(file("t.csv", 10))).toBeNull();
    expect(fileProblem(file("T.TSV", 10))).toBeNull();
    expect(fileProblem(file("t.xlsx", 10))).toBe("Choose a .csv, .tsv or .txt file.");
    expect(fileProblem(file("t.csv", 0))).toBe("The file is empty.");
    const big = { name: "t.csv", size: 10 * 1024 * 1024 } as File;
    expect(fileProblem(big)).toMatch(/^The file is 10(\.0)? MB; the limit is 9\.5 MB\.$/);
  });

  it("words progress and outcomes", () => {
    const counts = READY.counts;
    expect(progressPercent({ ...counts, total: 400, processed: 100 })).toBe(25);
    expect(progressPercent({ ...counts, total: 0, processed: 0 })).toBe(100);
    expect(summary(READY)).toBe("8 rows to import, 1 duplicate, 1 error");
    expect(
      summary({ status: "completed", counts: { ...counts, imported: 1, new_customers: 2 } }),
    ).toBe("1 ticket imported, 2 new customers");
    expect(summary({ status: "cancelled", counts })).toBe("Nothing was imported");
    expect(cleanMapping({ subject: "Title", status: "" })).toEqual({ subject: "Title" });
  });
});

describe("ImportsPage (P11-T4)", () => {
  it("lists recent imports with their status and result", async () => {
    const { api } = fakeApi();
    renderWith(api, <ImportsPage />);
    const table = await screen.findByRole("table", { name: "Recent imports" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1].textContent).toContain("tickets.csv");
    expect(rows[1].textContent).toContain("Mapping");
    expect(rows[2].textContent).toContain("12 tickets imported, 3 new customers");
    expect(within(rows[2]).getByRole("link", { name: "old.csv" }).getAttribute("href")).toBe(
      `/app/imports/${OLD}`,
    );
  });

  it("refuses a non-CSV file before sending it", async () => {
    const { api, calls } = fakeApi();
    renderWith(api, <ImportsPage />);
    const input = screen.getByLabelText("CSV file");
    fireEvent.change(input, { target: { files: [new File(["PK"], "tickets.xlsx")] } });
    expect(screen.getByText("Choose a .csv, .tsv or .txt file.")).toBeTruthy();
    expect(input.getAttribute("aria-invalid")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Upload and map columns" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false));
  });

  it("uploads the file itself as text/csv and opens the import", async () => {
    const { api, calls } = fakeApi();
    renderWith(api, <ImportsPage />);
    const file = new File(["a,b\n1,2\n"], "my tickets.csv", { type: "application/vnd.ms-excel" });
    fireEvent.change(screen.getByLabelText("CSV file"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload and map columns" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith(`/app/imports/${JOB}`));
    const upload = calls.find((c) => c.key.startsWith("POST /imports?"));
    expect(upload?.key).toBe("POST /imports?filename=my+tickets.csv");
    expect(upload?.body).toBe(file);
    expect(upload?.contentType).toBe("text/csv");
  });

  it("shows the server's reason when it refuses the file", async () => {
    const { api } = fakeApi();
    const refusing = (async (path: string, options?: ApiRequestOptions) => {
      if (path.startsWith("/imports?")) {
        throw new ApiError({
          kind: "problem",
          status: 422,
          code: "import-file-rejected",
          title: "Unprocessable",
          detail: "The file has 2 columns named Email.",
          requestId: "req-2",
          retryAfterSeconds: null,
          fieldErrors: [],
        });
      }
      return api(path, options);
    }) as ApiFetch;
    renderWith(refusing, <ImportsPage />);
    fireEvent.change(screen.getByLabelText("CSV file"), {
      target: { files: [new File(["x"], "t.csv")] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Upload and map columns" }));
    expect(await screen.findByText("The file has 2 columns named Email.")).toBeTruthy();
    expect(nav.push).not.toHaveBeenCalled();
  });
});

describe("ImportPage (P11-T4)", () => {
  it("shows the suggested mapping, the preview and the server's mapping problems", async () => {
    const { api, calls } = fakeApi();
    renderWith(api, <ImportPage importId={JOB} />);
    expect(await screen.findByRole("heading", { name: "tickets.csv" })).toBeTruthy();
    expect((screen.getByLabelText("Ticket ID") as HTMLSelectElement).value).toBe("Ticket");
    expect((screen.getByLabelText("Subject (required)") as HTMLSelectElement).value).toBe("");
    expect(
      within(screen.getByRole("list", { name: "Mapping problems" })).getByText(
        "subject must be mapped.",
      ),
    ).toBeTruthy();
    expect(
      within(screen.getByRole("table", { name: "File preview" })).getByText("Late order"),
    ).toBeTruthy();

    // Saving an incomplete mapping does not start the dry run.
    fireEvent.click(screen.getByRole("button", { name: "Save and check rows" }));
    await waitFor(() => expect(calls.filter((c) => c.key.startsWith("PUT"))).toHaveLength(1));
    expect(calls.some((c) => c.key.endsWith("/validate"))).toBe(false);
    expect(screen.getByText("subject must be mapped.")).toBeTruthy();
  });

  it("saves a complete mapping with the options, then shows the check's progress", async () => {
    const { api, calls } = fakeApi();
    renderWith(api, <ImportPage importId={JOB} />);
    fireEvent.change(await screen.findByLabelText("Subject (required)"), {
      target: { value: "Title" },
    });
    fireEvent.change(screen.getByLabelText("Ticket ID"), { target: { value: "" } });
    fireEvent.click(screen.getByLabelText(/Dates are day first/));
    fireEvent.click(screen.getByRole("button", { name: "Save and check rows" }));

    expect(await screen.findByRole("progressbar", { name: "Checking rows" })).toBeTruthy();
    const put = calls.find((c) => c.key === `PUT /imports/${JOB}/mapping`);
    expect(put?.body).toEqual({
      mapping: {
        subject: "Title",
        description: "Body",
        customer_email: "Email",
        created_at: "Opened",
      },
      options: { day_first: false, analyse: false },
    });
    expect(calls.map((c) => c.key)).toContain(`POST /imports/${JOB}/validate`);
    expect(screen.getByRole("status").textContent).toBe("Import status: Checking rows.");
  });

  it("polls a running check until its results are in", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const running = job({
      status: "validating",
      mapping_problems: [],
      counts: { ...READY.counts, processed: 250, total: 1000, valid: 0, duplicates: 0, errors: 0 },
    });
    const { api, server } = fakeApi(running);
    renderWith(api, <ImportPage importId={JOB} />);
    const bar = await screen.findByRole("progressbar", { name: "Checking rows" });
    expect(bar.getAttribute("aria-valuenow")).toBe("25");
    expect(bar.getAttribute("aria-valuetext")).toBe("25%: 250 of 1000 rows");

    server.next = { ...READY, updated_at: "later" };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_100);
    });
    expect(await screen.findByRole("heading", { name: "Check results" })).toBeTruthy();
    expect(screen.getByLabelText("Counts").textContent).toContain("Rows to import8");
  });

  it("lists refused rows and duplicates with their reasons, and downloads the report", async () => {
    const { api, calls } = fakeApi(READY);
    renderWith(api, <ImportPage importId={JOB} />);
    const errors = await screen.findByRole("table", { name: "Rows with errors" });
    const row = within(errors).getAllByRole("row")[1];
    expect(row.textContent).toContain("7");
    expect(row.textContent).toContain("Created: is not a date");
    expect(row.textContent).toContain("Subject: is empty");

    fireEvent.click(screen.getByRole("button", { name: "Duplicates (1)" }));
    const duplicates = await screen.findByRole("table", { name: "Duplicate rows" });
    expect(duplicates.textContent).toContain("Ticket ID: repeats row 4");

    fireEvent.click(screen.getByRole("button", { name: "Download the report (CSV)" }));
    await waitFor(() => expect(saved.saveBlob).toHaveBeenCalledTimes(1));
    expect(saved.saveBlob.mock.calls[0][1]).toBe(`import-${JOB}-issues.csv`);
    expect(calls.map((c) => c.key)).toContain(`GET /imports/${JOB}/errors.csv`);
  });

  it("imports only after confirmation, then shows the import's progress", async () => {
    const { api, calls } = fakeApi(READY);
    renderWith(api, <ImportPage importId={JOB} />);
    fireEvent.click(await screen.findByRole("button", { name: "Import 8 tickets" }));
    const dialog = await screen.findByRole("dialog", { name: "Import 8 tickets?" });
    expect(dialog.textContent).toContain("2 rows with duplicates or errors are skipped");
    expect(calls.some((c) => c.key.endsWith("/start"))).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Import" }));
    expect(await screen.findByRole("progressbar", { name: "Importing tickets" })).toBeTruthy();
    expect(calls.map((c) => c.key)).toContain(`POST /imports/${JOB}/start`);
  });

  it("goes back to the mapping from the results without a request", async () => {
    const { api, calls } = fakeApi(READY);
    renderWith(api, <ImportPage importId={JOB} />);
    fireEvent.click(await screen.findByRole("button", { name: "Change the mapping" }));
    expect(screen.getByRole("form", { name: "Column mapping" })).toBeTruthy();
    const before = calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Keep the previous check" }));
    expect(screen.getByRole("heading", { name: "Check results" })).toBeTruthy();
    expect(calls.length).toBe(before);
  });

  it("after a changed mapping is checked, shows the new results, not the mapping", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { api, server } = fakeApi(
      job({ ...READY, mapping: { ...READY.mapping, subject: "Title" } }),
    );
    renderWith(api, <ImportPage importId={JOB} />);
    fireEvent.click(await screen.findByRole("button", { name: "Change the mapping" }));
    fireEvent.change(screen.getByLabelText("Ticket ID"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and check rows" }));
    expect(await screen.findByRole("progressbar", { name: "Checking rows" })).toBeTruthy();

    server.next = { ...READY, updated_at: "checked again" };
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_100);
    });
    expect(await screen.findByRole("heading", { name: "Check results" })).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Column mapping" })).toBeNull();
  });

  it("cancels a running import after confirmation", async () => {
    const importing = job({
      status: "importing",
      mapping_problems: [],
      counts: { ...READY.counts, processed: 4 },
    });
    const { api, calls } = fakeApi(importing);
    renderWith(api, <ImportPage importId={JOB} />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel import" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this import?" });
    expect(dialog.textContent).toContain("Every ticket imported so far is rolled back.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel import" }));
    expect(await screen.findByText("Import cancelled")).toBeTruthy();
    expect(calls.map((c) => c.key)).toContain(`POST /imports/${JOB}/cancel`);
  });

  it("summarises a completed import", async () => {
    const done = job({
      status: "completed",
      mapping_problems: [],
      counts: { ...READY.counts, imported: 8, new_customers: 3 },
    });
    const { api } = fakeApi(done);
    renderWith(api, <ImportPage importId={JOB} />);
    expect(await screen.findByText("Import complete")).toBeTruthy();
    expect(screen.getByLabelText("Counts").textContent).toContain("Imported8");
    expect(screen.getByLabelText("Counts").textContent).toContain("New customers3");
    // Imported tickets are unassigned, so the link opens the "All" view, not "Mine".
    expect(screen.getByRole("link", { name: "See them in the inbox" }).getAttribute("href")).toBe(
      "/app/inbox?view=all",
    );
    expect(screen.queryByRole("button", { name: "Cancel import" })).toBeNull();
  });

  it("explains a failure and can check the rows again", async () => {
    const failed = job({
      status: "failed",
      mapping_problems: [],
      failure_reason: "The import stopped unexpectedly. Nothing was imported; try again.",
    });
    const { api, calls } = fakeApi(failed);
    renderWith(api, <ImportPage importId={JOB} />);
    expect(await screen.findByText("The import failed")).toBeTruthy();
    expect(screen.getByText(/The import stopped unexpectedly/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Check the rows again" }));
    expect(await screen.findByRole("progressbar", { name: "Checking rows" })).toBeTruthy();
    expect(calls.map((c) => c.key)).toContain(`POST /imports/${JOB}/validate`);
  });

  it("shows not found for a malformed id without a request", () => {
    const { api, calls } = fakeApi();
    renderWith(api, <ImportPage importId="../users" />);
    expect(screen.getByRole("heading", { name: "Import not found" })).toBeTruthy();
    expect(calls).toHaveLength(0);
  });
});
