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
    permissions: ["tickets.read.all", "tickets.update", "ai.view"],
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type {
  AiAnalysis,
  PriorityRecommendation,
  StaffTicket,
  TicketAiAnalyses,
} from "@/lib/api/types";

import { AiPanel } from "./ai-panel";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const ANALYSIS = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a60";
const REFUNDS = { id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a61", key: "refunds", name: "Refunds" };
const NOW = "2026-12-06T10:00:00Z";
const AGENT = ["tickets.read.all", "tickets.update", "ai.view"];

function ticket(overrides: Partial<StaffTicket> = {}): StaffTicket {
  return {
    id: ID,
    reference: "ACME-000042",
    subject: "Refund please",
    status: "open",
    priority: "medium",
    category: null,
    assignee: null,
    customer: { id: "c1", full_name: "Cara Customer", email: "cara@example.test" },
    escalated: false,
    version: 1,
    created_at: NOW,
    updated_at: NOW,
    description: "I want my money back.",
    priority_source: "default",
    category_source: null,
    source: "portal",
    reopen_count: 0,
    first_response_at: null,
    first_resolved_at: null,
    resolved_at: null,
    closed_at: null,
    next_statuses: ["in_progress"],
    can_escalate: true,
    sla: null,
    ...overrides,
  };
}

function analysis(overrides: Partial<AiAnalysis> = {}): AiAnalysis {
  return {
    id: ANALYSIS,
    status: "success",
    reason: "created",
    category: {
      label: "refund_requests",
      confidence: 0.84,
      needs_review: false,
      review_threshold: 0.6,
      category: REFUNDS,
      top_k: [
        { label: "refund_requests", probability: 0.84, category: REFUNDS },
        { label: "payment_issues", probability: 0.1, category: null },
      ],
    },
    sentiment: { label: "negative", score: -0.42, confidence: 0.7 },
    models: {
      classification: { name: "clf", version: "clf-v1" },
      sentiment: { name: "sent", version: "sent-v1" },
    },
    error: null,
    latency_ms: 4,
    created_at: NOW,
    ...overrides,
  };
}

function analysed(
  latest: AiAnalysis | null,
  priority: PriorityRecommendation | null = null,
): TicketAiAnalyses {
  return { ticket_id: ID, state: latest ? "analysed" : "pending", latest, history: [], priority };
}

function recommendation(overrides: Partial<PriorityRecommendation> = {}): PriorityRecommendation {
  return {
    analysis_id: ANALYSIS,
    level: "high",
    score: 62,
    reasons: [
      { code: "category", points: 15, detail: "refund_requests" },
      { code: "urgency", points: 15, detail: "urgent" },
      { code: "repeat_contacts", points: 24, detail: "3" },
      { code: "sentiment", points: 8, detail: "-0.80" },
    ],
    notes: ["similar-ticket signal unavailable (ticket not embedded yet)"],
    capped_by_sentiment_rule: false,
    rules_version: "priority-rules-v1",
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

function renderPanel(api: ApiFetch, current = ticket(), permissions = AGENT) {
  return render(
    <DataProvider api={api}>
      <AiPanel ticket={current} permissions={permissions} />
    </DataProvider>,
  );
}

const GET = `GET /tickets/${ID}/ai-analysis`;

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AiPanel", () => {
  it("shows the suggestion, confidence, sentiment and models, and applies it", async () => {
    const { api, calls } = fakeApi({
      [GET]: () => analysed(analysis()),
      [`POST /tickets/${ID}/ai-analysis/apply`]: () =>
        ticket({ category: REFUNDS, category_source: "ai", version: 2 }),
    });
    renderPanel(api);

    const category = await screen.findByTestId("ai-category");
    expect(category.textContent).toContain("Suggested category");
    expect(category.textContent).toContain("Refunds");
    expect(category.textContent).toContain("84%");
    expect(screen.queryByTestId("needs-review")).toBeNull();
    expect(screen.getByRole("meter", { name: "Confidence 84%" })).toBeDefined();
    expect(screen.getByTestId("ai-sentiment").textContent).toContain("Negative");
    expect(screen.getByTestId("ai-sentiment").textContent).toContain("−0.42");
    expect(screen.getByTestId("ai-models").textContent).toBe("Models: clf-v1 · sent-v1");

    fireEvent.click(screen.getByRole("button", { name: "Apply Refunds" }));
    expect(await screen.findByText("Category applied.")).toBeDefined();
    const apply = calls.find((call) => call.key === `POST /tickets/${ID}/ai-analysis/apply`);
    expect(apply?.options.body).toEqual({ analysis_id: ANALYSIS });
    expect(apply?.options.headers).toEqual({ "If-Match": '"1"' });
  });

  it("marks a low-confidence suggestion as needing review", async () => {
    const low = analysis();
    low.category = { ...low.category!, confidence: 0.41, needs_review: true };
    const { api } = fakeApi({ [GET]: () => analysed(low) });
    renderPanel(api);
    expect((await screen.findByTestId("needs-review")).textContent).toBe("Needs review");
    expect(screen.getByText("Below your organisation's 60% threshold.")).toBeDefined();
  });

  it("does not offer to apply what the ticket already has, or what no category carries", async () => {
    const { api } = fakeApi({ [GET]: () => analysed(analysis()) });
    renderPanel(api, ticket({ category: REFUNDS, category_source: "agent" }));
    expect((await screen.findByTestId("ai-category")).textContent).toContain(
      "Category (matches AI)",
    );
    expect(screen.queryByRole("button", { name: /Apply/ })).toBeNull();

    const unmapped = analysis();
    unmapped.category = { ...unmapped.category!, category: null };
    const other = fakeApi({ [GET]: () => analysed(unmapped) });
    renderPanel(other.api);
    expect(await screen.findByText(/No active category uses this label/)).toBeDefined();
    expect(screen.getByText("Refund requests")).toBeDefined();
  });

  it("says when an analysis is still pending", async () => {
    const { api } = fakeApi({ [GET]: () => analysed(null) });
    renderPanel(api, ticket({ created_at: new Date().toISOString() }));
    expect((await screen.findByTestId("ai-pending")).textContent).toContain("Analysing");
  });

  it("offers an analysis at once for an old ticket no sweep will analyse", async () => {
    const { api, calls } = fakeApi({
      [GET]: () => analysed(null),
      [`POST /tickets/${ID}/ai-analysis/rerun`]: () => ({ queued: true }),
    });
    renderPanel(api, ticket({ created_at: "2026-01-05T10:00:00Z" }));
    const pending = await screen.findByTestId("ai-pending");
    expect(pending.textContent).toContain("Tickets older than seven days are analysed on request.");
    expect(pending.textContent).not.toContain("Analysing");
    fireEvent.click(screen.getByRole("button", { name: "Retry analysis" }));
    await waitFor(() =>
      expect(calls.some((call) => call.key === `POST /tickets/${ID}/ai-analysis/rerun`)).toBe(true),
    );
    expect((await screen.findByTestId("ai-pending")).textContent).toContain("Analysing");
  });

  it("offers a retry for a failed analysis and queues a new one", async () => {
    const failed = analysis({
      status: "failed",
      category: null,
      sentiment: null,
      error: "RuntimeError",
    });
    const { api, calls } = fakeApi({
      [GET]: () => analysed(failed),
      [`POST /tickets/${ID}/ai-analysis/rerun`]: () => ({ queued: true }),
    });
    renderPanel(api);
    expect((await screen.findByTestId("ai-failed")).textContent).toContain("RuntimeError");
    fireEvent.click(screen.getByRole("button", { name: "Retry analysis" }));
    await waitFor(() =>
      expect(calls.some((call) => call.key === `POST /tickets/${ID}/ai-analysis/rerun`)).toBe(true),
    );
    expect(await screen.findByText("A new analysis is queued…")).toBeDefined();
  });

  it("is read-only without tickets.update", async () => {
    const { api } = fakeApi({ [GET]: () => analysed(analysis()) });
    renderPanel(api, ticket(), ["tickets.read.all", "ai.view"]);
    await screen.findByTestId("ai-category");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows an error with a retry when the analysis cannot be loaded", async () => {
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
    });
    renderPanel(api);
    expect((await screen.findByTestId("error-state")).textContent).toContain(
      "Could not load the AI triage",
    );
  });
  it("shows the recommended priority with its reasons and applies it (P6-T4)", async () => {
    const { api, calls } = fakeApi({
      [GET]: () => analysed(analysis(), recommendation()),
      [`POST /tickets/${ID}/ai-analysis/apply-priority`]: () =>
        ticket({ priority: "high", priority_source: "ai", version: 2 }),
    });
    renderPanel(api);

    const priority = await screen.findByTestId("ai-priority");
    expect(priority.textContent).toContain("Recommended priority");
    expect(priority.textContent).toContain("High");
    expect(priority.textContent).toContain("62 points");
    expect(screen.getAllByTestId("priority-reason").map((r) => r.textContent)).toEqual([
      "+15 category: Refund requests",
      "+15 urgency term: urgent",
      "+24 3 other tickets from this customer in 7 days",
      "+8 negative sentiment (\u22120.80)",
    ]);
    expect(screen.getByTestId("priority-notes").textContent).toContain("not embedded yet");

    fireEvent.click(screen.getByRole("button", { name: "Set priority to High" }));
    expect(await screen.findByText("Priority applied.")).toBeDefined();
    const apply = calls.find((c) => c.key === `POST /tickets/${ID}/ai-analysis/apply-priority`);
    expect(apply?.options.body).toEqual({ analysis_id: ANALYSIS, level: "high" });
    expect(apply?.options.headers).toEqual({ "If-Match": '"1"' });
  });

  it("offers nothing when the ticket already has the recommended priority", async () => {
    const { api } = fakeApi({
      [GET]: () =>
        analysed(analysis(), recommendation({ level: "medium", capped_by_sentiment_rule: true })),
    });
    renderPanel(api);
    const priority = await screen.findByTestId("ai-priority");
    expect(priority.textContent).toContain("Priority (matches recommendation)");
    expect(priority.textContent).toContain("sentiment alone never raises a priority above Medium");
    expect(screen.queryByRole("button", { name: /Set priority/ })).toBeNull();
  });
});
