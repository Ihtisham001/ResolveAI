/**
 * Insights API calls (P10-T3). The backend detects and words every insight; this module only
 * calls it. Every call goes through the caller's `ApiFetch`, and the backend decides what is
 * allowed (`analytics.view`).
 */

import type { ApiFetch } from "@/lib/api/client";
import type { Insight, InsightDetail, InsightRun, InsightStatus } from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

function insightPath(id: string): string {
  if (!isUuid(id)) throw new TypeError("not an id");
  return `/insights/${id}`;
}

export const insightsApi = {
  /** Newest window first, then the strongest finding; at most 200. */
  list: (api: ApiFetch, status: InsightStatus | null) =>
    api<Insight[]>(status ? `/insights?${new URLSearchParams({ status })}` : "/insights"),
  get: (api: ApiFetch, id: string) => api<InsightDetail>(insightPath(id)),
  setStatus: (api: ApiFetch, id: string, status: InsightStatus) =>
    api<InsightDetail>(`${insightPath(id)}/status`, { method: "POST", body: { status } }),
  /** Rebuild the metrics and run the detectors now (once per 10 minutes per organisation). */
  run: (api: ApiFetch) => api<InsightRun>("/insights/run", { method: "POST" }),
};
