import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "me", email: "ada@example.test", full_name: "Ada Admin", role: "admin" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: ["analytics.view"],
    session_id: "s",
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";
import type { Insight, InsightDetail, InsightStatus } from "@/lib/api/types";
import {
  changeLabel,
  comparison,
  dailySeries,
  dayRange,
  duration,
  metricValue,
  runNotice,
  ticketsHref,
} from "@/lib/insights/format";

import { InsightsPage } from "./insights-page";

const SPIKE = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a31";
const SLOWER = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a32";
const BILLING = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a21";

function insight(id: string, overrides: Partial<Insight> = {}): Insight {
  return {
    id,
    insight_type: "volume_spike",
    metric: "tickets_created",
    scope: { category_id: BILLING, category_name: "Billing" },
    current_period: { start: "2026-12-03", end: "2026-12-09" },
    baseline_period: { start: "2026-11-05", end: "2026-12-02" },
    current_value: 56,
    baseline_value: 14,
    change_pct: 300,
    score: 6.2,
    narrative: "Billing tickets rose to 56 in the last 7 days, about 4 times the usual 14.",
    narrative_source: "template",
    detector_version: "1",
    status: "new",
    created_at: "2026-12-10T03:00:00Z",
    updated_at: "2026-12-10T03:00:00Z",
    ...overrides,
  };
}

function fakeApi() {
  const calls: { key: string; body: unknown }[] = [];
  const store: Record<string, Insight> = {
    [SPIKE]: insight(SPIKE),
    [SLOWER]: insight(SLOWER, {
      insight_type: "resolution_time_increase",
      metric: "median_resolution_seconds",
      scope: { category_id: null, category_name: null },
      current_value: 7200,
      baseline_value: 3600,
      change_pct: 100,
      narrative: "Tickets took longer to resolve.",
      status: "acknowledged",
    }),
  };
  let ran = false;
  const detail = (id: string): InsightDetail => ({
    ...store[id],
    evidence: {
      test: "weekly z-score",
      z: 6.2,
      daily: { "2026-12-09": 8, "2026-12-02": 2 },
      tickets: { created_from: "2026-12-03", created_to: "2026-12-09", category: BILLING },
    },
  });
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path}`;
    calls.push({ key, body: options.body });
    const all = Object.values(store);
    if (key === "GET /insights") return all;
    const filtered = /^GET \/insights\?status=(\w+)$/.exec(key);
    if (filtered) return all.filter((i) => i.status === filtered[1]);
    const one = /^GET \/insights\/([\w-]+)$/.exec(key);
    if (one) return detail(one[1]);
    const status = /^POST \/insights\/([\w-]+)\/status$/.exec(key);
    if (status) {
      store[status[1]] = {
        ...store[status[1]],
        status: (options.body as { status: InsightStatus }).status,
      };
      return detail(status[1]);
    }
    if (key === "POST /insights/run") {
      if (ran) throw new Error("rate limited");
      ran = true;
      return { last_day: "2026-12-09", metric_rows: 40, insights_stored: 0 };
    }
    throw new Error(`unexpected call ${key}`);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function renderPage(api: ApiFetch) {
  render(
    <DataProvider api={api}>
      <InsightsPage />
    </DataProvider>,
  );
}

describe("InsightsPage (P10-T3)", () => {
  it("lists new insights first, with what changed against its baseline", async () => {
    const { api, calls } = fakeApi();
    renderPage(api);
    const cards = await screen.findAllByTestId("insight");
    expect(cards).toHaveLength(1);
    const card = screen.getByRole("article", { name: "Ticket volume spike: Billing" });
    expect(card.textContent).toContain("3 Dec – 9 Dec 2026, against 5 Nov – 2 Dec 2026");
    expect(card.textContent).toContain("56 tickets a week, usually 14 tickets a week+300%");
    expect(within(card).getByRole("button", { name: "Acknowledge" })).toBeTruthy();
    expect(within(card).getByRole("button", { name: "Dismiss" })).toBeTruthy();
    expect(calls.map((c) => c.key)).toEqual(["GET /insights?status=new"]);

    fireEvent.click(screen.getByRole("button", { name: "All" }));
    const slower = await screen.findByRole("article", { name: "Slower resolution: All tickets" });
    expect(slower.textContent).toContain("2.0 h, usually 1.0 h+100%");
    expect(within(slower).getByRole("button", { name: "Reopen" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "All" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("acknowledges an insight, which leaves the New list", async () => {
    const { api, calls } = fakeApi();
    renderPage(api);
    const card = await screen.findByRole("article", { name: "Ticket volume spike: Billing" });
    fireEvent.click(within(card).getByRole("button", { name: "Acknowledge" }));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe(
        "Ticket volume spike (Billing) marked Acknowledged.",
      ),
    );
    expect(calls.find((c) => c.key === `POST /insights/${SPIKE}/status`)?.body).toEqual({
      status: "acknowledged",
    });
    expect(await screen.findByText("No new insights")).toBeTruthy();
  });

  it("opens the evidence on demand, with the daily series and the tickets link", async () => {
    const { api, calls } = fakeApi();
    renderPage(api);
    const card = await screen.findByRole("article", { name: "Ticket volume spike: Billing" });
    expect(calls.some((c) => c.key === `GET /insights/${SPIKE}`)).toBe(false);
    const toggle = within(card).getByRole("button", { name: "Evidence" });
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(await within(card).findByText("weekly z-score")).toBeTruthy();
    expect(within(card).getByText("6.20")).toBeTruthy();
    const link = within(card).getByRole("link", { name: /View the tickets/ });
    expect(link.getAttribute("href")).toBe(
      `/app/inbox?view=all&created_from=2026-12-03&created_to=2026-12-09&category=${BILLING}`,
    );
    const rows = within(within(card).getByRole("table", { name: "Daily values" })).getAllByRole(
      "row",
    );
    expect(rows.map((r) => r.textContent)).toEqual([
      "DayValue",
      "2026-12-022 tickets",
      "2026-12-09 (last 7 days)8 tickets",
    ]);
  });

  it("runs the check now and reports the result, then shows a refused run", async () => {
    const { api } = fakeApi();
    renderPage(api);
    await screen.findAllByTestId("insight");
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe(
        "Checked up to 9 Dec 2026: no new insights.",
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    expect(await screen.findByText(/rate limited|could not be run/)).toBeTruthy();
  });
});

describe("format helpers", () => {
  it("words values, changes, ranges and runs", () => {
    expect(metricValue("negative_share", 0.375)).toBe("38% negative");
    expect(metricValue("median_resolution_seconds", 1800)).toBe("30 min");
    expect(metricValue("tickets_created", 14.25)).toBe("14.3 tickets");
    expect(duration(3 * 86_400)).toBe("3.0 days");
    expect(changeLabel(-12.4)).toBe("-12%");
    expect(changeLabel(null)).toBeNull();
    expect(dayRange({ start: "2026-12-27", end: "2027-01-02" })).toBe("27 Dec – 2 Jan 2027");
    expect(runNotice("2026-12-09", 1)).toBe("Checked up to 9 Dec 2026: 1 new insight.");
    expect(
      comparison(
        insight(SPIKE, { metric: "negative_share", current_value: 0.5, baseline_value: 0.2 }),
      ),
    ).toBe("50% negative, usually 20% negative");
  });

  it("builds the tickets link and the series only from well-formed evidence", () => {
    expect(ticketsHref({})).toBeNull();
    expect(ticketsHref({ tickets: { created_from: "2026-12-03" } })).toBeNull();
    expect(ticketsHref({ tickets: { created_from: "2026-12-03", created_to: "2026-12-09" } })).toBe(
      "/app/inbox?view=all&created_from=2026-12-03&created_to=2026-12-09",
    );
    expect(dailySeries({ daily: { "2026-12-02": null, "2026-12-01": 5 } })).toEqual([
      ["2026-12-01", 5],
      ["2026-12-02", null],
    ]);
    expect(dailySeries({ daily: "nope" })).toEqual([]);
  });
});
