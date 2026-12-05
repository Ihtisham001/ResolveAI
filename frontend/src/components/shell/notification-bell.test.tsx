import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/app",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u-me", full_name: "Avery Agent", role: "agent" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: ["tickets.read.all"],
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";
import type { NotificationOut } from "@/lib/api/types";

import { NotificationBell } from "./notification-bell";

const TICKET = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const OTHER_TICKET = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c";
const N1 = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a71";
const N2 = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a72";

function notification(overrides: Partial<NotificationOut>): NotificationOut {
  return {
    id: N1,
    type: "ticket_assigned",
    ticket_id: TICKET,
    reference: "ACME-000042",
    actor: { id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a01", full_name: "Alex Admin" },
    read_at: null,
    created_at: new Date().toISOString(),
    ...overrides,
  };
}

type Handler = (options: ApiRequestOptions) => unknown;

function fakeApi(
  state: { unread: number; items: NotificationOut[] },
  extra: Record<string, Handler> = {},
) {
  const calls: { key: string; options: ApiRequestOptions }[] = [];
  const routes: Record<string, Handler> = {
    "GET /notifications/unread-count": () => ({ unread: state.unread }),
    "GET /notifications": () => ({ items: state.items, next_cursor: null }),
    "POST /notifications/read": (options) => {
      const body = options.body as { ids?: string[]; all?: boolean };
      state.items = state.items.map((item) =>
        body.all || body.ids?.includes(item.id)
          ? { ...item, read_at: new Date().toISOString() }
          : item,
      );
      state.unread = state.items.filter((item) => item.read_at === null).length;
      return { unread: state.unread };
    },
    ...extra,
  };
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path.split("?")[0]}`;
    calls.push({ key, options });
    const handler = routes[key];
    if (!handler) throw new Error(`unexpected call ${key}`);
    return handler(options);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function renderBell(api: ApiFetch) {
  return render(
    <DataProvider api={api}>
      <NotificationBell />
    </DataProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("NotificationBell (P4-T4)", () => {
  it("shows the unread count on the bell, and none at zero", async () => {
    const { api } = fakeApi({ unread: 3, items: [] });
    const { unmount } = renderBell(api);
    expect(await screen.findByRole("button", { name: "Notifications, 3 unread" })).toBeDefined();
    expect(screen.getByTestId("unread-badge").textContent).toBe("3");
    unmount();

    const quiet = fakeApi({ unread: 0, items: [] });
    renderBell(quiet.api);
    await waitFor(() => expect(quiet.calls.length).toBeGreaterThan(0));
    expect(await screen.findByRole("button", { name: "Notifications" })).toBeDefined();
    expect(screen.queryByTestId("unread-badge")).toBeNull();
  });

  it("lists notifications in words; opening an unread one marks it read and links to its ticket", async () => {
    const state = {
      unread: 1,
      items: [
        notification({
          id: N1,
          type: "customer_replied",
          actor: { id: "c", full_name: "Casey Customer" },
        }),
        notification({
          id: N2,
          ticket_id: OTHER_TICKET,
          reference: "ACME-000041",
          read_at: "2026-12-05T08:00:00Z",
        }),
      ],
    };
    const { api, calls } = fakeApi(state);
    renderBell(api);
    fireEvent.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
    const list = await screen.findByRole("list", { name: "Notifications" });
    const items = within(list).getAllByTestId("notification");
    expect(items.map((item) => [item.textContent, item.getAttribute("href")])).toEqual([
      [
        expect.stringContaining("Unread: Casey Customer replied on ACME-000042"),
        `/app/tickets/${TICKET}`,
      ],
      [
        expect.stringContaining("Alex Admin assigned you ACME-000041"),
        `/app/tickets/${OTHER_TICKET}`,
      ],
    ]);
    expect(items[0].getAttribute("data-unread")).toBe("true");
    expect(items[1].getAttribute("data-unread")).toBeNull();
    expect(items[0].textContent).toContain("just now");

    fireEvent.click(items[0]);
    await waitFor(() =>
      expect(calls.filter((call) => call.key === "POST /notifications/read")).toHaveLength(1),
    );
    expect(calls.find((call) => call.key === "POST /notifications/read")?.options.body).toEqual({
      ids: [N1],
    });
    expect(await screen.findByRole("button", { name: "Notifications" })).toBeDefined();
  });

  it("opening a read notification sends nothing", async () => {
    const { api, calls } = fakeApi({
      unread: 0,
      items: [notification({ read_at: "2026-12-05T08:00:00Z" })],
    });
    renderBell(api);
    fireEvent.click(await screen.findByRole("button", { name: "Notifications" }));
    fireEvent.click(await screen.findByTestId("notification"));
    await waitFor(() => expect(screen.queryByTestId("notification")).toBeNull());
    expect(calls.some((call) => call.key === "POST /notifications/read")).toBe(false);
  });

  it("marks all read", async () => {
    const state = {
      unread: 2,
      items: [notification({ id: N1 }), notification({ id: N2, ticket_id: OTHER_TICKET })],
    };
    const { api, calls } = fakeApi(state);
    renderBell(api);
    fireEvent.click(await screen.findByRole("button", { name: "Notifications, 2 unread" }));
    await screen.findAllByTestId("notification");
    fireEvent.click(screen.getByRole("button", { name: /mark all read/i }));
    await waitFor(() => expect(screen.queryByTestId("unread-badge")).toBeNull());
    expect(calls.find((call) => call.key === "POST /notifications/read")?.options.body).toEqual({
      all: true,
    });
    await waitFor(() =>
      expect(
        screen.getAllByTestId("notification").every((item) => !item.hasAttribute("data-unread")),
      ).toBe(true),
    );
    expect(
      (screen.getByRole("button", { name: /mark all read/i }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("says when there are none, and shows an error with retry when the list fails", async () => {
    const empty = fakeApi({ unread: 0, items: [] });
    const { unmount } = renderBell(empty.api);
    fireEvent.click(await screen.findByRole("button", { name: "Notifications" }));
    expect(await screen.findByText(/No notifications yet/)).toBeDefined();
    unmount();

    let fail = true;
    const failing = fakeApi(
      { unread: 0, items: [] },
      {
        "GET /notifications": () => {
          if (fail) throw new Error("network down");
          return { items: [notification({})], next_cursor: null };
        },
      },
    );
    renderBell(failing.api);
    fireEvent.click(await screen.findByRole("button", { name: "Notifications" }));
    const error = await screen.findByTestId("error-state", {}, { timeout: 4000 });
    expect(within(error).getByText("Could not load notifications")).toBeDefined();
    fail = false;
    fireEvent.click(within(error).getByRole("button", { name: /try again/i }));
    expect(await screen.findByTestId("notification")).toBeDefined();
  });
});
