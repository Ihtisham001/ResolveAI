"use client";

/** TanStack Query hooks of the insights page (P10-T3). */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import type { InsightStatus } from "@/lib/api/types";
import { insightsApi } from "@/lib/insights/api";

export const insightKeys = {
  all: ["insights"] as const,
  list: (status: InsightStatus | null) => [...insightKeys.all, "list", status] as const,
  detail: (id: string) => [...insightKeys.all, "detail", id] as const,
};

export function useInsights(status: InsightStatus | null) {
  const api = useApi();
  return useQuery({
    queryKey: insightKeys.list(status),
    queryFn: () => insightsApi.list(api, status),
    staleTime: 60_000,
  });
}

/** One insight with its evidence, fetched only when it is opened. */
export function useInsight(id: string, enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: insightKeys.detail(id),
    queryFn: () => insightsApi.get(api, id),
    enabled,
    staleTime: 60_000,
  });
}

export function useSetInsightStatus() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ id, status }: { id: string; status: InsightStatus }) =>
      insightsApi.setStatus(api, id, status),
    onSuccess: (saved) => queries.setQueryData(insightKeys.detail(saved.id), saved),
    onSettled: () => queries.invalidateQueries({ queryKey: [...insightKeys.all, "list"] }),
  });
}

export function useRunInsights() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: () => insightsApi.run(api),
    onSuccess: () => queries.invalidateQueries({ queryKey: insightKeys.all }),
  });
}
