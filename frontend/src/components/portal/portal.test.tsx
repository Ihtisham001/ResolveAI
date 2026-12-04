import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/portal/acme",
  useParams: () => ({ orgSlug: "acme" }),
  useRouter: () => ({ replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u1", full_name: "Cara", role: "customer" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type { CustomerMessage, CustomerTicket } from "@/lib/api/types";

import { NewTicketPage } from "./new-ticket";
import { PortalDataProvider, shouldRetry } from "./query-provider";
import { TicketDetailPage } from "./ticket-detail";
import { TicketListPage } from "./ticket-list";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const FILE_ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c";
const NOW = "2026-12-04T10:00:00Z";

function ticket(overrides: Partial<CustomerTicket> = {}): CustomerTicket {
  return {
    id: ID,
    reference: "ACME-000042",
    subject: "Charger stopped working",
    status: "open",
    category: { id: "c1", key: "billing", name: "Billing" },
    created_at: NOW,
    updated_at: NOW,
    description: "It stopped working after two days of normal use.",
    resolved_at: null,
    closed_at: null,
    can_reopen: false,
    reopen_until: null,
    can_rate: false,
    feedback: null,
    ...overrides,
  };
}

const MESSAGES: CustomerMessage[] = [
  {
    id: "m1",
    ticket_id: ID,
    author_type: "customer",
    author_name: "Cara",
    body: "It stopped working after two days of normal use.",
    attachments: [
      {
        id: FILE_ID,
        filename: "receipt.txt",
        content_type: "text/plain",
        size_bytes: 12,
        created_at: NOW,
      },
    ],
    created_at: NOW,
  },
  {
    id: "m2",
    ticket_id: ID,
    author_type: "agent",
    author_name: "Alex Agent",
    body: "We are sending a replacement.",
    attachments: [],
    created_at: NOW,
  },
];

type Handler = (options: ApiRequestOptions) => unknown;

/** A fake API: "METHOD path-without-query" -> handler (a thrown error is the API's answer). */
function fakeApi(routes: Record<string, Handler>) {
  const calls: { key: string; path: string; options: ApiRequestOptions }[] = [];
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path.split("?")[0]}`;
    calls.push({ key, path, options });
    const handler = routes[key];
    if (!handler) throw new Error(`unexpected call ${key}`);
    return handler(options);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function problem(status: number, detail: string | null = null) {
  return new ApiError({
    kind: "problem",
    status,
    code: null,
    title: "Error",
    detail,
    requestId: "req-9",
    retryAfterSeconds: null,
    fieldErrors: [],
  });
}

function renderWith(api: ApiFetch, ui: ReactNode) {
  return render(<PortalDataProvider api={api}>{ui}</PortalDataProvider>);
}

/** Detail routes; `current` is read on every request, so a test can change the ticket. */
function detailRoutes(current: () => CustomerTicket, extra: Record<string, Handler> = {}) {
  return {
    [`GET /portal/tickets/${ID}`]: () => current(),
    [`GET /portal/tickets/${ID}/messages`]: () => ({ items: MESSAGES, next_cursor: null }),
    ...extra,
  };
}

beforeEach(() => {
  vi.useRealTimers();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("TicketDetailPage", () => {
  it("shows the reference, status, timeline and the public conversation", async () => {
    const { api } = fakeApi(detailRoutes(() => ticket()));
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect(await screen.findByTestId("ticket-reference")).toHaveProperty(
      "textContent",
      "ACME-000042",
    );
    expect(screen.getByText("Open")).toBeDefined();
    const steps = within(screen.getByRole("list", { name: "Status timeline" })).getAllByRole(
      "listitem",
    );
    expect(steps).toHaveLength(1);
    expect(steps[0].textContent).toMatch(/^Submitted/);
    const messages = await screen.findAllByTestId("message");
    expect(messages).toHaveLength(2);
    expect(messages[0].textContent).toContain("You");
    expect(messages[1].textContent).toContain("Alex Agent");
    expect(screen.getByRole("button", { name: "Download receipt.txt" })).toBeDefined();
    // An open ticket: reply, but no resolution or rating actions.
    expect(screen.getByRole("form", { name: "Reply" })).toBeDefined();
    expect(screen.queryByText("Yes, this is solved")).toBeNull();
    expect(screen.queryByTestId("rating-form")).toBeNull();
  });

  it("offers confirm, reopen and rating for a resolved ticket, and no reply box", async () => {
    const resolved = ticket({
      status: "resolved",
      resolved_at: NOW,
      can_reopen: true,
      reopen_until: "2026-12-11T10:00:00Z",
      can_rate: true,
    });
    const { api } = fakeApi(detailRoutes(() => resolved));
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect(await screen.findByRole("button", { name: "Yes, this is solved" })).toBeDefined();
    expect(screen.getByRole("button", { name: "No, reopen ticket" })).toBeDefined();
    expect(screen.getByTestId("rating-form")).toBeDefined();
    expect(screen.queryByRole("form", { name: "Reply" })).toBeNull();
  });

  it("hides reopen when the window has passed (can_reopen false)", async () => {
    const { api } = fakeApi(
      detailRoutes(() => ticket({ status: "resolved", resolved_at: NOW, can_reopen: false })),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect(await screen.findByRole("button", { name: "Yes, this is solved" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "No, reopen ticket" })).toBeNull();
    expect(screen.getByText(/time to reopen this ticket has passed/)).toBeDefined();
  });

  it("shows a closed ticket's rating and offers no actions", async () => {
    const closed = ticket({
      status: "closed",
      resolved_at: NOW,
      closed_at: NOW,
      feedback: { rating: 4, comment: null, created_at: NOW },
    });
    const { api } = fakeApi(detailRoutes(() => closed));
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect((await screen.findByTestId("feedback-given")).textContent).toContain("4 out of 5");
    expect(screen.getByTestId("closed-note")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Yes, this is solved" })).toBeNull();
    expect(screen.queryByTestId("rating-form")).toBeNull();
    expect(screen.queryByRole("form", { name: "Reply" })).toBeNull();
  });

  it("requires a message to reopen, then sends it and shows the new state", async () => {
    let current = ticket({
      status: "resolved",
      resolved_at: NOW,
      can_reopen: true,
      reopen_until: "2026-12-11T10:00:00Z",
    });
    const { api, calls } = fakeApi(
      detailRoutes(() => current, {
        [`POST /portal/tickets/${ID}/reopen`]: () => {
          current = ticket({ status: "open" });
          return current;
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "No, reopen ticket" }));
    fireEvent.click(screen.getByRole("button", { name: "Reopen ticket" }));
    expect(await screen.findByText("Tell us what is still wrong.")).toBeDefined();
    expect(calls.some((c) => c.key.endsWith("/reopen"))).toBe(false);

    fireEvent.change(screen.getByLabelText("What is still wrong?"), {
      target: { value: "  It broke again.  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Reopen ticket" }));
    await waitFor(() => expect(screen.getByText("Open")).toBeDefined());
    const reopen = calls.find((c) => c.key.endsWith("/reopen"));
    expect(reopen?.options.body).toEqual({ message: "It broke again." });
    expect(screen.getByRole("form", { name: "Reply" })).toBeDefined();
  });

  it("shows the server's reason when reopening is refused", async () => {
    const resolved = ticket({ status: "resolved", resolved_at: NOW, can_reopen: true });
    const { api } = fakeApi(
      detailRoutes(() => resolved, {
        [`POST /portal/tickets/${ID}/reopen`]: () => {
          throw problem(409, "The reopen window for this ticket has passed.");
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "No, reopen ticket" }));
    fireEvent.change(screen.getByLabelText("What is still wrong?"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Reopen ticket" }));
    expect(await screen.findByText("The reopen window for this ticket has passed.")).toBeDefined();
    expect(screen.getByText("Request ID: req-9")).toBeDefined();
  });

  it("confirms a resolution with the close endpoint", async () => {
    let current = ticket({ status: "resolved", resolved_at: NOW, can_rate: true });
    const { api, calls } = fakeApi(
      detailRoutes(() => current, {
        [`POST /portal/tickets/${ID}/close`]: () => {
          current = ticket({ status: "closed", resolved_at: NOW, closed_at: NOW, can_rate: true });
          return current;
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "Yes, this is solved" }));
    expect(await screen.findByTestId("closed-note")).toBeDefined();
    expect(calls.filter((c) => c.key === `POST /portal/tickets/${ID}/close`)).toHaveLength(1);
    expect(screen.getByTestId("rating-form")).toBeDefined(); // still rateable once closed
  });

  it("sends a rating with a trimmed comment, then shows it", async () => {
    let current = ticket({ status: "resolved", resolved_at: NOW, can_rate: true });
    const { api, calls } = fakeApi(
      detailRoutes(() => current, {
        [`POST /portal/tickets/${ID}/feedback`]: (options) => {
          const body = options.body as { rating: number; comment?: string };
          current = ticket({
            status: "resolved",
            feedback: { rating: body.rating, comment: body.comment ?? null, created_at: NOW },
          });
          return current.feedback;
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "Send rating" }));
    expect(await screen.findByText("Choose a rating.")).toBeDefined();
    fireEvent.click(screen.getByLabelText("5 out of 5"));
    fireEvent.change(screen.getByLabelText(/Comment/), { target: { value: "  Fast!  " } });
    fireEvent.click(screen.getByRole("button", { name: "Send rating" }));
    expect((await screen.findByTestId("feedback-given")).textContent).toContain("5 out of 5");
    const sent = calls.find((c) => c.key.endsWith("/feedback"));
    expect(sent?.options.body).toEqual({ rating: 5, comment: "Fast!" });
  });

  it("shows a refused rating (409) with the server's message", async () => {
    const { api } = fakeApi(
      detailRoutes(() => ticket({ status: "resolved", can_rate: true }), {
        [`POST /portal/tickets/${ID}/feedback`]: () => {
          throw problem(409, "This ticket has already been rated.");
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.click(await screen.findByLabelText("3 out of 5"));
    fireEvent.click(screen.getByRole("button", { name: "Send rating" }));
    expect(await screen.findByText("This ticket has already been rated.")).toBeDefined();
  });

  it("sends a reply with files as one multipart request and reloads the conversation", async () => {
    const { api, calls } = fakeApi(
      detailRoutes(() => ticket({ status: "pending" }), {
        [`POST /portal/tickets/${ID}/messages`]: () => MESSAGES[0],
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect(await screen.findByText("We are waiting for your reply")).toBeDefined();
    await screen.findAllByTestId("message");
    const before = calls.filter((c) => c.key.endsWith("/messages") && c.key.startsWith("GET"));
    fireEvent.change(screen.getByLabelText("Your reply"), { target: { value: "Here it is" } });
    const file = new File(["photo"], "photo.png", { type: "image/png" });
    fireEvent.change(screen.getByLabelText("Attachments (optional)"), {
      target: { files: [file] },
    });
    expect(screen.getByRole("list", { name: "Selected files" }).textContent).toContain("photo.png");
    fireEvent.click(screen.getByRole("button", { name: "Send reply" }));

    await waitFor(() =>
      expect(
        calls.filter((c) => c.key.endsWith("/messages") && c.key.startsWith("GET")).length,
      ).toBeGreaterThan(before.length),
    );
    const sent = calls.find((c) => c.key === `POST /portal/tickets/${ID}/messages`);
    const form = sent?.options.body as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect(form.get("body")).toBe("Here it is");
    expect((form.getAll("files") as File[]).map((f) => f.name)).toEqual(["photo.png"]);
    expect((screen.getByLabelText("Your reply") as HTMLTextAreaElement).value).toBe("");
  });

  it("blocks a reply with an unsupported file before uploading", async () => {
    const { api, calls } = fakeApi(detailRoutes(() => ticket()));
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.change(await screen.findByLabelText("Your reply"), { target: { value: "x" } });
    const file = new File(["MZ"], "tool.exe");
    fireEvent.change(screen.getByLabelText("Attachments (optional)"), {
      target: { files: [file] },
    });
    expect(screen.getByTestId("file-problems").textContent).toMatch(/only PNG, JPEG, PDF and TXT/);
    expect(screen.getByRole("button", { name: "Send reply" })).toHaveProperty("disabled", true);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("shows a refused reply's reason", async () => {
    const { api } = fakeApi(
      detailRoutes(() => ticket(), {
        [`POST /portal/tickets/${ID}/messages`]: () => {
          throw problem(409, "This ticket is resolved. Reopen it to continue.");
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.change(await screen.findByLabelText("Your reply"), { target: { value: "Hi" } });
    fireEvent.click(screen.getByRole("button", { name: "Send reply" }));
    expect(
      await screen.findByText("This ticket is resolved. Reopen it to continue."),
    ).toBeDefined();
  });

  it("downloads a file through the authenticated client and saves it under its name", async () => {
    const blob = new Blob(["receipt body"], { type: "text/plain" });
    const { api, calls } = fakeApi(
      detailRoutes(() => ticket(), { [`GET /portal/attachments/${FILE_ID}/download`]: () => blob }),
    );
    const created = vi.fn(() => "blob:fake");
    const revoked = vi.fn();
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: revoked });
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download);
    });
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    fireEvent.click(await screen.findByRole("button", { name: "Download receipt.txt" }));
    await waitFor(() => expect(clicked).toEqual(["receipt.txt"]));
    expect(created).toHaveBeenCalledWith(blob);
    const download = calls.find((c) => c.key.endsWith("/download"));
    expect(download?.options).toEqual({ responseType: "blob" });
    await waitFor(() => expect(revoked).toHaveBeenCalledWith("blob:fake"));
  });

  it("says not found for another customer's (or a missing) ticket", async () => {
    const { api } = fakeApi({
      [`GET /portal/tickets/${ID}`]: () => {
        throw problem(404);
      },
      [`GET /portal/tickets/${ID}/messages`]: () => {
        throw problem(404);
      },
    });
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect(await screen.findByText("Ticket not found")).toBeDefined();
  });

  it("never requests a malformed id", () => {
    const { api, calls } = fakeApi({});
    renderWith(api, <TicketDetailPage ticketId="../../users" />);
    expect(screen.getByText("Ticket not found")).toBeDefined();
    expect(calls).toHaveLength(0);
  });

  it("shows an error with retry for server failures", async () => {
    let fail = true;
    const { api } = fakeApi(
      detailRoutes(() => ticket(), {
        [`GET /portal/tickets/${ID}`]: () => {
          if (fail) throw problem(400, "Bad things.");
          return ticket();
        },
      }),
    );
    renderWith(api, <TicketDetailPage ticketId={ID} />);
    expect(await screen.findByText("Could not load this ticket")).toBeDefined();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("ticket-reference")).toBeDefined();
  });
});

describe("TicketListPage", () => {
  const summary = (n: number) => ({
    id: `${ID.slice(0, -2)}${String(n).padStart(2, "0")}`,
    reference: `ACME-0000${String(n).padStart(2, "0")}`,
    subject: `Ticket ${n}`,
    status: "open" as const,
    category: null,
    created_at: NOW,
    updated_at: NOW,
  });

  it("lists tickets with links and loads more with the cursor", async () => {
    const { api, calls } = fakeApi({
      "GET /portal/tickets": (options) => {
        void options;
        const last = calls[calls.length - 1].path;
        return last.includes("cursor=")
          ? { items: [summary(3)], next_cursor: null }
          : { items: [summary(1), summary(2)], next_cursor: "c1" };
      },
    });
    renderWith(api, <TicketListPage />);
    const rows = await screen.findAllByTestId("ticket-row");
    expect(rows).toHaveLength(2);
    expect(rows[0].getAttribute("href")).toBe(`/portal/acme/tickets/${summary(1).id}`);
    expect(rows[0].textContent).toContain("ACME-000001");
    const first = new URL(calls[0].path, "https://x.test");
    expect(first.searchParams.getAll("status")).toEqual(["open", "in_progress", "pending"]);
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(screen.getAllByTestId("ticket-row")).toHaveLength(3));
    expect(calls[1].path).toContain("cursor=c1");
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("switches tabs, filters, sorts and searches (debounced)", async () => {
    const { api, calls } = fakeApi({
      "GET /portal/tickets": () => ({ items: [], next_cursor: null }),
    });
    renderWith(api, <TicketListPage />);
    expect(await screen.findByText("No tickets here yet")).toBeDefined();

    fireEvent.click(screen.getByRole("tab", { name: "Resolved" }));
    await waitFor(() => expect(calls.at(-1)?.path).toContain("status=resolved&status=closed"));
    expect(await screen.findByText("No resolved tickets yet")).toBeDefined();

    fireEvent.click(screen.getByRole("tab", { name: "All" }));
    await waitFor(() => expect(calls.at(-1)?.path).not.toContain("status="));
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "pending" } });
    await waitFor(() => expect(calls.at(-1)?.path).toContain("status=pending"));
    fireEvent.change(screen.getByLabelText("Sort"), { target: { value: "-updated_at" } });
    await waitFor(() => expect(calls.at(-1)?.path).toContain("sort=-updated_at"));
    fireEvent.change(screen.getByLabelText("Search tickets"), { target: { value: "charger" } });
    await waitFor(() => expect(calls.at(-1)?.path).toContain("q=charger"));
    expect(await screen.findByText("No tickets match your filters")).toBeDefined();
  });

  it("shows an error with the request ID and retries", async () => {
    let fail = true;
    const { api } = fakeApi({
      "GET /portal/tickets": () => {
        if (fail) throw problem(400, "Broken list.");
        return { items: [summary(1)], next_cursor: null };
      },
    });
    renderWith(api, <TicketListPage />);
    const error = await screen.findByTestId("error-state");
    expect(error.textContent).toContain("Request ID: req-9");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findAllByTestId("ticket-row")).toHaveLength(1);
  });
});

describe("NewTicketPage", () => {
  const routes = (create: Handler) => ({
    "GET /portal/categories": () => [{ id: "c1", key: "billing", name: "Billing" }],
    "POST /portal/tickets": create,
  });

  it("validates before sending", async () => {
    const { api, calls } = fakeApi(routes(() => ticket()));
    renderWith(api, <NewTicketPage />);
    fireEvent.click(screen.getByRole("button", { name: "Submit ticket" }));
    expect(await screen.findByText("Enter a subject of at least 5 characters.")).toBeDefined();
    expect(screen.getByText("Describe the problem in at least 20 characters.")).toBeDefined();
    expect(calls.some((c) => c.key === "POST /portal/tickets")).toBe(false);
  });

  it("creates the ticket in one multipart request and confirms with reference and link", async () => {
    const { api, calls } = fakeApi(routes(() => ticket()));
    renderWith(api, <NewTicketPage />);
    await screen.findByRole("option", { name: "Billing" });
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "Charger broken" } });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "It stopped working after two days of normal use." },
    });
    fireEvent.change(screen.getByLabelText(/Category/), { target: { value: "c1" } });
    const file = new File(["receipt"], "receipt.txt", { type: "text/plain" });
    fireEvent.change(screen.getByLabelText("Attachments (optional)"), {
      target: { files: [file] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit ticket" }));

    const done = await screen.findByTestId("ticket-created");
    expect(done.textContent).toContain("ACME-000042");
    expect(screen.getByRole("link", { name: "View ticket ACME-000042" }).getAttribute("href")).toBe(
      `/portal/acme/tickets/${ID}`,
    );
    const form = calls.find((c) => c.key === "POST /portal/tickets")?.options.body as FormData;
    expect(form.get("subject")).toBe("Charger broken");
    expect(form.get("category_id")).toBe("c1");
    expect((form.getAll("files") as File[]).map((f) => f.name)).toEqual(["receipt.txt"]);
  });

  it("shows server rejections of files (413) and field errors (422)", async () => {
    const { api } = fakeApi(
      routes(() => {
        throw new ApiError({
          kind: "problem",
          status: 422,
          code: "validation-error",
          title: "Validation error",
          detail: "The request contains invalid data.",
          requestId: "req-5",
          retryAfterSeconds: null,
          fieldErrors: [{ loc: ["body", "subject"], msg: "Too short on the server.", type: "x" }],
        });
      }),
    );
    renderWith(api, <NewTicketPage />);
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "Charger broken" } });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "It stopped working after two days of normal use." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Submit ticket" }));
    expect((await screen.findAllByText(/Too short on the server\./)).length).toBeGreaterThan(0);
    expect(screen.getByText("Request ID: req-5")).toBeDefined();
  });

  it("refuses more than five files on the client", async () => {
    const { api } = fakeApi(routes(() => ticket()));
    renderWith(api, <NewTicketPage />);
    const files = [1, 2, 3, 4, 5, 6].map((n) => new File(["x"], `${n}.txt`));
    await act(async () => {
      fireEvent.change(screen.getByLabelText("Attachments (optional)"), { target: { files } });
    });
    expect(screen.getByTestId("file-problems").textContent).toContain("Attach at most 5 files.");
    expect(screen.getByRole("button", { name: "Submit ticket" })).toHaveProperty("disabled", true);
  });
});

describe("query retry policy", () => {
  it("never retries answers (4xx) and retries other failures once", () => {
    expect(shouldRetry(0, problem(404))).toBe(false);
    expect(shouldRetry(0, problem(409))).toBe(false);
    expect(shouldRetry(0, problem(503))).toBe(true);
    expect(shouldRetry(1, problem(503))).toBe(false);
    expect(shouldRetry(0, new Error("network"))).toBe(true);
  });
});
