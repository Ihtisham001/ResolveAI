/** Wording and formatting of insights (P10-T3). Figures come from the backend as they are. */

import type { Insight, InsightStatus } from "@/lib/api/types";

export const STATUS_TABS: readonly { value: InsightStatus | null; label: string }[] = [
  { value: "new", label: "New" },
  { value: "acknowledged", label: "Acknowledged" },
  { value: "dismissed", label: "Dismissed" },
  { value: null, label: "All" },
];

export const STATUS_LABELS: Record<InsightStatus, string> = {
  new: "New",
  acknowledged: "Acknowledged",
  dismissed: "Dismissed",
};

export const TYPE_LABELS: Record<Insight["insight_type"], string> = {
  volume_spike: "Ticket volume spike",
  sentiment_shift: "More negative sentiment",
  resolution_time_increase: "Slower resolution",
};

/** A local day ("2026-12-09") as "9 Dec 2026", or "9 Dec" without the year. */
export function dayLabel(value: string, year = true): string {
  return new Date(`${value}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    ...(year ? { year: "numeric" } : {}),
    timeZone: "UTC",
  });
}

/** "3 Dec – 9 Dec 2026" (both inclusive; the dates are the organisation's local days). */
export function dayRange(range: { start: string; end: string }): string {
  return `${dayLabel(range.start, false)} – ${dayLabel(range.end)}`;
}

/** The notice after an on-demand run. */
export function runNotice(lastDay: string, stored: number): string {
  const found =
    stored === 0 ? "no new insights" : `${stored} new insight${stored === 1 ? "" : "s"}`;
  return `Checked up to ${dayLabel(lastDay)}: ${found}.`;
}

/** A duration in seconds, as minutes, hours or days. */
export function duration(seconds: number): string {
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  if (seconds < 86_400) return `${(seconds / 3600).toFixed(1)} h`;
  return `${(seconds / 86_400).toFixed(1)} days`;
}

/** One value of an insight's metric, in its unit. */
export function metricValue(metric: string, value: number): string {
  if (metric === "negative_share") return `${(value * 100).toFixed(0)}% negative`;
  if (metric === "median_resolution_seconds") return duration(value);
  if (metric === "tickets_created") return `${Number(value.toFixed(1))} tickets`;
  return String(Number(value.toFixed(2)));
}

/** "Now X, usually Y": the current window against the baseline's typical value. */
export function comparison(insight: Insight): string {
  const now = metricValue(insight.metric, insight.current_value);
  const usual = metricValue(insight.metric, insight.baseline_value);
  const per = insight.metric === "tickets_created" ? " a week" : "";
  return `${now}${per}, usually ${usual}${per}`;
}

/** "+300%" or null when the baseline was zero. */
export function changeLabel(changePct: number | null): string | null {
  if (changePct === null) return null;
  const rounded = Math.round(changePct);
  return `${rounded > 0 ? "+" : ""}${rounded}%`;
}

/** The inbox filters that show the tickets behind an insight (its evidence link). */
export function ticketsHref(evidence: Record<string, unknown>): string | null {
  const link = evidence.tickets;
  if (!link || typeof link !== "object") return null;
  const { created_from, created_to, category } = link as Record<string, unknown>;
  if (typeof created_from !== "string" || typeof created_to !== "string") return null;
  const params = new URLSearchParams({ view: "all", created_from, created_to });
  if (typeof category === "string") params.set("category", category);
  return `/app/inbox?${params}`;
}

/** The daily series in the evidence (current window and baseline), newest first. */
export function dailySeries(evidence: Record<string, unknown>): [string, number | null][] {
  const daily = evidence.daily;
  if (!daily || typeof daily !== "object") return [];
  return Object.entries(daily as Record<string, unknown>)
    .map(([day, value]): [string, number | null] => [day, typeof value === "number" ? value : null])
    .sort(([a], [b]) => b.localeCompare(a));
}
