import { describe, expect, it } from "vitest";

import type { TicketSla } from "@/lib/api/types";

import { shortDuration, slaHeadline } from "./sla";

const NOW = Date.parse("2026-12-10T12:00:00Z");

function sla(
  first: [string, TicketSla["first_response"]["state"]],
  resolution: [string, TicketSla["resolution"]["state"]],
): TicketSla {
  return {
    first_response: { due_at: first[0], state: first[1] },
    resolution: { due_at: resolution[0], state: resolution[1] },
  };
}

describe("slaHeadline", () => {
  it("shows nothing without a policy or once every target is met or void", () => {
    expect(slaHeadline(null, NOW)).toBeNull();
    expect(
      slaHeadline(sla(["2026-12-10T10:00:00Z", "met"], ["2026-12-10T18:00:00Z", "met"]), NOW),
    ).toBeNull();
    expect(
      slaHeadline(sla(["2026-12-10T10:00:00Z", null], ["2026-12-10T18:00:00Z", "met"]), NOW),
    ).toBeNull();
  });

  it("puts a breach before a risk, whatever the due times", () => {
    const headline = slaHeadline(
      sla(["2026-12-10T12:15:00Z", "at_risk"], ["2026-12-10T09:00:00Z", "breached"]),
      NOW,
    );
    expect(headline).toMatchObject({ state: "breached", label: "Overdue 3 h" });
    expect(headline?.title).toMatch(/^Resolution was due /);
  });

  it("counts down to the sooner pending target", () => {
    const headline = slaHeadline(
      sla(["2026-12-10T12:45:00Z", "on_track"], ["2026-12-12T12:00:00Z", "on_track"]),
      NOW,
    );
    expect(headline).toMatchObject({ state: "on_track", label: "Due in 45 min" });
    expect(headline?.title).toMatch(/^First response due /);
  });
});

describe("slaHeadline for resolved and closed tickets", () => {
  const late = sla(["2026-08-17T20:28:00Z", "met"], ["2026-08-19T16:28:00Z", "breached"]);

  it("shows nothing when every target was met on time", () => {
    const onTime = sla(["2026-08-17T20:28:00Z", "met"], ["2026-08-19T16:28:00Z", "met"]);
    expect(slaHeadline(onTime, NOW, "resolved")).toBeNull();
    expect(slaHeadline(onTime, NOW, "closed")).toBeNull();
  });

  it("keeps a late resolution as a fixed breach that does not count on", () => {
    const today = slaHeadline(late, NOW, "resolved");
    const later = slaHeadline(late, NOW + 30 * 86_400_000, "resolved");
    expect(today).toMatchObject({ state: "breached", label: "SLA breached" });
    expect(later).toEqual(today);
    expect(today?.title).toMatch(/^Resolution was due /);
    expect(slaHeadline(late, NOW, "closed")).toEqual(today);
  });

  it("names every missed target", () => {
    const both = sla(["2026-08-17T20:28:00Z", "breached"], ["2026-08-19T16:28:00Z", "breached"]);
    expect(slaHeadline(both, NOW, "closed")?.title).toMatch(
      /^First response was due .+; Resolution was due /,
    );
  });

  it("still counts an active ticket's overdue target, as before", () => {
    const overdue = sla(["2026-12-10T08:00:00Z", "met"], ["2026-12-10T09:00:00Z", "breached"]);
    for (const status of ["open", "in_progress", "pending", "escalated"] as const) {
      expect(slaHeadline(overdue, NOW, status)).toEqual(slaHeadline(overdue, NOW));
      expect(slaHeadline(overdue, NOW, status)).toMatchObject({
        state: "breached",
        label: "Overdue 3 h",
      });
    }
  });
});

describe("shortDuration", () => {
  it("rounds to minutes, hours under two days, then days", () => {
    expect(shortDuration(10_000)).toBe("1 min");
    expect(shortDuration(59 * 60_000)).toBe("59 min");
    expect(shortDuration(47 * 3_600_000)).toBe("47 h");
    expect(shortDuration(50 * 3_600_000)).toBe("2 d");
  });
});
