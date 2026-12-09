import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({
  search: "",
  push: vi.fn(),
  replace: vi.fn(),
}));
const identity = vi.hoisted(() => ({ permissions: ["tickets.read.all"] as string[] }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/app/inbox",
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u1", full_name: "Alex Agent", role: "agent" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: identity.permissions,
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import { ApiError, type ApiFetch } from "@/lib/api/client";
import type { StaffTicketSummary } from "@/lib/api/types";
import { STATUSES } from "@/lib/inbox/query";

import { InboxPage } from "./inbox-page";

const CATEGORY = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a51";
const STAFF = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a52";
const NOW = "2026-12-04T10:00:00Z";

function ticket(overrides: Partial<StaffTicketSummary> = {}): StaffTicketSummary {
  return {
    id: "t1",
    reference: "ACME-000042",
    subject: "Charger stopped working",
    status: "open",
    priority: "high",
    category: { id: CATEGORY, key: "billing", name: "Billing" },
    assignee: { id: "u1", full_name: "Alex Agent" },
    customer: { id: "c1", full_name: "Cara Customer", email: "cara@example.test" },
    escalated: false,
    version: 1,
    created_at: NOW,
    updated_at: NOW,
    sla: null,
    ...overrides,
  };
}

interface Routes {
  tickets?: (path: string) => unknown;
  users?: (path: string) => unknown;
}

function fakeApi(routes: Routes = {}) {
  const paths: string[] = [];
  const api = vi.fn(async (path: string) => {
    paths.push(path);
    if (path.startsWith("/tickets?")) {
      return routes.tickets ? routes.tickets(path) : { items: [ticket()], next_cursor: null };
    }
    if (path === "/ticket-categories") {
      return [
        { id: CATEGORY, key: "billing", name: "Billing", is_active: true },
        { id: "c-old", key: "old", name: "Legacy", is_active: false },
      ];
    }
    if (path.startsWith("/users?")) {
      if (!routes.users) throw new Error("agents never call /users");
      return routes.users(path);
    }
    throw new Error(`unexpected call ${path}`);
  });
  return { api: api as unknown as ApiFetch, paths };
}

function ticketRequests(paths: string[]): URLSearchParams[] {
  return paths
    .filter((path) => path.startsWith("/tickets?"))
    .map((path) => new URLSearchParams(path.slice("/tickets?".length)));
}

function renderInbox(api: ApiFetch) {
  return render(
    <DataProvider api={api}>
      <InboxPage />
    </DataProvider>,
  );
}

function lastUrl(mock: typeof nav.push): URLSearchParams {
  const url = mock.mock.calls.at(-1)?.[0] as string;
  expect(url.startsWith("/app/inbox?")).toBe(true);
  return new URLSearchParams(url.split("?")[1]);
}

beforeEach(() => {
  nav.search = "";
  nav.push.mockReset();
  nav.replace.mockReset();
  identity.permissions = ["tickets.read.all"];
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("InboxPage", () => {
  it("opens on Mine: my tickets that are not closed, next SLA due first", async () => {
    const { api, paths } = fakeApi();
    renderInbox(api);
    const row = await screen.findByTestId("inbox-row");
    expect(row.textContent).toContain("ACME-000042");
    expect(row.textContent).toContain("Charger stopped working");
    expect(row.textContent).toContain("Cara Customer");
    expect(within(row).getByText("Open")).toBeDefined();
    expect(within(row).getByText("High")).toBeDefined();
    expect(screen.getByRole("link", { name: "Mine" }).getAttribute("aria-current")).toBe("page");

    const [request] = ticketRequests(paths);
    expect(request.get("assignee_id")).toBe("me");
    expect(request.getAll("status")).toEqual(STATUSES.filter((status) => status !== "closed"));
    expect(request.get("sort")).toBe("sla_due");
    // Mine fixes the assignee, so no assignee filter is offered.
    expect(screen.queryByLabelText("Assignee")).toBeNull();
  });

  it("links each view, resetting the filters", async () => {
    nav.search = "view=all&priority=high&q=charger";
    const { api } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    expect(screen.getByRole("link", { name: "Unassigned" }).getAttribute("href")).toBe(
      "/app/inbox?view=unassigned",
    );
    expect(screen.getByRole("link", { name: "Escalated" }).getAttribute("href")).toBe(
      "/app/inbox?view=escalated",
    );
    expect(screen.getByRole("link", { name: "All" }).getAttribute("aria-current")).toBe("page");
  });

  it("Escalated asks for escalated tickets only and offers no status filter", async () => {
    nav.search = "view=escalated&status=open";
    const { api, paths } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    expect(ticketRequests(paths)[0].getAll("status")).toEqual(["escalated"]);
    expect(screen.queryByRole("group", { name: "Status" })).toBeNull();
  });

  it("turns filter clicks into URL changes (the URL is the inbox state)", async () => {
    nav.search = "view=all";
    const { api } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");

    fireEvent.click(within(screen.getByRole("group", { name: "Priority" })).getByText("Critical"));
    expect(lastUrl(nav.push).getAll("priority")).toEqual(["critical"]);

    fireEvent.click(within(screen.getByRole("group", { name: "Status" })).getByText("Pending"));
    expect(lastUrl(nav.push).getAll("status")).toEqual(["pending"]);

    fireEvent.change(screen.getByLabelText("Category"), { target: { value: CATEGORY } });
    expect(lastUrl(nav.push).get("category")).toBe(CATEGORY);

    fireEvent.change(screen.getByLabelText("Assignee"), { target: { value: "none" } });
    expect(lastUrl(nav.push).get("assignee")).toBe("none");

    fireEvent.change(screen.getByLabelText("Sort"), { target: { value: "-updated_at" } });
    expect(lastUrl(nav.push).get("sort")).toBe("-updated_at");

    fireEvent.change(screen.getByLabelText("Created from"), { target: { value: "2026-12-01" } });
    expect(lastUrl(nav.push).get("created_from")).toBe("2026-12-01");
  });

  it("sends the URL's filters to the API", async () => {
    nav.search = `view=all&status=pending&priority=critical&category=${CATEGORY}&assignee=none&sort=-updated_at`;
    const { api, paths } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    const [request] = ticketRequests(paths);
    expect(request.getAll("status")).toEqual(["pending"]);
    expect(request.getAll("priority")).toEqual(["critical"]);
    expect(request.get("category_id")).toBe(CATEGORY);
    expect(request.get("assignee_id")).toBe("none");
    expect(request.get("sort")).toBe("-updated_at");
    expect(
      within(screen.getByRole("group", { name: "Priority" }))
        .getByText("Critical")
        .getAttribute("aria-pressed"),
    ).toBe("true");
  });

  it("debounces the search into the URL without a history entry", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { api } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    fireEvent.change(screen.getByLabelText("Search tickets"), { target: { value: "refund" } });
    expect(nav.replace).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(350);
    });
    expect(lastUrl(nav.replace).get("q")).toBe("refund");
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("shows a reversed date range as a problem and does not send it", async () => {
    nav.search = "view=all&created_from=2026-12-03&created_to=2026-12-01";
    const { api, paths } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    expect(screen.getByText("The end date is before the start date.")).toBeDefined();
    expect(ticketRequests(paths)[0].has("created_from")).toBe(false);
  });

  it("marks inactive categories", async () => {
    nav.search = "view=all";
    const { api } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    await waitFor(() =>
      expect(
        within(screen.getByLabelText("Category")).getByText("Legacy (inactive)"),
      ).toBeDefined(),
    );
  });

  it("agents filter by Anyone, Me or Unassigned and never call /users", async () => {
    nav.search = "view=all";
    const { api, paths } = fakeApi();
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    const options = within(screen.getByLabelText("Assignee"))
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(options).toEqual(["Anyone", "Me", "Unassigned"]);
    expect(paths.some((path) => path.startsWith("/users"))).toBe(false);
  });

  it("admins can also filter by a named staff member (D-P4T1-2)", async () => {
    identity.permissions = ["tickets.read.all", "users.manage"];
    nav.search = "view=all";
    const { api, paths } = fakeApi({
      users: () => ({ items: [{ id: STAFF, full_name: "Sam Staff" }], next_cursor: null }),
    });
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    await waitFor(() =>
      expect(within(screen.getByLabelText("Assignee")).getByText("Sam Staff")).toBeDefined(),
    );
    expect(paths).toContain("/users?status=active&limit=100");
  });

  it("shows the view's empty state, and a filtered-empty state with Clear filters", async () => {
    const { api } = fakeApi({ tickets: () => ({ items: [], next_cursor: null }) });
    const { unmount } = renderInbox(api);
    expect(await screen.findByText("Nothing assigned to you")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
    unmount();

    nav.search = "view=mine&priority=low&sort=created_at";
    renderInbox(api);
    expect(await screen.findByText("No tickets match your filters")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    // Clearing keeps the view and the sort.
    expect(lastUrl(nav.push).toString()).toBe("view=mine&sort=created_at");
  });

  it("shows an error with the request ID and retries", async () => {
    let fail = true;
    const { api } = fakeApi({
      tickets: () => {
        if (fail) {
          throw new ApiError({
            kind: "problem",
            status: 400,
            code: null,
            title: "Bad request",
            detail: "Invalid cursor.",
            requestId: "req-7",
            retryAfterSeconds: null,
            fieldErrors: [],
          });
        }
        return { items: [ticket()], next_cursor: null };
      },
    });
    renderInbox(api);
    const error = await screen.findByTestId("error-state");
    expect(error.textContent).toContain("Could not load the tickets");
    expect(error.textContent).toContain("req-7");
    fail = false;
    fireEvent.click(within(error).getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("inbox-row")).toBeDefined();
  });

  it("loads more with the cursor", async () => {
    const { api, paths } = fakeApi({
      tickets: (path) =>
        path.includes("cursor=")
          ? { items: [ticket({ id: "t2", reference: "ACME-000043" })], next_cursor: null }
          : { items: [ticket()], next_cursor: "page-2" },
    });
    renderInbox(api);
    await screen.findByTestId("inbox-row");
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(screen.getAllByTestId("inbox-row")).toHaveLength(2));
    expect(ticketRequests(paths).at(-1)?.get("cursor")).toBe("page-2");
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("shows unassigned tickets, missing categories and escalation", async () => {
    nav.search = "view=all";
    const { api } = fakeApi({
      tickets: () => ({
        items: [
          ticket({
            assignee: null,
            category: null,
            status: "escalated",
            priority: "critical",
            customer: { id: "c2", full_name: null, email: "anon@example.test" },
          }),
        ],
        next_cursor: null,
      }),
    });
    renderInbox(api);
    const row = await screen.findByTestId("inbox-row");
    expect(within(row).getByText("Unassigned")).toBeDefined();
    expect(within(row).getByText("None")).toBeDefined();
    expect(within(row).getByText("Escalated")).toBeDefined();
    expect(within(row).getByText("Critical")).toBeDefined();
    expect(row.textContent).toContain("anon@example.test");
  });
});
