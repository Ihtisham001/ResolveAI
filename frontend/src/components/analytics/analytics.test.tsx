import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "u-me", full_name: "Ada Admin", role: "admin" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: ["analytics.view", "tickets.read.all"],
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";
import type { AnalyticsMetrics, AnalyticsSummary } from "@/lib/api/types";
import {
  change,
  formatRate,
  formatSeconds,
  lastDays,
  rangeProblem,
  scopeParams,
} from "@/lib/analytics/api";

import { AnalyticsDashboard, niceMax } from "./dashboard";

const AGENT = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const period = { first_day: "2026-03-02", last_day: "2026-03-31", start: "", end: "" };
const duration = (median: number | null) => ({
  count: 1,
  mean_seconds: median,
  median_seconds: median,
});
const rate = (numerator: number, denominator: number) => ({
  numerator,
  denominator,
  value: denominator ? numerator / denominator : null,
});

function metrics(overrides: Partial<AnalyticsMetrics> = {}): AnalyticsMetrics {
  return {
    total_tickets: 120,
    open_tickets: 24,
    resolved_tickets: 113,
    resolution_rate: rate(111, 120),
    resolution_time: duration(92_160),
    first_response_time: duration(15_120),
    unanswered_tickets: 2,
    escalation_rate: rate(9, 120),
    reopen_rate: rate(4, 113),
    csat: { responses: 71, satisfied: 48, satisfied_rate: 48 / 71, mean_rating: 3.92 },
    ...overrides,
  };
}

const SUMMARY: AnalyticsSummary = {
  timezone: "UTC",
  period,
  previous_period: period,
  current: metrics(),
  previous: metrics({ total_tickets: 100, first_response_time: duration(18_000) }),
  sla: {
    available: true,
    reason: null,
    first_response: { numerator: 3, denominator: 4, value: 0.75 },
    resolution: { numerator: 1, denominator: 2, value: 0.5 },
  },
  previous_sla: { available: true, reason: null, first_response: null, resolution: null },
};

function fakeApi() {
  const calls: string[] = [];
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    calls.push(path);
    const route = path.split("?")[0];
    if (options.responseType === "blob") return new Blob(["metric,current\r\n"]);
    if (route === "/analytics/summary") return SUMMARY;
    if (route === "/analytics/trends")
      return {
        timezone: "UTC",
        period,
        metric: "created",
        granularity: "day",
        points: [
          { bucket: "2026-03-30", count: 3 },
          { bucket: "2026-03-31", count: 7 },
        ],
      };
    if (route === "/analytics/distribution")
      return {
        timezone: "UTC",
        period,
        dimension: "category",
        rows: [
          { key: "delivery_issues", label: "Delivery Issues", count: 34 },
          { key: "uncategorised", label: "Uncategorised", count: 1 },
        ],
      };
    if (route === "/analytics/agents")
      return {
        timezone: "UTC",
        period,
        rows: [
          {
            user_id: AGENT,
            full_name: "Priya Nair",
            active: true,
            assigned: 35,
            resolved: 34,
            first_response_time: duration(11_520),
            resolution_time: duration(80_000),
            csat: { responses: 19, satisfied: 16, satisfied_rate: 16 / 19, mean_rating: 4.4 },
            sla: { available: false, reason: "x", first_response: null, resolution: null },
          },
        ],
      };
    if (route === "/ticket-categories") return [];
    throw new Error(`unexpected call ${path}`);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function renderDashboard(api: ApiFetch) {
  return render(
    <DataProvider api={api}>
      <AnalyticsDashboard today="2026-03-31" />
    </DataProvider>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe("analytics helpers", () => {
  it("builds periods and checks them like the backend", () => {
    expect(lastDays("2026-03-31", 30)).toEqual({ from: "2026-03-02", to: "2026-03-31" });
    expect(rangeProblem("2026-03-02", "2026-03-01")).toMatch(/after/);
    expect(rangeProblem("2025-01-01", "2026-01-02")).toMatch(/366/);
    expect(rangeProblem("2025-01-01", "2026-01-01")).toBeNull();
    expect(scopeParams({ from: "a", to: "b", priority: "high", agentId: AGENT })).toBe(
      `from=a&to=b&priority=high&agent_id=${AGENT}`,
    );
  });

  it("formats durations, rates and changes", () => {
    expect(formatSeconds(null)).toBe("–");
    expect(formatSeconds(20)).toBe("1 min");
    expect(formatSeconds(15_120)).toBe("4.2 h");
    expect(formatSeconds(3 * 86_400)).toBe("3.0 d");
    expect(formatRate({ value: null })).toBe("–");
    expect(formatRate(rate(1, 3))).toBe("33%");
    expect(change(120, 100)).toEqual({ direction: "up", text: "+20%" });
    expect(change(5, 0)).toEqual({ direction: "up", text: "new" });
    expect(change(null, 3).direction).toBe("none");
    expect(niceMax(7)).toBe(10);
    expect(niceMax(34)).toBe(50);
    expect(niceMax(0)).toBe(1);
  });
});

describe("AnalyticsDashboard", () => {
  it("shows the KPIs with their comparison, the charts and the agent table", async () => {
    const { api, calls } = fakeApi();
    renderDashboard(api);
    const figures = await screen.findByRole("region", { name: "Key figures" });
    expect(
      (await within(figures).findByText("Tickets created")).parentElement?.textContent,
    ).toContain("120+20%vs previous");
    // Faster first response than before: down is better.
    const frt = within(figures).getByText("First response (median)").parentElement!;
    expect(frt?.textContent).toContain("4.2 h");
    expect(frt?.textContent).toContain("(better)");
    const sla = within(figures).getByText("SLA compliance").parentElement?.textContent;
    expect(sla).toContain("First response75%");
    expect(sla).toContain("Resolution50%");
    expect(sla).toContain("met of 4 / 2 due");
    expect(await screen.findAllByTestId("column")).toHaveLength(2);
    expect(await screen.findByText("Delivery Issues")).toBeTruthy();
    expect(await screen.findByRole("cell", { name: "Priya Nair" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "Priya Nair" })).toBeTruthy(); // agent filter
    expect(calls).toContain("/analytics/summary?from=2026-03-02&to=2026-03-31");
  });

  it("asks again with the filters, and not at all for an impossible period", async () => {
    const { api, calls } = fakeApi();
    renderDashboard(api);
    await screen.findByRole("region", { name: "Key figures" });
    fireEvent.change(screen.getByLabelText("Priority"), { target: { value: "high" } });
    await waitFor(() =>
      expect(calls).toContain("/analytics/summary?from=2026-03-02&to=2026-03-31&priority=high"),
    );
    const before = calls.length;
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-04-05" } });
    expect((await screen.findByRole("alert")).textContent).toContain("must not be after");
    expect(calls.slice(before).some((c) => c.includes("2026-04-05"))).toBe(false);
  });

  it("downloads a CSV export", async () => {
    const { api, calls } = fakeApi();
    const created = vi.fn(() => "blob:fake");
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() });
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download);
    });
    renderDashboard(api);
    fireEvent.click(await screen.findByRole("button", { name: /Agents CSV/ }));
    await waitFor(() => expect(clicked).toEqual(["analytics-agents-2026-03-02-2026-03-31.csv"]));
    expect(calls).toContain(
      "/analytics/export?from=2026-03-02&to=2026-03-31&report=agents&format=csv",
    );
  });
});
