import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/app/tickets/x",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u-me", full_name: "Alex Agent", role: "agent" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: ["tickets.read.all", "tickets.update", "ai.suggest_reply", "kb.read"],
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";
import type { ReplySuggestion } from "@/lib/api/types";
import { draftForReply, draftParts, insertDraft } from "@/lib/workspace/assistant";

import { SuggestReply } from "./reply-assistant";

const TICKET = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const SUGGESTION = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a77";
const ARTICLE = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a88";

function suggestion(overrides: Partial<ReplySuggestion> = {}): ReplySuggestion {
  return {
    id: SUGGESTION,
    ticket_id: TICKET,
    outcome: "answered",
    draft: "Card refunds take 5 to 10 working days [1]. Thanks for waiting!",
    message: "Review the draft and its sources before sending.",
    sources: [
      {
        number: 1,
        article_id: ARTICLE,
        title: "Refund policy",
        heading_path: "Refund timing",
        snippet: "Card refunds appear within 5 to 10 working days.",
        similarity: 0.71,
      },
    ],
    validation: { ok: true, cited: [1], invalid_citations: [], uncited_claims: [] },
    model: "qwen2.5:7b",
    prompt_version: "reply-v1",
    status: "generated",
    sent_message_id: null,
    latency_ms: 4200,
    created_at: "2026-12-07T10:00:00Z",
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

const SUGGEST = `POST /tickets/${TICKET}/reply-suggestions`;
const DECIDE = `POST /reply-suggestions/${SUGGESTION}/decision`;

afterEach(() => vi.restoreAllMocks());

describe("SuggestReply", () => {
  it("shows the draft with its sources and hands it to the composer", async () => {
    const { api } = fakeApi({ [SUGGEST]: () => suggestion() });
    const onUse = vi.fn();
    render(
      <DataProvider api={api}>
        <SuggestReply ticketId={TICKET} disabled={false} onUse={onUse} />
      </DataProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: /Suggest reply/ }));
    const draft = await screen.findByTestId("suggestion-draft");
    expect(draft.querySelector("sup")?.textContent).toBe("[1]");
    const sources = screen.getByTestId("suggestion-sources");
    expect(sources.textContent).toContain("Refund policy");
    expect(sources.querySelector("a")?.getAttribute("href")).toBe(`/app/kb/${ARTICLE}`);
    fireEvent.click(screen.getByRole("button", { name: "Use draft" }));
    expect(onUse).toHaveBeenCalledWith(expect.objectContaining({ id: SUGGESTION }));
    await waitFor(() => expect(screen.queryByTestId("reply-suggestion")).toBeNull());
  });

  it("lists flagged sentences and records a discard", async () => {
    const { api, calls } = fakeApi({
      [SUGGEST]: () =>
        suggestion({
          message: "Check the flagged sentences before sending.",
          validation: {
            ok: false,
            cited: [],
            invalid_citations: [4],
            uncited_claims: ["Refunds take 3 days."],
          },
        }),
      [DECIDE]: () => suggestion({ status: "discarded" }),
    });
    render(
      <DataProvider api={api}>
        <SuggestReply ticketId={TICKET} disabled={false} onUse={vi.fn()} />
      </DataProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: /Suggest reply/ }));
    expect((await screen.findByTestId("uncited-claims")).textContent).toContain(
      "Refunds take 3 days.",
    );
    expect(screen.getByText(/Cites source \[4\], which does not exist/)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(screen.queryByTestId("reply-suggestion")).toBeNull());
    expect(calls.find((c) => c.key === DECIDE)?.options.body).toEqual({ status: "discarded" });
  });

  it("offers passages, not a draft, when there is not enough information or no model", async () => {
    for (const outcome of ["insufficient_context", "llm_unavailable"] as const) {
      const { api } = fakeApi({
        [SUGGEST]: () =>
          suggestion({ outcome, draft: null, validation: null, message: `${outcome} message` }),
      });
      const { unmount } = render(
        <DataProvider api={api}>
          <SuggestReply ticketId={TICKET} disabled={false} onUse={vi.fn()} />
        </DataProvider>,
      );
      fireEvent.click(screen.getByRole("button", { name: /Suggest reply/ }));
      expect((await screen.findByTestId("suggestion-message")).textContent).toBe(
        `${outcome} message`,
      );
      expect(screen.queryByRole("button", { name: "Use draft" })).toBeNull();
      expect(screen.getByTestId("suggestion-sources").textContent).toContain("Card refunds");
      unmount();
    }
  });
});

describe("assistant helpers", () => {
  it("removes source markers before the draft goes to the customer", () => {
    expect(draftForReply("Refunds take 5 days [1]. Returns are free [2, 3] .")).toBe(
      "Refunds take 5 days. Returns are free.",
    );
    expect(insertDraft("", "Hi [1].")).toBe("Hi.");
    expect(insertDraft("Hello,  ", "Hi [1].")).toBe("Hello,\n\nHi.");
  });

  it("splits a draft into text and citations", () => {
    expect(draftParts("A [1]. B [2, 3].")).toEqual([
      { text: "A " },
      { text: "[1]", sources: [1] },
      { text: ". B " },
      { text: "[2, 3]", sources: [2, 3] },
      { text: "." },
    ]);
  });
});
