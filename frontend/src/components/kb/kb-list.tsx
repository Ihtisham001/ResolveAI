"use client";

/**
 * Knowledge base list (P7-T1, FR-6.1): agents (`kb.read`) see published articles; managers
 * (`kb.manage`) see every article with its state and can filter by it and start a new one.
 */

import { Plus } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { EmptyState, ErrorState } from "@/components/portal/shared";
import { useMe } from "@/components/shell/session-guard";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { KbArticleStatus, KbArticleSummary } from "@/lib/api/types";
import { SEARCH_MIN, STATUS_TEXT } from "@/lib/kb/api";
import { formatDate } from "@/lib/portal/format";
import { cn } from "@/lib/utils";

import { useArticleCounts, useArticles, useKbSearch } from "./hooks";
import { IndexBadge, Passages } from "./passages";

const FILTERS: { value: KbArticleStatus | undefined; label: string }[] = [
  { value: undefined, label: "All" },
  { value: "published", label: "Published" },
  { value: "draft", label: "Drafts" },
  { value: "archived", label: "Archived" },
];

export function StatusBadge({ status }: { status: KbArticleStatus }) {
  const variant = status === "published" ? "success" : status === "draft" ? "attention" : "outline";
  return (
    <Badge variant={variant} data-status={status}>
      {STATUS_TEXT[status]}
    </Badge>
  );
}

export function KbListPage() {
  const me = useMe();
  const manages = me.permissions.includes("kb.manage");
  const [status, setStatus] = useState<KbArticleStatus | undefined>(undefined);
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const searchId = useId();
  const articles = useArticles(manages ? status : undefined, "");
  const counts = useArticleCounts(manages);
  const search = useKbSearch(applied);
  const items = articles.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section aria-labelledby="kb-heading" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 id="kb-heading" className="text-xl font-semibold">
            Knowledge base
          </h1>
          <p className="text-sm text-muted-foreground">
            {manages
              ? "Write and publish the answers your team and the AI assistant rely on."
              : "Published answers for customer questions."}
          </p>
        </div>
        {manages && (
          <Link href="/app/kb/new" className={buttonVariants({ size: "sm" })}>
            <Plus aria-hidden /> New article
          </Link>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {manages && (
          <div role="group" aria-label="Filter by state" className="flex flex-wrap gap-1">
            {FILTERS.map((filter) => {
              const count = filter.value && counts.data ? counts.data[filter.value] : undefined;
              return (
                <Button
                  key={filter.label}
                  size="sm"
                  variant={status === filter.value ? "secondary" : "ghost"}
                  aria-pressed={status === filter.value}
                  onClick={() => setStatus(filter.value)}
                >
                  {filter.label}
                  {count !== undefined && <span className="text-muted-foreground">{count}</span>}
                </Button>
              );
            })}
          </div>
        )}
        <form
          role="search"
          className="ml-auto flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            setApplied(query.trim().length >= SEARCH_MIN ? query.trim() : "");
          }}
        >
          <label htmlFor={searchId} className="sr-only">
            Search published articles
          </label>
          <Input
            id={searchId}
            type="search"
            placeholder="Search published articles"
            className="w-56"
            maxLength={200}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <Button type="submit" size="sm" variant="outline">
            Search
          </Button>
        </form>
      </div>

      {applied.length >= SEARCH_MIN && (
        <section aria-label="Search results" className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">Results for &ldquo;{applied}&rdquo;</h2>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setApplied("");
                setQuery("");
              }}
            >
              Clear search
            </Button>
          </div>
          {search.isPending ? (
            <div
              aria-busy
              aria-label="Searching"
              className="h-20 animate-pulse rounded-lg bg-muted/50"
            />
          ) : search.isError ? (
            <ErrorState
              error={search.error}
              title="Search failed"
              onRetry={() => void search.refetch()}
            />
          ) : search.data.results.length === 0 ? (
            <EmptyState title="Nothing found">
              Only published articles are searched. Try other words.
            </EmptyState>
          ) : (
            <>
              <Passages hits={search.data.results} label="Matching passages" />
              {search.data.mode === "keyword_only" && (
                <p className="text-xs text-muted-foreground" data-testid="keyword-only">
                  Matching words only: the text-similarity model is not available right now.
                </p>
              )}
            </>
          )}
        </section>
      )}

      {articles.isPending ? (
        <div role="status" aria-busy aria-label="Loading articles" className="flex flex-col gap-2">
          <div className="h-14 animate-pulse rounded-lg bg-muted/50" />
          <div className="h-14 animate-pulse rounded-lg bg-muted/50" />
        </div>
      ) : articles.isError ? (
        <ErrorState
          error={articles.error}
          title="Could not load the knowledge base"
          onRetry={() => void articles.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState title="No articles yet">
          {manages
            ? "Write the first article: a policy or how-to your customers ask about."
            : "Your admins have not published any articles yet."}
        </EmptyState>
      ) : (
        <ul aria-label="Articles" className="flex flex-col divide-y rounded-xl border">
          {items.map((article) => (
            <ArticleRow key={article.id} article={article} manages={manages} />
          ))}
        </ul>
      )}
      {articles.hasNextPage && (
        <Button
          variant="outline"
          size="sm"
          className="w-fit self-center"
          disabled={articles.isFetchingNextPage}
          onClick={() => void articles.fetchNextPage()}
        >
          Load more
        </Button>
      )}
    </section>
  );
}

function ArticleRow({ article, manages }: { article: KbArticleSummary; manages: boolean }) {
  return (
    <li className="flex min-w-0 flex-col gap-1 p-3" data-testid="kb-article-row">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <Link
          href={`/app/kb/${article.id}`}
          className="min-w-0 font-medium break-words underline-offset-2 hover:underline"
        >
          {article.title}
        </Link>
        {manages && <StatusBadge status={article.status} />}
        {manages && article.status === "published" && <IndexBadge status={article.index_status} />}
      </div>
      <span className={cn("text-xs text-muted-foreground")}>
        {article.category?.name ?? "No category"} · updated {formatDate(article.updated_at)}
        {article.updated_by ? ` by ${article.updated_by.full_name}` : ""}
      </span>
    </li>
  );
}
