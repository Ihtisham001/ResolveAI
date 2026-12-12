"use client";

/**
 * One knowledge base article (P7-T1, FR-6.1). Readers (`kb.read`) see it rendered. Managers
 * (`kb.manage`) edit the title, category and Markdown body with a preview, and publish or
 * archive it. Every change sends the version they saw; if someone else changed the article
 * meanwhile, the change is refused and the latest version is shown (the form keeps their text).
 */

import { Archive, ArrowLeft, Eye, Pencil, Send } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useId, useState } from "react";

import { useCategories } from "@/components/settings/hooks";
import { ErrorState, FieldMessage, FormError } from "@/components/portal/shared";
import { useMe } from "@/components/shell/session-guard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import type { KbArticle } from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";
import { articleChanges, BODY_MAX, titleProblem } from "@/lib/kb/api";
import { formatDateTime } from "@/lib/portal/format";
import { isConflict } from "@/lib/workspace/format";

import { useArticle, useArticleAction } from "./hooks";
import { StatusBadge } from "./kb-list";
import { Markdown } from "./markdown";
import { IndexBadge } from "./passages";

export function ArticlePage({ articleId }: { articleId: string }) {
  return (
    <div className="flex flex-col gap-4">
      <Link
        href="/app/kb"
        className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:underline"
      >
        <ArrowLeft aria-hidden className="size-4" /> Knowledge base
      </Link>
      {isUuid(articleId) ? (
        <Loaded articleId={articleId} />
      ) : (
        <p className="text-muted-foreground">Article not found.</p>
      )}
    </div>
  );
}

function Loaded({ articleId }: { articleId: string }) {
  const me = useMe();
  const article = useArticle(articleId);
  if (article.isPending) {
    return (
      <div role="status" aria-busy aria-label="Loading article" className="flex flex-col gap-2">
        <div className="h-7 w-64 animate-pulse rounded bg-muted" />
        <div className="h-40 animate-pulse rounded-lg bg-muted/50" />
      </div>
    );
  }
  if (article.isError) {
    return (
      <ErrorState
        error={article.error}
        title="Could not load this article"
        onRetry={() => void article.refetch()}
      />
    );
  }
  // React hoists <title> into the head: the tab names the article.
  return (
    <>
      <title>{`${article.data.title} · ResolveAI`}</title>
      {me.permissions.includes("kb.manage") ? (
        <Editor article={article.data} />
      ) : (
        <Reader article={article.data} />
      )}
    </>
  );
}

function Reader({ article }: { article: KbArticle }) {
  return (
    <article className="flex max-w-3xl flex-col gap-3" aria-labelledby="article-title">
      <h1 id="article-title" className="text-xl font-semibold break-words">
        {article.title}
      </h1>
      <p className="text-xs text-muted-foreground">
        {article.category?.name ?? "No category"}
        {article.published_at ? ` · published ${formatDateTime(article.published_at)}` : ""}
      </p>
      <Markdown source={article.body_markdown} />
    </article>
  );
}

function Editor({ article }: { article: KbArticle }) {
  const action = useArticleAction(article);
  const categories = useCategories();
  const ids = { title: useId(), titleError: useId(), category: useId(), body: useId() };
  const [title, setTitle] = useState(article.title);
  const [body, setBody] = useState(article.body_markdown);
  const [categoryId, setCategoryId] = useState(article.category?.id ?? "");
  const [preview, setPreview] = useState(false);
  const [tried, setTried] = useState(false);
  const [done, setDone] = useState("");

  const changes = articleChanges(article, { title, body, categoryId });
  const dirty = Object.keys(changes).length > 0;
  const problem = titleProblem(title);
  const busy = action.isPending;

  function save(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    setDone("");
    if (problem || !dirty) return;
    action.mutate({ kind: "save", changes }, { onSuccess: () => setDone("Saved.") });
  }

  function publish() {
    setDone("");
    action.mutate(
      { kind: "publish" },
      { onSuccess: () => setDone("Published: agents can read it now.") },
    );
  }

  function archive() {
    setDone("");
    action.mutate(
      { kind: "archive" },
      { onSuccess: () => setDone("Archived: hidden from agents, kept here.") },
    );
  }

  const options = (categories.data ?? []).filter(
    (c) => c.is_active || c.id === article.category?.id,
  );

  return (
    <form
      onSubmit={save}
      noValidate
      className="flex max-w-3xl flex-col gap-4"
      aria-label="Edit article"
    >
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge status={article.status} />
        {(article.status === "published" || article.index_status !== "not_indexed") && (
          <IndexBadge status={article.index_status} />
        )}
        <span className="text-xs text-muted-foreground" data-testid="article-meta">
          Version {article.version}
          {article.updated_by ? ` · last change by ${article.updated_by.full_name}` : ""} ·{" "}
          {formatDateTime(article.updated_at)}
        </span>
      </div>

      <div className="flex flex-col gap-1">
        <label htmlFor={ids.title} className="text-sm font-medium">
          Title
        </label>
        <Input
          id={ids.title}
          value={title}
          maxLength={200}
          aria-invalid={tried && problem ? true : undefined}
          aria-describedby={tried && problem ? ids.titleError : undefined}
          onChange={(event) => setTitle(event.target.value)}
        />
        <FieldMessage id={ids.titleError} message={tried ? (problem ?? undefined) : undefined} />
      </div>

      <div className="flex flex-col gap-1">
        <label htmlFor={ids.category} className="text-sm font-medium">
          Category
        </label>
        <NativeSelect
          id={ids.category}
          className="w-64"
          value={categoryId}
          onChange={(event) => setCategoryId(event.target.value)}
        >
          <option value="">No category</option>
          {options.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </NativeSelect>
      </div>

      <div className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <label htmlFor={ids.body} className="text-sm font-medium">
            Body (Markdown)
          </label>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            aria-pressed={preview}
            onClick={() => setPreview(!preview)}
          >
            {preview ? <Pencil aria-hidden /> : <Eye aria-hidden />}
            {preview ? "Write" : "Preview"}
          </Button>
        </div>
        {preview ? (
          <div className="min-h-64 rounded-lg border p-3" data-testid="article-preview">
            {body.trim() ? (
              <Markdown source={body} />
            ) : (
              <p className="text-muted-foreground">Nothing to preview yet.</p>
            )}
          </div>
        ) : (
          <Textarea
            id={ids.body}
            value={body}
            rows={18}
            maxLength={BODY_MAX}
            className="font-mono text-sm"
            onChange={(event) => setBody(event.target.value)}
          />
        )}
        <p className="text-xs text-muted-foreground">
          Use headings (##) to split topics: search and the reply assistant work section by section.{" "}
          {body.length.toLocaleString()} / {BODY_MAX.toLocaleString()} characters.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" disabled={busy || !dirty}>
          Save changes
        </Button>
        {article.status !== "published" && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy || dirty || !article.body_markdown.trim()}
            title={dirty ? "Save your changes first" : undefined}
            onClick={publish}
          >
            <Send aria-hidden /> Publish
          </Button>
        )}
        {article.status !== "archived" && (
          <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={archive}>
            <Archive aria-hidden /> Archive
          </Button>
        )}
        {dirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
        <p
          role="status"
          aria-live="polite"
          className="text-sm text-emerald-700 dark:text-emerald-300"
        >
          {done}
        </p>
      </div>
      {action.isError &&
        (isConflict(action.error) ? (
          <p role="alert" className="text-sm text-destructive">
            Someone else changed this article. The latest version is loaded; your text is still in
            the form. Review it and save again.
          </p>
        ) : (
          <FormError error={action.error} fallback="The article could not be changed." />
        ))}
    </form>
  );
}
