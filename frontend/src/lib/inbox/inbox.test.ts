import { describe, expect, it, vi } from "vitest";

import type { ApiFetch } from "@/lib/api/client";

import { inboxApi } from "./api";
import {
  dayAfter,
  dayStart,
  DEFAULT_SORT,
  EMPTY_FILTERS,
  hasFilters,
  inboxListPath,
  inboxQuery,
  inboxSearch,
  type InboxState,
  isDay,
  PAGE_SIZE,
  parseInboxParams,
  rangeProblem,
  searchText,
  STATUSES,
} from "./query";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const OTHER = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c";

function state(overrides: Partial<InboxState> = {}): InboxState {
  return { view: "all", ...EMPTY_FILTERS, ...overrides };
}

function parse(query: string): InboxState {
  return parseInboxParams(new URLSearchParams(query));
}

function requestParams(path: string): URLSearchParams {
  expect(path.startsWith("/tickets?")).toBe(true);
  return new URLSearchParams(path.slice("/tickets?".length));
}

describe("parseInboxParams", () => {
  it("defaults to Mine, no filters and the next SLA due time first", () => {
    expect(parse("")).toEqual(state({ view: "mine" }));
    expect(DEFAULT_SORT).toBe("sla_due");
  });

  it("reads every filter", () => {
    expect(
      parse(
        `view=all&status=pending&status=open&priority=high&category=${ID}&assignee=${OTHER}` +
          "&created_from=2026-12-01&created_to=2026-12-03&updated_from=2026-11-01" +
          "&updated_to=2026-11-30&q=charger&sort=-updated_at",
      ),
    ).toEqual({
      view: "all",
      statuses: ["open", "pending"], // allowlist order, whatever the URL order
      priorities: ["high"],
      categoryId: ID,
      assignee: OTHER,
      createdFrom: "2026-12-01",
      createdTo: "2026-12-03",
      updatedFrom: "2026-11-01",
      updatedTo: "2026-11-30",
      q: "charger",
      sort: "-updated_at",
    });
  });

  it("drops invalid and unknown values instead of passing them on", () => {
    expect(
      parse(
        "view=overdue&status=deleted&status=open&status=open&priority=urgent" +
          "&category=1%20OR%201=1&assignee=someone&created_from=2026-02-30" +
          "&created_to=yesterday&sort=subject&extra=1",
      ),
    ).toEqual(state({ view: "mine", statuses: ["open"] }));
  });

  it("accepts me and none as assignees, and caps the search text", () => {
    expect(parse("assignee=me").assignee).toBe("me");
    expect(parse("assignee=none").assignee).toBe("none");
    expect(parse(`q=${"a".repeat(500)}`).q).toHaveLength(200);
  });
});

describe("SLA views (P9-T2)", () => {
  it("send the SLA filter with the open statuses and any assignee", () => {
    for (const [view, sla] of [
      ["at_risk", "at_risk"],
      ["breaching", "breached"],
    ] as const) {
      const query = inboxQuery(state({ view }));
      expect(query.sla).toBe(sla);
      expect(query.assignee).toBe("");
      expect(query.statuses).not.toContain("closed");
      expect(new URLSearchParams(inboxListPath(query, null).split("?")[1]).get("sla")).toBe(sla);
    }
    expect(inboxQuery(state({ view: "mine" })).sla).toBe("");
  });
});

describe("inboxSearch", () => {
  it("writes only what differs from the defaults", () => {
    expect(inboxSearch(state({ view: "mine" }))).toBe("view=mine");
    expect(inboxSearch(state({ view: "all", sort: "sla_due" }))).toBe("view=all");
    expect(inboxSearch(state({ view: "all", sort: "-priority" }))).toBe("view=all&sort=-priority");
  });

  it("round-trips through parseInboxParams", () => {
    const full = state({
      view: "unassigned",
      statuses: ["open", "escalated"],
      priorities: ["critical", "low"],
      categoryId: ID,
      assignee: "me",
      createdFrom: "2026-12-01",
      createdTo: "2026-12-02",
      updatedFrom: "2026-11-01",
      updatedTo: "2026-11-02",
      q: "refund",
      sort: "created_at",
    });
    expect(parse(inboxSearch(full))).toEqual(full);
  });
});

describe("inboxQuery (views)", () => {
  it("Mine: assigned to me, every status but closed by default", () => {
    const query = inboxQuery(state({ view: "mine" }));
    expect(query.assignee).toBe("me");
    expect(query.statuses).toEqual(STATUSES.filter((status) => status !== "closed"));
  });

  it("Mine keeps its assignee even if the URL names another", () => {
    expect(inboxQuery(state({ view: "mine", assignee: OTHER })).assignee).toBe("me");
  });

  it("Unassigned: no assignee, every status but closed by default", () => {
    const query = inboxQuery(state({ view: "unassigned", assignee: "me" }));
    expect(query.assignee).toBe("none");
    expect(query.statuses).not.toContain("closed");
  });

  it("Escalated: always the escalated status, whatever the status filter says", () => {
    const query = inboxQuery(state({ view: "escalated", statuses: ["open"] }));
    expect(query.statuses).toEqual(["escalated"]);
    expect(query.assignee).toBe("");
  });

  it("All: no status or assignee unless filtered", () => {
    expect(inboxQuery(state({ view: "all" }))).toMatchObject({ statuses: [], assignee: "" });
    expect(inboxQuery(state({ view: "all", assignee: OTHER })).assignee).toBe(OTHER);
  });

  it("a status filter replaces the view's default statuses", () => {
    expect(inboxQuery(state({ view: "mine", statuses: ["closed"] })).statuses).toEqual(["closed"]);
  });
});

describe("dates", () => {
  it("recognises real calendar days only", () => {
    expect(isDay("2026-12-04")).toBe(true);
    expect(isDay("2026-02-29")).toBe(false);
    expect(isDay("2028-02-29")).toBe(true);
    expect(isDay("2026-12-4")).toBe(false);
    expect(isDay(null)).toBe(false);
  });

  it("turns a day range into a half-open range of local instants with a time zone", () => {
    const from = new Date(dayStart("2026-12-01"));
    const to = new Date(dayAfter("2026-12-03"));
    expect([from.getFullYear(), from.getMonth(), from.getDate(), from.getHours()]).toEqual([
      2026, 11, 1, 0,
    ]);
    expect([to.getMonth(), to.getDate(), to.getHours()]).toEqual([11, 4, 0]);
    expect(dayStart("2026-12-01")).toMatch(/Z$/);
    // Month and year boundaries.
    expect(new Date(dayAfter("2026-12-31")).getFullYear()).toBe(2027);
  });

  it("flags a reversed range and leaves it out of the request", () => {
    expect(rangeProblem("2026-12-03", "2026-12-01")).toMatch(/before/);
    expect(rangeProblem("2026-12-01", "2026-12-01")).toBeNull();
    expect(rangeProblem("2026-12-01", "")).toBeNull();
    const query = inboxQuery(state({ createdFrom: "2026-12-03", createdTo: "2026-12-01" }));
    expect([query.createdFrom, query.createdTo]).toEqual(["", ""]);
  });

  it("sends one side of a range on its own", () => {
    const query = inboxQuery(state({ updatedFrom: "2026-12-01" }));
    expect(query.updatedFrom).toBe(dayStart("2026-12-01"));
    expect(query.updatedTo).toBe("");
  });
});

describe("search text and filters", () => {
  it("sends search text only with 2+ characters, trimmed", () => {
    expect(searchText(" a ")).toBe("");
    expect(searchText(" ab ")).toBe("ab");
  });

  it("hasFilters ignores what the view itself fixes", () => {
    expect(hasFilters(state({ view: "mine" }))).toBe(false);
    expect(hasFilters(state({ view: "mine", assignee: OTHER }))).toBe(false);
    expect(hasFilters(state({ view: "escalated", statuses: ["open"] }))).toBe(false);
    expect(hasFilters(state({ view: "all", assignee: "none" }))).toBe(true);
    expect(hasFilters(state({ view: "mine", priorities: ["high"] }))).toBe(true);
    expect(hasFilters(state({ view: "mine", q: "a" }))).toBe(false);
    expect(hasFilters(state({ view: "mine", q: "ab" }))).toBe(true);
    expect(hasFilters(state({ view: "mine", sort: "created_at" }))).toBe(false);
  });
});

describe("inboxListPath", () => {
  it("builds GET /tickets with every filter", () => {
    const query = inboxQuery(
      state({
        view: "all",
        statuses: ["open", "pending"],
        priorities: ["high"],
        categoryId: ID,
        assignee: "none",
        createdFrom: "2026-12-01",
        q: "charger",
        sort: "-updated_at",
      }),
    );
    const params = requestParams(inboxListPath(query, "next-page"));
    expect(params.get("limit")).toBe(String(PAGE_SIZE));
    expect(params.get("sort")).toBe("-updated_at");
    expect(params.getAll("status")).toEqual(["open", "pending"]);
    expect(params.getAll("priority")).toEqual(["high"]);
    expect(params.get("category_id")).toBe(ID);
    expect(params.get("assignee_id")).toBe("none");
    expect(params.get("created_from")).toBe(dayStart("2026-12-01"));
    expect(params.has("created_to")).toBe(false);
    expect(params.get("q")).toBe("charger");
    expect(params.get("cursor")).toBe("next-page");
  });

  it("leaves out empty filters", () => {
    const params = requestParams(inboxListPath(inboxQuery(state({ view: "all" })), null));
    expect([...params.keys()].sort()).toEqual(["limit", "sort"]);
  });
});

describe("inboxApi.activeStaff", () => {
  it("follows the cursor and sorts by name", async () => {
    const paths: string[] = [];
    const api = vi.fn(async (path: string) => {
      paths.push(path);
      if (!path.includes("cursor=")) {
        return { items: [{ id: "u2", full_name: "Zoe" }], next_cursor: "c2" };
      }
      return { items: [{ id: "u1", full_name: "Ann" }], next_cursor: null };
    }) as unknown as ApiFetch;
    const users = await inboxApi.activeStaff(api);
    expect(users.map((user) => user.full_name)).toEqual(["Ann", "Zoe"]);
    expect(paths).toHaveLength(2);
    expect(paths[0]).toBe("/users?status=active&limit=100");
    expect(paths[1]).toContain("cursor=c2");
  });
});
