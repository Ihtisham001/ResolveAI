"use client";

/**
 * TanStack Query hooks of the import pages (P11-T4). While the worker owns a job (dry run or
 * import) its detail is polled; every change refreshes the history.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import { saveBlob } from "@/components/portal/hooks";
import type { ImportIssueKind, ImportJobDetail, ImportMappingIn } from "@/lib/api/types";
import { importsApi } from "@/lib/imports/api";
import { isWorking } from "@/lib/imports/format";

/** How often a running job is polled. */
export const POLL_MS = 2_000;

export const importKeys = {
  all: ["imports"] as const,
  list: () => [...importKeys.all, "list"] as const,
  fields: () => [...importKeys.all, "fields"] as const,
  detail: (id: string) => [...importKeys.all, "detail", id] as const,
  issues: (id: string, kind: ImportIssueKind) => [...importKeys.all, "issues", id, kind] as const,
};

export function useImportFields() {
  const api = useApi();
  return useQuery({
    queryKey: importKeys.fields(),
    queryFn: () => importsApi.fields(api),
    staleTime: Infinity,
  });
}

export function useImports() {
  const api = useApi();
  return useQuery({
    queryKey: importKeys.list(),
    queryFn: () => importsApi.list(api),
    // A running import in the list moves on by itself.
    refetchInterval: (query) =>
      query.state.data?.some((job) => isWorking(job.status)) ? POLL_MS * 2 : false,
  });
}

export function useImport(id: string) {
  const api = useApi();
  return useQuery({
    queryKey: importKeys.detail(id),
    queryFn: () => importsApi.get(api, id),
    refetchInterval: (query) =>
      query.state.data && isWorking(query.state.data.status) ? POLL_MS : false,
  });
}

export function useImportIssues(id: string, kind: ImportIssueKind, enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: importKeys.issues(id, kind),
    queryFn: () => importsApi.issues(api, id, kind),
    enabled,
  });
}

/** Store a changed job and refresh what depends on it. */
function useSaved() {
  const queries = useQueryClient();
  return (job: ImportJobDetail) => {
    queries.setQueryData(importKeys.detail(job.id), job);
    void queries.invalidateQueries({ queryKey: importKeys.list() });
    void queries.invalidateQueries({ queryKey: [...importKeys.all, "issues", job.id] });
  };
}

export function useUpload() {
  const api = useApi();
  const saved = useSaved();
  return useMutation({
    mutationFn: (file: File) => importsApi.upload(api, file),
    onSuccess: saved,
  });
}

/** Save the mapping; when it has no problems, start the dry run at once. */
export function useSaveAndCheck(id: string) {
  const api = useApi();
  const queries = useQueryClient();
  const saved = useSaved();
  return useMutation({
    mutationFn: async (body: ImportMappingIn) => {
      const job = await importsApi.setMapping(api, id, body);
      if (job.mapping_problems.length > 0) return job;
      return importsApi.validate(api, id);
    },
    onSuccess: saved,
    // The mapping may have been saved before the dry run was refused: show what is stored.
    onError: () => void queries.invalidateQueries({ queryKey: importKeys.detail(id) }),
  });
}

export function useImportAction(id: string, action: "start" | "cancel" | "validate") {
  const api = useApi();
  const saved = useSaved();
  return useMutation({
    mutationFn: () => importsApi[action](api, id),
    onSuccess: saved,
  });
}

export function useErrorReport(id: string) {
  const api = useApi();
  return useMutation({
    mutationFn: async () =>
      saveBlob(await importsApi.errorReport(api, id), `import-${id}-issues.csv`),
  });
}
