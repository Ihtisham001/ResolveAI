import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/app/tickets/x",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u-me", full_name: "Alex Agent", role: "agent" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: ["tickets.read.all", "tickets.update", "ai.view"],
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type {
  LinkedTicket,
  SimilarTicket,
  SimilarTickets,
  StaffTicket,
  TicketLink,
} from "@/lib/api/types";

import { SimilarPanel } from "./similar-panel";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const OTHER = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a70";
const THIRD = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a71";
const NOW = "2026-12-06T10:00:00Z";
const AGENT = ["tickets.read.all", "tickets.update", "ai.view"];

const TICKET = {
  id: ID,
  reference: "ACME-000042",
  subject: "Charged twice",
  status: "open",
  version: 1,
} as StaffTicket;

function other(id: string, overrides: Partial<LinkedTicket> = {}): LinkedTicket {
  return {
    id,
    reference: id === OTHER ? "ACME-000007" : "ACME-000008",
    subject: "Double payment on my card",
    status: "resolved",
    priority: "medium",
    category: { id: "c1", key: "payment_issues", name: "Payment Issues" },
    created_at: NOW,
    resolved_at: NOW,
    latest_agent_reply: "We refunded the second charge.",
    ...overrides,
  };
}

function item(id: string, similarity: number, overrides: Partial<SimilarTicket> = {}) {
  return { ticket: other(id), similarity, possible_duplicate: false, links: [], ...overrides };
}

function similar(overrides: Partial<SimilarTickets> = {}): SimilarTickets {
  return {
    ticket_id: ID,
    state: "ready",
    model: { name: "all-minilm-l6-v2-onnx", version: "emb-v1" },
    duplicate_threshold: 0.95,
    suggestions_enabled: true,
    window_days: 365,
    items: [item(OTHER, 0.97, { possible_duplicate: true }), item(THIRD, 0.71)],
    ...overrides,
  };
}

function link(overrides: Partial<TicketLink> = {}): TicketLink {
  return {
    id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a90",
    ticket: other(OTHER),
    link_type: "duplicate",
    status: "confirmed",
    origin: "suggestion",
    similarity: 0.97,
    decided_by: { id: "u-me", full_name: "Alex Agent" },
    decided_at: NOW,
    ...overrides,
  };
}

function fakeApi(routes: Record<string, (options: ApiRequestOptions) => unknown>) {
  const calls: { key: string; options: ApiRequestOptions }[] = [];
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path}`;
    calls.push({ key, options });
    const handler = routes[key];
    if (!handler) throw new Error(`unexpected call ${key}`);
    return handler(options);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function renderPanel(api: ApiFetch, permissions = AGENT) {
  return render(
    <DataProvider api={api}>
      <SimilarPanel ticket={TICKET} permissions={permissions} />
    </DataProvider>,
  );
}

const GET = `GET /tickets/${ID}/similar`;
const LINKS = `GET /tickets/${ID}/links`;
const noLinks = () => ({ ticket_id: ID, items: [] });

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SimilarPanel", () => {
  it("lists similar tickets with status, similarity, reply and the duplicate hint", async () => {
    const { api } = fakeApi({ [GET]: () => similar(), [LINKS]: noLinks });
    renderPanel(api);

    const items = await screen.findAllByTestId("similar-item");
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain("ACME-000007");
    expect(items[0].textContent).toContain("97%");
    expect(items[0].textContent).toContain("Resolved");
    expect(items[0].textContent).toContain("We refunded the second charge.");
    expect(within(items[0]).getByTestId("possible-duplicate")).toBeDefined();
    expect(within(items[1]).queryByTestId("possible-duplicate")).toBeNull();
    expect(within(items[1]).queryByRole("button", { name: "Not a duplicate" })).toBeNull();
    const caption = screen.getByTestId("similar-caption").textContent;
    expect(caption).toContain("from 95%, your organisation's setting");
    expect(caption).toContain("not proof of a duplicate");
  });

  it("links a duplicate only after confirmation", async () => {
    const { api, calls } = fakeApi({
      [GET]: () => similar(),
      [LINKS]: noLinks,
      [`POST /tickets/${ID}/links`]: () => link(),
      [`GET /tickets/${OTHER}/similar`]: () => similar(),
    });
    renderPanel(api);
    const [first] = await screen.findAllByTestId("similar-item");

    fireEvent.click(within(first).getByRole("button", { name: "Mark as duplicate" }));
    expect(await screen.findByText(/nothing is closed, merged or deleted/)).toBeDefined();
    expect(calls.some((c) => c.key === `POST /tickets/${ID}/links`)).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Link as duplicate" }));

    await waitFor(() =>
      expect(calls.find((c) => c.key === `POST /tickets/${ID}/links`)?.options.body).toEqual({
        target_ticket_id: OTHER,
        link_type: "duplicate",
        origin: "suggestion",
      }),
    );
  });

  it("rejects a hint with Not a duplicate", async () => {
    const { api, calls } = fakeApi({
      [GET]: () => similar(),
      [LINKS]: noLinks,
      [`POST /tickets/${ID}/links/reject`]: () => link({ status: "rejected" }),
    });
    renderPanel(api);
    const [first] = await screen.findAllByTestId("similar-item");
    fireEvent.click(within(first).getByRole("button", { name: "Not a duplicate" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === `POST /tickets/${ID}/links/reject`)?.options.body).toEqual(
        { target_ticket_id: OTHER, link_type: "duplicate" },
      ),
    );
  });

  it("shows linked tickets with Unlink, and decided pairs without a hint", async () => {
    const decided = similar({
      items: [
        item(OTHER, 0.97, {
          links: [
            {
              id: "l1",
              link_type: "duplicate",
              status: "confirmed",
              decided_by: null,
              decided_at: NOW,
            },
          ],
        }),
      ],
    });
    const { api } = fakeApi({
      [GET]: () => decided,
      [LINKS]: () => ({ ticket_id: ID, items: [link()] }),
    });
    renderPanel(api);
    const [first] = await screen.findAllByTestId("similar-item");
    expect(first.textContent).toContain("Linked as duplicate");
    expect(within(first).getByRole("button", { name: "Unlink" })).toBeDefined();
    const linked = await screen.findByTestId("linked-tickets");
    expect(linked.textContent).toContain("Duplicate, linked by Alex Agent");
  });

  it("is read-only without tickets.update", async () => {
    const { api } = fakeApi({ [GET]: () => similar(), [LINKS]: noLinks });
    renderPanel(api, ["tickets.read.all", "ai.view"]);
    await screen.findAllByTestId("similar-item");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says when the ticket is not embedded yet, there is no model, or nothing is similar", async () => {
    for (const [state, testId] of [
      ["pending", "similar-pending"],
      ["unavailable", "similar-unavailable"],
      ["ready", "similar-empty"],
    ] as const) {
      const { api } = fakeApi({ [GET]: () => similar({ state, items: [] }), [LINKS]: noLinks });
      const { unmount } = renderPanel(api);
      expect(await screen.findByTestId(testId)).toBeDefined();
      unmount();
    }
  });

  it("shows an error with a retry when the list cannot be loaded", async () => {
    const { api } = fakeApi({
      [GET]: () => {
        throw new ApiError({
          kind: "problem",
          status: 403,
          code: "forbidden",
          title: "Forbidden",
          detail: "You do not have permission to do this.",
          requestId: "req-9",
          retryAfterSeconds: null,
          fieldErrors: [],
        });
      },
      [LINKS]: noLinks,
    });
    renderPanel(api);
    expect((await screen.findByTestId("error-state")).textContent).toContain(
      "Could not load similar tickets",
    );
  });
});
