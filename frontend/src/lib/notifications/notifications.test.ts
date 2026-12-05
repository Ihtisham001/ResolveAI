import { describe, expect, it, vi } from "vitest";

import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";

import { notificationsApi } from "./api";
import { describeNotification, timeAgo, unreadBadge } from "./format";

const ACTOR = { id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a01", full_name: "Alex Admin" };

describe("describeNotification", () => {
  it("says who did what to which ticket", () => {
    const base = { reference: "ACME-000123", actor: ACTOR };
    expect(describeNotification({ ...base, type: "ticket_assigned" })).toBe(
      "Alex Admin assigned you ACME-000123",
    );
    expect(describeNotification({ ...base, type: "customer_replied" })).toBe(
      "Alex Admin replied on ACME-000123",
    );
    expect(describeNotification({ ...base, type: "ticket_escalated" })).toBe(
      "Alex Admin escalated ACME-000123",
    );
  });

  it("says Someone when the actor is no longer known", () => {
    expect(
      describeNotification({ type: "ticket_escalated", reference: "ACME-000124", actor: null }),
    ).toBe("Someone escalated ACME-000124");
  });
});

describe("timeAgo", () => {
  const now = Date.parse("2026-12-05T12:00:00Z");
  it("is relative for the last week, then the date", () => {
    expect(timeAgo("2026-12-05T11:59:30Z", now)).toBe("just now");
    expect(timeAgo("2026-12-05T11:55:00Z", now)).toBe("5 min ago");
    expect(timeAgo("2026-12-05T09:00:00Z", now)).toBe("3 h ago");
    expect(timeAgo("2026-12-03T12:00:00Z", now)).toBe("2 d ago");
    expect(timeAgo("2026-11-20T12:00:00Z", now)).toMatch(/Nov 20, 2026/);
    expect(timeAgo("2026-12-05T12:00:05Z", now)).toBe("just now"); // a clock a little ahead
    expect(timeAgo("not a date", now)).toBe("");
  });
});

describe("unreadBadge", () => {
  it("is empty at zero and caps at 99+", () => {
    expect(unreadBadge(0)).toBeNull();
    expect(unreadBadge(7)).toBe("7");
    expect(unreadBadge(99)).toBe("99");
    expect(unreadBadge(100)).toBe("99+");
  });
});

describe("notificationsApi", () => {
  function recorder() {
    const calls: { path: string; options: ApiRequestOptions }[] = [];
    const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
      calls.push({ path, options });
      return { unread: 0 };
    }) as unknown as ApiFetch;
    return { api, calls };
  }

  it("lists, counts, and marks read by id or all", async () => {
    const { api, calls } = recorder();
    await notificationsApi.list(api);
    await notificationsApi.unreadCount(api);
    await notificationsApi.markRead(api, [ACTOR.id]);
    await notificationsApi.markRead(api, "all");
    expect(calls.map((call) => [call.path, call.options.method, call.options.body])).toEqual([
      ["/notifications?limit=20", undefined, undefined],
      ["/notifications/unread-count", undefined, undefined],
      ["/notifications/read", "POST", { ids: [ACTOR.id] }],
      ["/notifications/read", "POST", { all: true }],
    ]);
  });

  it("refuses ids that are not UUIDs, or none, without a request", () => {
    const { api, calls } = recorder();
    expect(() => notificationsApi.markRead(api, [])).toThrow(TypeError);
    expect(() => notificationsApi.markRead(api, ["../users"])).toThrow(TypeError);
    expect(calls).toHaveLength(0);
  });
});
