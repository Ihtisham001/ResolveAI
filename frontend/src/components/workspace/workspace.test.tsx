import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const identity = vi.hoisted(() => ({
  permissions: [
    "tickets.read.all",
    "tickets.update",
    "tickets.assign.self",
    "messages.internal",
  ] as string[],
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/app/tickets/x",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u-me", full_name: "Alex Agent", role: "agent" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: identity.permissions,
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type {
  CustomerProfile,
  StaffMessage,
  StaffTicket,
  StaffTicketSummary,
  TicketEvent,
} from "@/lib/api/types";

import { TicketWorkspacePage } from "./ticket-workspace";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const CATEGORY = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a51";
const NOW = "2026-12-04T10:00:00Z";
const CUSTOMER = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c";

function ticket(overrides: Partial<StaffTicket> = {}): StaffTicket {
  return {
    id: ID,
    reference: "ACME-000042",
    subject: "Charger stopped working",
    status: "in_progress",
    priority: "medium",
    category: { id: CATEGORY, key: "billing", name: "Billing" },
    assignee: null,
    customer: { id: CUSTOMER, full_name: "Cara Customer", email: "cara@example.test" },
    escalated: false,
    version: 3,
    created_at: NOW,
    updated_at: NOW,
    description: "It stopped working after two days.",
    priority_source: "default",
    category_source: "customer",
    source: "portal",
    reopen_count: 0,
    first_response_at: null,
    first_resolved_at: null,
    resolved_at: null,
    closed_at: null,
    next_statuses: ["pending", "resolved"],
    can_escalate: true,
    sla: null,
    ...overrides,
  };
}

const MESSAGES: StaffMessage[] = [
  {
    id: "m1",
    ticket_id: ID,
    author_type: "customer",
    author: { id: "u-cust", full_name: "Cara Customer" },
    visibility: "public",
    body: "It stopped working after two days.",
    attachments: [],
    created_at: NOW,
  },
  {
    id: "m2",
    ticket_id: ID,
    author_type: "agent",
    author: { id: "u-other", full_name: "Sam Staff" },
    visibility: "internal",
    body: "Known batch issue, replace it.",
    attachments: [],
    created_at: NOW,
  },
];

const EVENTS: TicketEvent[] = [
  {
    id: "e1",
    ticket_id: ID,
    event_type: "created",
    actor_type: "user",
    actor: { id: "u-cust", full_name: "Cara Customer" },
    from_value: null,
    to_value: { status: "open" },
    metadata: {},
    created_at: NOW,
  },
  {
    id: "e2",
    ticket_id: ID,
    event_type: "status_changed",
    actor_type: "user",
    actor: { id: "u-other", full_name: "Sam Staff" },
    from_value: { status: "open" },
    to_value: { status: "in_progress" },
    metadata: {},
    created_at: NOW,
  },
];

function profile(overrides: Partial<CustomerProfile> = {}): CustomerProfile {
  return {
    id: CUSTOMER,
    full_name: "Cara Customer",
    email: "cara@example.test",
    phone: null,
    external_ref: null,
    has_portal_account: true,
    created_at: "2026-11-02T09:00:00Z",
    tickets: { total: 1, open: 1, resolved: 0 },
    csat: { ratings: 0, satisfied: 0, average: null, recent: [] },
    ...overrides,
  };
}

function summary(id: string, reference: string, subject: string): StaffTicketSummary {
  const base = ticket();
  return {
    id,
    reference,
    subject,
    status: base.status,
    priority: base.priority,
    category: base.category,
    assignee: base.assignee,
    customer: base.customer,
    escalated: base.escalated,
    version: 1,
    created_at: NOW,
    updated_at: NOW,
    sla: null,
  };
}

type Handler = (options: ApiRequestOptions) => unknown;

function fakeApi(current: () => StaffTicket, extra: Record<string, Handler> = {}) {
  const calls: { key: string; options: ApiRequestOptions; path: string }[] = [];
  const routes: Record<string, Handler> = {
    [`GET /tickets/${ID}`]: () => current(),
    [`GET /tickets/${ID}/messages`]: () => ({ items: MESSAGES, next_cursor: null }),
    [`GET /tickets/${ID}/events`]: () => ({ items: EVENTS, next_cursor: null }),
    "GET /ticket-categories": () => [
      { id: CATEGORY, key: "billing", name: "Billing", is_active: true },
    ],
    [`GET /customers/${CUSTOMER}`]: () => profile(),
    // The customer panel's list (`/tickets?customer_id=…`): only this ticket by default.
    "GET /tickets": () => ({
      items: [summary(ID, "ACME-000042", "Charger stopped working")],
      next_cursor: null,
    }),
    ...extra,
  };
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path.split("?")[0]}`;
    calls.push({ key, options, path });
    const handler = routes[key];
    if (!handler) throw new Error(`unexpected call ${key}`);
    return handler(options);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function conflict(detail: string) {
  return new ApiError({
    kind: "problem",
    status: 409,
    code: "conflict",
    title: "Conflict",
    detail,
    requestId: "req-3",
    retryAfterSeconds: null,
    fieldErrors: [],
  });
}

function renderWorkspace(api: ApiFetch, ticketId = ID) {
  return render(
    <DataProvider api={api}>
      <TicketWorkspacePage ticketId={ticketId} />
    </DataProvider>,
  );
}

function count(calls: { key: string }[], key: string): number {
  return calls.filter((call) => call.key === key).length;
}

beforeEach(() => {
  identity.permissions = [
    "tickets.read.all",
    "tickets.update",
    "tickets.assign.self",
    "messages.internal",
  ];
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("TicketWorkspacePage", () => {
  it("shows the ticket, its details and the conversation with internal notes marked", async () => {
    const { api } = fakeApi(() => ticket());
    renderWorkspace(api);
    expect(await screen.findByTestId("ticket-reference")).toHaveProperty(
      "textContent",
      "ACME-000042",
    );
    expect(screen.getByRole("heading", { name: "Charger stopped working" })).toBeDefined();
    const details = screen.getByRole("complementary", { name: "Ticket details" });
    expect(within(details).getByTestId("assignee").textContent).toBe("Unassigned");
    const customer = await screen.findByTestId("customer-name");
    expect(customer.textContent).toBe("Cara Customer");

    const messages = await screen.findAllByTestId("message");
    expect(messages).toHaveLength(2);
    expect(messages[0].getAttribute("data-visibility")).toBe("public");
    expect(messages[1].getAttribute("data-visibility")).toBe("internal");
    expect(within(messages[1]).getByText("Internal note")).toBeDefined();
    expect(within(messages[1]).getByText("Sam Staff")).toBeDefined();
  });

  it("offers exactly the server's next statuses and sends the change with If-Match", async () => {
    let current = ticket();
    const { api, calls } = fakeApi(() => current, {
      [`POST /tickets/${ID}/status`]: (options) => {
        current = ticket({
          status: "resolved",
          version: 4,
          next_statuses: ["closed"],
          resolved_at: NOW,
        });
        expect(options.body).toEqual({ status: "resolved" });
        return current;
      },
    });
    renderWorkspace(api);
    const select = await screen.findByLabelText("Change status");
    const options = within(select)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(options).toEqual(["Choose…", "Pending", "Resolved"]);

    fireEvent.change(select, { target: { value: "resolved" } });
    expect(await screen.findByRole("status")).toHaveProperty("textContent", "Status changed.");
    const sent = calls.find((call) => call.key === `POST /tickets/${ID}/status`);
    expect(sent?.options.headers).toEqual({ "If-Match": '"3"' });
    await waitFor(() =>
      expect(
        within(screen.getByLabelText("Change status"))
          .getAllByRole("option")
          .map((option) => option.textContent),
      ).toEqual(["Choose…", "Closed"]),
    );
  });

  it("on a conflict shows the server's message and reloads the ticket", async () => {
    let current = ticket();
    const { api, calls } = fakeApi(() => current, {
      [`PATCH /tickets/${ID}`]: () => {
        current = ticket({ priority: "high", version: 4 }); // someone else changed it
        throw conflict("The ticket was changed by someone else. Reload it and try again.");
      },
    });
    renderWorkspace(api);
    const priority = await screen.findByLabelText("Priority");
    expect(count(calls, `GET /tickets/${ID}`)).toBe(1);
    fireEvent.change(priority, { target: { value: "critical" } });
    expect(
      await screen.findByText("The ticket was changed by someone else. Reload it and try again."),
    ).toBeDefined();
    await waitFor(() => expect(count(calls, `GET /tickets/${ID}`)).toBe(2));
    await waitFor(() =>
      expect((screen.getByLabelText("Priority") as HTMLSelectElement).value).toBe("high"),
    );
  });

  it("sends replies and internal notes with their visibility", async () => {
    const posted: FormData[] = [];
    const { api } = fakeApi(() => ticket(), {
      [`POST /tickets/${ID}/messages`]: (options) => {
        posted.push(options.body as FormData);
        return MESSAGES[0];
      },
    });
    renderWorkspace(api);
    const form = await screen.findByRole("form", { name: "Write a message" });
    fireEvent.change(within(form).getByLabelText("Reply to the customer"), {
      target: { value: "A replacement is on its way." },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Send reply" }));
    expect(await within(form).findByText("Reply sent.")).toBeDefined();

    fireEvent.click(within(form).getByRole("radio", { name: "Internal note" }));
    fireEvent.change(
      within(form).getByLabelText("Note for the team (not visible to the customer)"),
      { target: { value: "Shipped with the courier." } },
    );
    fireEvent.click(within(form).getByRole("button", { name: "Add note" }));
    expect(await within(form).findByText("Note added.")).toBeDefined();

    expect(posted.map((body) => [body.get("visibility"), body.get("body")])).toEqual([
      ["public", "A replacement is on its way."],
      ["internal", "Shipped with the courier."],
    ]);
  });

  it("does not send an empty message", async () => {
    const { api, calls } = fakeApi(() => ticket());
    renderWorkspace(api);
    const form = await screen.findByRole("form", { name: "Write a message" });
    fireEvent.click(within(form).getByRole("button", { name: "Send reply" }));
    expect(await within(form).findByText("Write a message.")).toBeDefined();
    expect(count(calls, `POST /tickets/${ID}/messages`)).toBe(0);
  });

  it("on a closed ticket allows notes only and no changes", async () => {
    const { api } = fakeApi(() =>
      ticket({ status: "closed", next_statuses: [], closed_at: NOW, resolved_at: NOW }),
    );
    renderWorkspace(api);
    const form = await screen.findByRole("form", { name: "Write a message" });
    expect(within(form).getByRole("radio", { name: "Reply" })).toHaveProperty("disabled", true);
    expect(
      within(form).getByRole("radio", { name: "Internal note" }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(within(form).getByRole("button", { name: "Add note" })).toBeDefined();
    expect(screen.queryByLabelText("Change status")).toBeNull();
    expect(screen.queryByRole("button", { name: "Assign to me" })).toBeNull();
    expect(screen.getByText(/Closed tickets cannot be changed/)).toBeDefined();
  });

  it("switches the composer to notes when the ticket is closed while the page is open", async () => {
    let current = ticket({ status: "resolved", next_statuses: ["closed"], resolved_at: NOW });
    const { api } = fakeApi(() => current, {
      [`POST /tickets/${ID}/status`]: () => {
        current = ticket({ status: "closed", next_statuses: [], version: 4, closed_at: NOW });
        return current;
      },
    });
    renderWorkspace(api);
    const form = await screen.findByRole("form", { name: "Write a message" });
    expect(within(form).getByRole("button", { name: "Send reply" })).toBeDefined();
    fireEvent.change(screen.getByLabelText("Change status"), { target: { value: "closed" } });
    expect(await within(form).findByRole("button", { name: "Add note" })).toBeDefined();
    expect(within(form).queryByRole("button", { name: "Send reply" })).toBeNull();
    expect(within(form).getByRole("radio", { name: "Reply" })).toHaveProperty("disabled", true);
  });

  it("lets an agent take an unassigned ticket, then release it", async () => {
    let current = ticket();
    const { api, calls } = fakeApi(() => current, {
      [`POST /tickets/${ID}/assign`]: (options) => {
        const body = options.body as { assignee_id: string | null };
        current = ticket({
          version: current.version + 1,
          assignee: body.assignee_id ? { id: "u-me", full_name: "Alex Agent" } : null,
        });
        return current;
      },
    });
    renderWorkspace(api);
    fireEvent.click(await screen.findByRole("button", { name: "Assign to me" }));
    await waitFor(() =>
      expect(screen.getByTestId("assignee").textContent).toBe("Alex Agent (you)"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Unassign" }));
    await waitFor(() => expect(screen.getByTestId("assignee").textContent).toBe("Unassigned"));
    const sent = calls.filter((call) => call.key === `POST /tickets/${ID}/assign`);
    expect(sent.map((call) => [call.options.body, call.options.headers])).toEqual([
      [{ assignee_id: "me" }, { "If-Match": '"3"' }],
      [{ assignee_id: null }, { "If-Match": '"4"' }],
    ]);
  });

  it("gives an agent no take button on a colleague's ticket", async () => {
    const { api } = fakeApi(() => ticket({ assignee: { id: "u-other", full_name: "Sam Staff" } }));
    renderWorkspace(api);
    await screen.findByTestId("ticket-reference");
    expect(screen.queryByRole("button", { name: "Assign to me" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Unassign" })).toBeNull();
  });

  it("shows the history in words", async () => {
    const { api } = fakeApi(() => ticket());
    renderWorkspace(api);
    fireEvent.click(await screen.findByRole("tab", { name: "History" }));
    const events = await screen.findAllByTestId("event");
    expect(events.map((item) => item.textContent)).toEqual([
      expect.stringContaining("Cara Customer created the ticket"),
      expect.stringContaining("Sam Staff changed the status from Open to In progress"),
    ]);
  });

  it("shows not found for a 404 and for an invalid id (without a request)", async () => {
    const { api } = fakeApi(() => {
      throw new ApiError({
        kind: "problem",
        status: 404,
        code: "not-found",
        title: "Not found",
        detail: null,
        requestId: null,
        retryAfterSeconds: null,
        fieldErrors: [],
      });
    });
    const { unmount } = renderWorkspace(api);
    expect(await screen.findByText("Ticket not found")).toBeDefined();
    unmount();

    const fresh = fakeApi(() => ticket());
    renderWorkspace(fresh.api, "not-a-uuid");
    expect(screen.getByText("Ticket not found")).toBeDefined();
    expect(fresh.calls).toHaveLength(0);
  });
});

// ------------------------------------------------------------------ P4-T3: assign others, escalate

const ADMIN = [
  "tickets.read.all",
  "tickets.update",
  "tickets.assign.self",
  "tickets.assign.any",
  "tickets.escalate",
  "messages.internal",
  "users.manage",
];
const AGENT_ESCALATES = [
  "tickets.read.all",
  "tickets.update",
  "tickets.assign.self",
  "tickets.escalate",
  "messages.internal",
];
const STAFF_IDS = {
  avery: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a61",
  sam: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a62",
};

function person(id: string, full_name: string, email: string, role = "agent") {
  return { id, full_name, email, role, status: "active", created_at: NOW };
}

const STAFF = [
  person("u-me", "Alex Agent", "alex@example.test", "admin"),
  person(STAFF_IDS.avery, "Avery Agent", "avery@example.test"),
  person(STAFF_IDS.sam, "Sam Staff", "sam@example.test"),
];

function staffPage(items = STAFF) {
  return () => ({ items, next_cursor: null });
}

function invalidAssignee() {
  return new ApiError({
    kind: "problem",
    status: 422,
    code: "validation",
    title: "Validation failed",
    detail: "The request is not valid.",
    requestId: "req-9",
    retryAfterSeconds: null,
    fieldErrors: [
      {
        loc: ["body", "assignee_id"],
        msg: "The assignee must be an active agent or admin.",
        type: "value_error",
      },
    ],
  });
}

async function openPicker() {
  fireEvent.click(await screen.findByRole("button", { name: "Assign to…" }));
  return screen.findByRole("dialog");
}

describe("TicketWorkspacePage: assigning others and escalating (P4-T3)", () => {
  it("lets an admin search the staff and assign the ticket to a colleague", async () => {
    identity.permissions = ADMIN;
    let current = ticket();
    const { api, calls } = fakeApi(() => current, {
      "GET /users": staffPage(),
      [`POST /tickets/${ID}/assign`]: () => {
        current = ticket({
          version: 4,
          assignee: { id: STAFF_IDS.avery, full_name: "Avery Agent" },
        });
        return current;
      },
    });
    renderWorkspace(api);
    const dialog = await openPicker();
    const list = await within(dialog).findByRole("list", { name: "Staff" });
    expect(
      within(list)
        .getAllByRole("button")
        .map((option) => option.textContent),
    ).toEqual([
      expect.stringContaining("Alex Agent (you)"),
      expect.stringContaining("Avery Agent"),
      expect.stringContaining("Sam Staff"),
    ]);
    // No "Unassigned" option while nobody is assigned.
    expect(within(list).queryByText("Unassigned")).toBeNull();

    fireEvent.change(within(dialog).getByLabelText("Search staff"), {
      target: { value: "AVERY@" },
    });
    const options = within(list).getAllByRole("button");
    expect(options).toHaveLength(1);
    fireEvent.click(options[0]);

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByTestId("assignee").textContent).toBe("Avery Agent");
    expect(screen.getByRole("status").textContent).toBe("Assignment changed.");
    const sent = calls.find((call) => call.key === `POST /tickets/${ID}/assign`);
    expect([sent?.options.body, sent?.options.headers]).toEqual([
      { assignee_id: STAFF_IDS.avery },
      { "If-Match": '"3"' },
    ]);
    const query = (api as unknown as { mock: { calls: [string][] } }).mock.calls
      .map(([path]) => path)
      .find((path) => path.startsWith("/users"));
    expect(query).toBe("/users?status=active&limit=100");
  });

  it("marks the current assignee, offers Unassigned and sends 'me' for the admin", async () => {
    identity.permissions = ADMIN;
    const assigned = { id: STAFF_IDS.sam, full_name: "Sam Staff" };
    const sent: unknown[] = [];
    const { api } = fakeApi(() => ticket({ assignee: assigned }), {
      "GET /users": staffPage(),
      [`POST /tickets/${ID}/assign`]: (options) => {
        sent.push(options.body);
        return ticket({ version: 4, assignee: { id: "u-me", full_name: "Alex Agent" } });
      },
    });
    renderWorkspace(api);
    const dialog = await openPicker();
    const list = await within(dialog).findByRole("list", { name: "Staff" });
    const options = within(list).getAllByRole("button");
    expect(options[0].textContent).toContain("Unassigned");
    const sam = options.find((option) => option.textContent?.includes("Sam Staff"));
    expect(sam?.getAttribute("aria-current")).toBe("true");
    expect(sam).toHaveProperty("disabled", true);
    fireEvent.click(options.find((option) => option.textContent?.includes("Alex Agent"))!);
    await waitFor(() => expect(sent).toEqual([{ assignee_id: "me" }]));
  });

  it("shows the picker's loading, error with retry, and no-match states", async () => {
    identity.permissions = ADMIN;
    let fail = true;
    const { api, calls } = fakeApi(() => ticket(), {
      "GET /users": () => {
        if (fail) throw new Error("network down");
        return staffPage()();
      },
    });
    renderWorkspace(api);
    const dialog = await openPicker();
    expect(within(dialog).getByText("Loading staff…")).toBeDefined();
    // A network failure is retried once (about a second) before the error shows.
    const error = await within(dialog).findByTestId("error-state", {}, { timeout: 4000 });
    expect(error.textContent).toContain("Could not load the staff list");
    fail = false;
    fireEvent.click(within(error).getByRole("button", { name: /Try again/ }));
    await within(dialog).findByRole("list", { name: "Staff" });
    fireEvent.change(within(dialog).getByLabelText("Search staff"), {
      target: { value: "nobody" },
    });
    expect(within(dialog).getByText("No staff match “nobody”.")).toBeDefined();
    expect(count(calls, "GET /users")).toBeGreaterThanOrEqual(2);
  });

  it("keeps the picker open with the server's reason when the colleague was disabled meanwhile", async () => {
    identity.permissions = ADMIN;
    const { api, calls } = fakeApi(() => ticket(), {
      "GET /users": staffPage(),
      [`POST /tickets/${ID}/assign`]: () => {
        throw invalidAssignee();
      },
    });
    renderWorkspace(api);
    const dialog = await openPicker();
    const list = await within(dialog).findByRole("list", { name: "Staff" });
    fireEvent.click(within(list).getByText("Sam Staff"));
    expect(
      await within(dialog).findByText(/The assignee must be an active agent or admin\./),
    ).toBeDefined();
    expect(screen.getByRole("dialog")).toBeDefined();
    // The list is reloaded, so the disabled colleague disappears from it.
    await waitFor(() => expect(count(calls, "GET /users")).toBe(2));
    expect(screen.getByTestId("assignee").textContent).toBe("Unassigned");
  });

  it("offers the picker to admins only, and never on a closed ticket", async () => {
    identity.permissions = [...AGENT_ESCALATES, "tickets.assign.any"]; // no users.manage
    const first = fakeApi(() => ticket());
    const view = renderWorkspace(first.api);
    await screen.findByTestId("ticket-reference");
    expect(screen.queryByRole("button", { name: "Assign to…" })).toBeNull();
    view.unmount();

    identity.permissions = ADMIN;
    const closed = fakeApi(() =>
      ticket({ status: "closed", next_statuses: [], can_escalate: false, closed_at: NOW }),
    );
    renderWorkspace(closed.api);
    await screen.findByTestId("ticket-reference");
    expect(screen.queryByRole("button", { name: "Assign to…" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Escalate" })).toBeNull();
    expect(count(closed.calls, "GET /users")).toBe(0);
  });

  it("escalates with a trimmed reason and If-Match, and needs a reason first", async () => {
    identity.permissions = AGENT_ESCALATES;
    let current = ticket();
    const { api, calls } = fakeApi(() => current, {
      [`POST /tickets/${ID}/escalate`]: () => {
        current = ticket({
          status: "escalated",
          escalated: true,
          can_escalate: false,
          next_statuses: ["in_progress", "resolved"],
          version: 4,
        });
        return current;
      },
    });
    renderWorkspace(api);
    fireEvent.click(await screen.findByRole("button", { name: "Escalate" }));
    const form = await screen.findByRole("form", { name: "Escalate ticket" });
    fireEvent.change(within(form).getByLabelText("Reason"), { target: { value: "   " } });
    fireEvent.click(within(form).getByRole("button", { name: "Escalate" }));
    expect(within(form).getByText("Give a reason for the escalation.")).toBeDefined();
    expect(count(calls, `POST /tickets/${ID}/escalate`)).toBe(0);

    fireEvent.change(within(form).getByLabelText("Reason"), {
      target: { value: "  Charged twice, needs finance  " },
    });
    expect(within(form).getByText("28 / 1,000")).toBeDefined();
    fireEvent.click(within(form).getByRole("button", { name: "Escalate" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByRole("status").textContent).toBe("Ticket escalated.");
    const sent = calls.find((call) => call.key === `POST /tickets/${ID}/escalate`);
    expect([sent?.options.body, sent?.options.headers]).toEqual([
      { reason: "Charged twice, needs finance" },
      { "If-Match": '"3"' },
    ]);
    // Escalated now: the server allows no second escalation, so the button is gone.
    expect(screen.queryByRole("button", { name: "Escalate" })).toBeNull();
    const details = screen.getByRole("complementary", { name: "Ticket details" });
    expect(within(details).getByText("Escalated")).toBeDefined();
  });

  it("refuses a reason over 1,000 characters without a request", async () => {
    identity.permissions = AGENT_ESCALATES;
    const { api, calls } = fakeApi(() => ticket());
    renderWorkspace(api);
    fireEvent.click(await screen.findByRole("button", { name: "Escalate" }));
    const form = await screen.findByRole("form", { name: "Escalate ticket" });
    fireEvent.change(within(form).getByLabelText("Reason"), {
      target: { value: "x".repeat(1001) },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Escalate" }));
    expect(within(form).getByText("Keep the reason to 1,000 characters or fewer.")).toBeDefined();
    expect(count(calls, `POST /tickets/${ID}/escalate`)).toBe(0);
  });

  it("offers Escalate only when the server allows it and the user may", async () => {
    identity.permissions = AGENT_ESCALATES;
    const first = fakeApi(() => ticket({ can_escalate: false }));
    const view = renderWorkspace(first.api);
    await screen.findByTestId("ticket-reference");
    expect(screen.queryByRole("button", { name: "Escalate" })).toBeNull();
    view.unmount();

    identity.permissions = AGENT_ESCALATES.filter((key) => key !== "tickets.escalate");
    const second = fakeApi(() => ticket());
    renderWorkspace(second.api);
    await screen.findByTestId("ticket-reference");
    expect(screen.queryByRole("button", { name: "Escalate" })).toBeNull();
  });

  it("shows that a ticket was escalated before", async () => {
    const { api } = fakeApi(() => ticket({ escalated: true }));
    renderWorkspace(api);
    const details = await screen.findByRole("complementary", { name: "Ticket details" });
    expect(within(details).getByText("Earlier")).toBeDefined();
  });
});

describe("TicketWorkspacePage: customer panel (P4-T3b)", () => {
  const OTHER = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a60";
  const RATED = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a61";

  it("shows contact details, ticket counts, past CSAT and the customer's other tickets", async () => {
    const { api, calls } = fakeApi(() => ticket(), {
      [`GET /customers/${CUSTOMER}`]: () =>
        profile({
          phone: "+44 20 7946 0000",
          external_ref: "CRM-881",
          tickets: { total: 3, open: 1, resolved: 2 },
          csat: {
            ratings: 2,
            satisfied: 1,
            average: 3.5,
            recent: [
              {
                ticket_id: RATED,
                reference: "ACME-000040",
                subject: "Late delivery",
                rating: 2,
                comment: "Took a week",
                created_at: NOW,
              },
            ],
          },
        }),
      "GET /tickets": () => ({
        items: [
          summary(ID, "ACME-000042", "Charger stopped working"),
          summary(OTHER, "ACME-000041", "Wrong colour sent"),
        ],
        next_cursor: null,
      }),
    });
    renderWorkspace(api);
    const panel = await screen.findByTestId("customer-panel");
    expect(within(panel).getByRole("heading", { name: "Customer" })).toBeDefined();
    expect((await within(panel).findByTestId("customer-name")).textContent).toBe("Cara Customer");
    expect(
      within(panel).getByRole("link", { name: "cara@example.test" }).getAttribute("href"),
    ).toBe("mailto:cara@example.test");
    expect(within(panel).getByRole("link", { name: "+44 20 7946 0000" }).getAttribute("href")).toBe(
      "tel:+44 20 7946 0000",
    );
    expect(within(panel).getByText("CRM-881")).toBeDefined();
    expect(within(panel).getByText(/portal account/).textContent).toContain("· portal account");

    const counts = within(panel).getByTestId("customer-ticket-counts");
    expect(counts.textContent).toBe("Tickets3Open1Resolved2");

    const csat = within(panel).getByTestId("customer-csat");
    expect(within(csat).getByText("50%")).toBeDefined();
    expect(within(csat).getByText("1 of 2 ratings at 4 or 5 · average 3.5 / 5")).toBeDefined();
    const rating = within(csat).getByRole("list", { name: "Recent ratings" });
    expect(within(rating).getByRole("link", { name: "ACME-000040" }).getAttribute("href")).toBe(
      `/app/tickets/${RATED}`,
    );
    expect(within(rating).getByText("Took a week")).toBeDefined();

    // The current ticket is left out of "Other tickets".
    const others = await within(panel).findByRole("list", { name: "Other tickets" });
    const links = within(others).getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Wrong colour sent", `/app/tickets/${OTHER}`],
    ]);
    const list = calls.find((call) => call.key === "GET /tickets");
    expect(list?.path).toBe(`/tickets?customer_id=${CUSTOMER}&limit=6`);
  });

  it("says when there are no ratings and no other tickets", async () => {
    const { api } = fakeApi(() => ticket());
    renderWorkspace(api);
    const panel = await screen.findByTestId("customer-panel");
    expect(await within(panel).findByText("No ratings yet.")).toBeDefined();
    expect(await within(panel).findByText("No other tickets.")).toBeDefined();
    expect(within(panel).getByText(/no phone/i)).toBeDefined();
  });

  it("says how many other tickets there are when it shows only the latest", async () => {
    const items = [summary(ID, "ACME-000042", "Charger stopped working")];
    for (let n = 0; n < 5; n += 1) {
      items.push(
        summary(`0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4b0${n}`, `ACME-00003${n}`, `Older ${n}`),
      );
    }
    const { api } = fakeApi(() => ticket(), {
      [`GET /customers/${CUSTOMER}`]: () =>
        profile({ tickets: { total: 9, open: 2, resolved: 7 } }),
      "GET /tickets": () => ({ items, next_cursor: "next" }),
    });
    renderWorkspace(api);
    const panel = await screen.findByTestId("customer-panel");
    const others = await within(panel).findByRole("list", { name: "Other tickets" });
    expect(within(others).getAllByRole("link")).toHaveLength(5);
    expect(within(panel).getByText("Latest 5 of 8 other tickets.")).toBeDefined();
  });

  it("shows an error with retry when the customer cannot be loaded, and keeps the ticket usable", async () => {
    let fail = true;
    const { api, calls } = fakeApi(() => ticket(), {
      [`GET /customers/${CUSTOMER}`]: () => {
        if (fail) throw new Error("network down");
        return profile();
      },
    });
    renderWorkspace(api);
    const panel = await screen.findByTestId("customer-panel");
    const error = await within(panel).findByTestId("error-state", {}, { timeout: 4000 });
    expect(within(error).getByText("Could not load the customer")).toBeDefined();
    // The rest of the workspace still works.
    expect(await screen.findAllByTestId("message")).toHaveLength(2);
    fail = false;
    fireEvent.click(within(error).getByRole("button", { name: /try again/i }));
    expect((await within(panel).findByTestId("customer-name")).textContent).toBe("Cara Customer");
    expect(count(calls, `GET /customers/${CUSTOMER}`)).toBeGreaterThanOrEqual(2);
  });

  it("shows an error with retry when the customer's tickets cannot be loaded", async () => {
    const { api } = fakeApi(() => ticket(), {
      "GET /tickets": () => {
        throw new Error("network down");
      },
    });
    renderWorkspace(api);
    const panel = await screen.findByTestId("customer-panel");
    const error = await within(panel).findByTestId("error-state", {}, { timeout: 4000 });
    expect(within(error).getByText("Could not load the customer's tickets")).toBeDefined();
    expect(within(panel).getByTestId("customer-csat")).toBeDefined();
  });
});
