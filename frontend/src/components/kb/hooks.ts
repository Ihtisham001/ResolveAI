"use client";

/** TanStack Query hooks of the knowledge base (P7-T1). */

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import type { KbArticle, KbArticleStatus } from "@/lib/api/types";
import { type ArticleChanges, kbApi } from "@/lib/kb/api";
import { isConflict } from "@/lib/workspace/format";

export const kbKeys = {
  all: ["kb"] as const,
  lists: () => [...kbKeys.all, "list"] as const,
  list: (status: KbArticleStatus | undefined, q: string) =>
    [...kbKeys.lists(), status ?? "visible", q] as const,
  counts: () => [...kbKeys.all, "counts"] as const,
  article: (id: string) => [...kbKeys.all, "article", id] as const,
};

export function useArticles(status: KbArticleStatus | undefined, q: string) {
  const api = useApi();
  return useInfiniteQuery({
    queryKey: kbKeys.list(status, q),
    queryFn: ({ pageParam }) => kbApi.list(api, { status, q, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
  });
}

export function useArticleCounts(enabled: boolean) {
  const api = useApi();
  return useQuery({ queryKey: kbKeys.counts(), queryFn: () => kbApi.counts(api), enabled });
}

export function useArticle(articleId: string) {
  const api = useApi();
  return useQuery({
    queryKey: kbKeys.article(articleId),
    queryFn: () => kbApi.get(api, articleId),
  });
}

export type ArticleAction =
  { kind: "save"; changes: ArticleChanges } | { kind: "publish" } | { kind: "archive" };

/** One mutation for every versioned change of an article, so one outcome shows at a time. */
export function useArticleAction(article: KbArticle | undefined) {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (action: ArticleAction) => {
      if (!article) throw new Error("article not loaded");
      if (action.kind === "save") return kbApi.update(api, article, action.changes);
      if (action.kind === "publish") return kbApi.publish(api, article);
      return kbApi.archive(api, article);
    },
    onSuccess: (saved) => {
      queries.setQueryData(kbKeys.article(saved.id), saved);
      void queries.invalidateQueries({ queryKey: kbKeys.lists() });
      void queries.invalidateQueries({ queryKey: kbKeys.counts() });
    },
    // A 409 means someone else changed it: load their version (the form keeps the editor's text).
    onError: (error) => {
      if (article && isConflict(error)) {
        void queries.invalidateQueries({ queryKey: kbKeys.article(article.id) });
      }
    },
  });
}

export function useCreateArticle() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (body: ArticleChanges & { title: string }) => kbApi.create(api, body),
    onSuccess: (saved) => {
      queries.setQueryData(kbKeys.article(saved.id), saved);
      void queries.invalidateQueries({ queryKey: kbKeys.lists() });
      void queries.invalidateQueries({ queryKey: kbKeys.counts() });
    },
  });
}
