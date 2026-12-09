/**
 * Analytics API calls and formatting (P8-T2, P8-T3). The backend computes every figure
 * (PRODUCT_REQUIREMENTS.md §6); this module only builds queries and formats numbers.
 */

import type { ApiFetch } from "@/lib/api/client";
import type {
  AnalyticsAgents,
  AnalyticsDistribution,
  AnalyticsDuration,
  AnalyticsRate,
  AnalyticsSummary,
  AnalyticsTrend,
} from "@/lib/api/types";

export type Priority = "low" | "medium" | "high" | "critical";
export type TrendMetric = "created" | "resolved";
export type Granularity = "day" | "month";
export type Dimension = "category" | "priority" | "status" | "sentiment";
export type ExportReport = "summary" | "agents" | "trends" | "distribution";

export interface AnalyticsScope {
  from: string; // YYYY-MM-DD, local to the organisation
  to: string;
  categoryId?: string;
  priority?: Priority;
  agentId?: string;
}

export const MAX_DAYS = 366;
export const PRESETS = [7, 30, 90] as const;

/** The last `days` local days ending `today` (YYYY-MM-DD strings, calendar arithmetic in UTC). */
export function lastDays(today: string, days: number): { from: string; to: string } {
  const end = new Date(`${today}T00:00:00Z`);
  const start = new Date(end.getTime() - (days - 1) * 86_400_000);
  return { from: start.toISOString().slice(0, 10), to: today };
}

/** Today's date in the browser's timezone, as YYYY-MM-DD. */
export function localToday(now: Date = new Date()): string {
  const shifted = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return shifted.toISOString().slice(0, 10);
}

/** Why a date range cannot be asked for, or null. Mirrors the backend's rules. */
export function rangeProblem(from: string, to: string): string | null {
  if (!from || !to) return "Choose both dates.";
  if (from > to) return "The start must not be after the end.";
  const days = (Date.parse(to) - Date.parse(from)) / 86_400_000 + 1;
  if (days > MAX_DAYS) return `A period covers at most ${MAX_DAYS} days.`;
  return null;
}

export function scopeParams(scope: AnalyticsScope, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams({ from: scope.from, to: scope.to });
  if (scope.categoryId) params.set("category_id", scope.categoryId);
  if (scope.priority) params.set("priority", scope.priority);
  if (scope.agentId) params.set("agent_id", scope.agentId);
  for (const [key, value] of Object.entries(extra)) params.set(key, value);
  return params.toString();
}

export const analyticsApi = {
  summary: (api: ApiFetch, scope: AnalyticsScope) =>
    api<AnalyticsSummary>(`/analytics/summary?${scopeParams(scope)}`),
  trend: (api: ApiFetch, scope: AnalyticsScope, metric: TrendMetric, granularity: Granularity) =>
    api<AnalyticsTrend>(`/analytics/trends?${scopeParams(scope, { metric, granularity })}`),
  distribution: (api: ApiFetch, scope: AnalyticsScope, dimension: Dimension) =>
    api<AnalyticsDistribution>(`/analytics/distribution?${scopeParams(scope, { dimension })}`),
  agents: (api: ApiFetch, scope: AnalyticsScope) =>
    api<AnalyticsAgents>(`/analytics/agents?${scopeParams(scope)}`),
  export: (api: ApiFetch, scope: AnalyticsScope, report: ExportReport, extra = {}) =>
    api<Blob>(`/analytics/export?${scopeParams(scope, { report, format: "csv", ...extra })}`, {
      responseType: "blob",
    }),
};

export function exportFilename(scope: AnalyticsScope, report: ExportReport): string {
  return `analytics-${report}-${scope.from}-${scope.to}.csv`;
}

// ---------------------------------------------------------------------------------- formatting

const integer = new Intl.NumberFormat("en-GB");
const compact = new Intl.NumberFormat("en-GB", { notation: "compact", maximumFractionDigits: 1 });

export function formatCount(value: number): string {
  return value >= 10_000 ? compact.format(value) : integer.format(value);
}

/** A share as a whole-number percentage ("–" when there is nothing to divide). */
export function formatRate(rate: AnalyticsRate | { value: number | null }): string {
  return rate.value === null ? "–" : `${Math.round(rate.value * 100)}%`;
}

/** Seconds as minutes, hours or days, whichever reads best. */
export function formatSeconds(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "–";
  const minutes = seconds / 60;
  if (minutes < 60) return `${Math.max(1, Math.round(minutes))} min`;
  const hours = minutes / 60;
  if (hours < 48) return `${hours.toFixed(1)} h`;
  return `${(hours / 24).toFixed(1)} d`;
}

export function formatMedian(duration: AnalyticsDuration): string {
  return formatSeconds(duration.median_seconds);
}

export type Direction = "up" | "down" | "flat" | "none";

/** Change from `previous` to `current`, as a signed percentage, or null when not comparable. */
export function change(
  current: number | null,
  previous: number | null,
): { direction: Direction; text: string } {
  if (current === null || previous === null) return { direction: "none", text: "no comparison" };
  if (previous === 0) {
    return current === 0
      ? { direction: "flat", text: "no change" }
      : { direction: "up", text: "new" };
  }
  const percent = Math.round(((current - previous) / previous) * 100);
  if (percent === 0) return { direction: "flat", text: "no change" };
  return { direction: percent > 0 ? "up" : "down", text: `${percent > 0 ? "+" : ""}${percent}%` };
}

const LABELS: Record<string, string> = {
  open: "Open",
  in_progress: "In progress",
  pending: "Pending",
  resolved: "Resolved",
  closed: "Closed",
  escalated: "Escalated",
  low: "Low",
  medium: "Medium",
  high: "High",
  critical: "Critical",
  positive: "Positive",
  neutral: "Neutral",
  negative: "Negative",
  not_analysed: "Not analysed",
};

/** The label a distribution row shows: category names as the API gives them, keys in words. */
export function rowLabel(dimension: Dimension, key: string, label: string): string {
  return dimension === "category" ? label : (LABELS[key] ?? label);
}
