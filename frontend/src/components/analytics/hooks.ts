"use client";

/** TanStack Query hooks of the analytics dashboard (P8-T3). */

import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import { saveBlob } from "@/components/portal/hooks";
import {
  type AnalyticsScope,
  analyticsApi,
  type Dimension,
  type ExportReport,
  exportFilename,
  type Granularity,
  type TrendMetric,
} from "@/lib/analytics/api";

export const analyticsKeys = {
  all: ["analytics"] as const,
  summary: (s: AnalyticsScope) => [...analyticsKeys.all, "summary", s] as const,
  trend: (s: AnalyticsScope, metric: TrendMetric, granularity: Granularity) =>
    [...analyticsKeys.all, "trend", s, metric, granularity] as const,
  distribution: (s: AnalyticsScope, dimension: Dimension) =>
    [...analyticsKeys.all, "distribution", s, dimension] as const,
  agents: (s: AnalyticsScope) => [...analyticsKeys.all, "agents", s] as const,
};

// Figures change only as tickets move: a minute is fresh enough, and a filter change keeps the
// previous figures on screen until the new ones arrive (no flashing skeletons).
const OPTIONS = { staleTime: 60_000, placeholderData: keepPreviousData } as const;

export function useSummary(scope: AnalyticsScope, enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: analyticsKeys.summary(scope),
    queryFn: () => analyticsApi.summary(api, scope),
    enabled,
    ...OPTIONS,
  });
}

export function useTrend(
  scope: AnalyticsScope,
  metric: TrendMetric,
  granularity: Granularity,
  enabled: boolean,
) {
  const api = useApi();
  return useQuery({
    queryKey: analyticsKeys.trend(scope, metric, granularity),
    queryFn: () => analyticsApi.trend(api, scope, metric, granularity),
    enabled,
    ...OPTIONS,
  });
}

export function useDistribution(scope: AnalyticsScope, dimension: Dimension, enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: analyticsKeys.distribution(scope, dimension),
    queryFn: () => analyticsApi.distribution(api, scope, dimension),
    enabled,
    ...OPTIONS,
  });
}

export function useAgents(scope: AnalyticsScope, enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: analyticsKeys.agents(scope),
    queryFn: () => analyticsApi.agents(api, scope),
    enabled,
    ...OPTIONS,
  });
}

export function useExport() {
  const api = useApi();
  return useMutation({
    mutationFn: async ({
      scope,
      report,
      extra,
    }: {
      scope: AnalyticsScope;
      report: ExportReport;
      extra?: Record<string, string>;
    }) => {
      const blob = await analyticsApi.export(api, scope, report, extra);
      saveBlob(blob, exportFilename(scope, report));
    },
  });
}
