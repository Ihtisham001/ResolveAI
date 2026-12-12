import { describe, expect, it } from "vitest";

import type { AiAnalysis, StaffTicket, TicketAiAnalyses } from "@/lib/api/types";

import {
  AI_WAIT_LIMIT_MS,
  awaitingAnalysis,
  initialAiWait,
  labelText,
  modelsText,
  percent,
  signed,
  suggestionState,
} from "./ai";

const pending: TicketAiAnalyses = { ticket_id: "t", state: "pending", latest: null, history: [] };
const latest = { id: "a1" } as AiAnalysis;
const analysed: TicketAiAnalyses = { ticket_id: "t", state: "analysed", latest, history: [] };

describe("awaitingAnalysis", () => {
  it("waits while pending, within the limit", () => {
    expect(awaitingAnalysis(pending, { since: 0 }, 1_000)).toBe(true);
    expect(awaitingAnalysis(pending, { since: 0 }, AI_WAIT_LIMIT_MS)).toBe(false);
    expect(awaitingAnalysis(undefined, { since: 0 }, 1_000)).toBe(false);
  });

  it("after a re-run, waits until a newer analysis replaces the previous latest", () => {
    expect(awaitingAnalysis(analysed, { since: 0 }, 1_000)).toBe(false);
    expect(awaitingAnalysis(analysed, { since: 0, after: "a1" }, 1_000)).toBe(true);
    expect(awaitingAnalysis(analysed, { since: 0, after: "a0" }, 1_000)).toBe(false);
    expect(awaitingAnalysis(pending, { since: 0, after: null }, 1_000)).toBe(true);
  });
});

describe("initialAiWait", () => {
  const now = Date.parse("2026-12-12T00:00:00Z");
  it("waits for a recent ticket and not for one outside the sweep window", () => {
    const recent = initialAiWait("2026-12-06T00:00:01Z", now);
    expect(awaitingAnalysis(pending, recent, now)).toBe(true);
    const old = initialAiWait("2026-12-05T00:00:00Z", now);
    expect(awaitingAnalysis(pending, old, now)).toBe(false);
  });
});

describe("formatting", () => {
  it("formats confidences, labels and polarity", () => {
    expect(percent(0.844)).toBe("84%");
    expect(labelText("refund_requests")).toBe("Refund requests");
    expect(signed(-0.421)).toBe("−0.42");
    expect(signed(0.1)).toBe("+0.10");
  });

  it("lists the model versions used", () => {
    const models = {
      classification: { name: "c", version: "clf-v1" },
      sentiment: null,
    };
    expect(modelsText({ models } as AiAnalysis)).toBe("clf-v1");
    expect(modelsText({ models: { classification: null, sentiment: null } } as AiAnalysis)).toBe(
      "unknown models",
    );
  });

  it("tells whether a suggestion can be applied", () => {
    const refunds = { id: "c1", key: "refunds", name: "Refunds" };
    const suggestion = { category: { category: refunds } } as AiAnalysis;
    expect(suggestionState(suggestion, { category: null } as StaffTicket)).toBe("applicable");
    expect(suggestionState(suggestion, { category: refunds } as StaffTicket)).toBe("current");
    expect(suggestionState({ category: { category: null } } as AiAnalysis, {} as StaffTicket)).toBe(
      "unmapped",
    );
  });
});
