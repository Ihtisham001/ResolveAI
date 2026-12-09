/**
 * Knowledge base API calls (P7-T1). Every call goes through an `ApiFetch` from the caller; the
 * backend decides what is allowed (`kb.read` sees published articles only, `kb.manage` the rest).
 * Changes send the version the editor last saw as `If-Match`; a stale one is answered with 409.
 */

import type { ApiFetch } from "@/lib/api/client";
import type {
  KbArticle,
  KbArticleCounts,
  KbArticlePage,
  KbArticleStatus,
  KbIndexStatus,
  KbSearchResults,
  KbSuggestions,
} from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

export const KB_PAGE_SIZE = 25;
export const TITLE_MAX = 200;
export const BODY_MAX = 100_000;

export type ArticleChanges = {
  title?: string;
  body_markdown?: string;
  category_id?: string | null;
};

function articlePath(articleId: string, suffix = ""): string {
  if (!isUuid(articleId)) throw new TypeError("not an article id");
  return `/kb/articles/${articleId}${suffix}`;
}

function ifMatch(version: number): Record<string, string> {
  return { "If-Match": `"${version}"` };
}

export const kbApi = {
  list(
    api: ApiFetch,
    { status, q, cursor }: { status?: KbArticleStatus; q?: string; cursor?: string | null },
  ): Promise<KbArticlePage> {
    const params = new URLSearchParams({ limit: String(KB_PAGE_SIZE) });
    if (status) params.set("status", status);
    if (q?.trim()) params.set("q", q.trim());
    if (cursor) params.set("cursor", cursor);
    return api<KbArticlePage>(`/kb/articles?${params.toString()}`);
  },
  counts: (api: ApiFetch) => api<KbArticleCounts>("/kb/article-counts"),
  get: (api: ApiFetch, articleId: string) => api<KbArticle>(articlePath(articleId)),
  create: (api: ApiFetch, body: ArticleChanges & { title: string }) =>
    api<KbArticle>("/kb/articles", { method: "POST", body }),
  update: (api: ApiFetch, article: KbArticle, changes: ArticleChanges) =>
    api<KbArticle>(articlePath(article.id), {
      method: "PATCH",
      body: changes,
      headers: ifMatch(article.version),
    }),
  publish: (api: ApiFetch, article: KbArticle) =>
    api<KbArticle>(articlePath(article.id, "/publish"), {
      method: "POST",
      headers: ifMatch(article.version),
    }),
  /** P7-T2: hybrid search of published articles (passages, best first). */
  search: (api: ApiFetch, q: string) =>
    api<KbSearchResults>(`/kb/search?${new URLSearchParams({ q, limit: "8" }).toString()}`),
  /** P7-T2: published articles relevant to a ticket (best passage of each). */
  suggestions: (api: ApiFetch, ticketId: string) => {
    if (!isUuid(ticketId)) throw new TypeError("not a ticket id");
    return api<KbSuggestions>(`/tickets/${ticketId}/kb-suggestions`);
  },
  archive: (api: ApiFetch, article: KbArticle) =>
    api<KbArticle>(articlePath(article.id), {
      method: "DELETE",
      headers: ifMatch(article.version),
    }),
};

export const STATUS_TEXT: Record<KbArticleStatus, string> = {
  draft: "Draft",
  published: "Published",
  archived: "Archived",
};

/** What changed between the saved article and the form (only these are sent). */
export function articleChanges(
  saved: Pick<KbArticle, "title" | "body_markdown" | "category">,
  form: { title: string; body: string; categoryId: string },
): ArticleChanges {
  const changes: ArticleChanges = {};
  if (form.title.trim() !== saved.title) changes.title = form.title.trim();
  if (form.body !== saved.body_markdown) changes.body_markdown = form.body;
  const category = form.categoryId || null;
  if (category !== (saved.category?.id ?? null)) changes.category_id = category;
  return changes;
}

export function titleProblem(title: string): string | null {
  const trimmed = title.trim();
  if (!trimmed) return "Enter a title.";
  if (trimmed.length > TITLE_MAX) return `Use at most ${TITLE_MAX} characters.`;
  return null;
}

export const INDEX_TEXT: Record<KbIndexStatus, string> = {
  not_indexed: "Not in search",
  queued: "Indexing…",
  indexed: "In search",
  failed: "Indexing failed",
};

export const MATCH_TEXT: Record<"meaning" | "keywords", string> = {
  meaning: "similar meaning",
  keywords: "same words",
};

export const SEARCH_MIN = 2;
