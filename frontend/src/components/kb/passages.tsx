"use client";

/** Search passages (P7-T2): the article, the headings the passage sits under, and the text. */

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import type { KbIndexStatus, KbSearchHit } from "@/lib/api/types";
import { INDEX_TEXT, MATCH_TEXT } from "@/lib/kb/api";

export function IndexBadge({ status }: { status: KbIndexStatus }) {
  const variant =
    status === "failed" ? "attention" : status === "indexed" ? "secondary" : "outline";
  return (
    <Badge variant={variant} data-index-status={status}>
      {INDEX_TEXT[status]}
    </Badge>
  );
}

export function Passages({ hits, label }: { hits: KbSearchHit[]; label: string }) {
  return (
    <ol aria-label={label} className="flex flex-col gap-2">
      {hits.map((hit) => (
        <li
          key={hit.chunk_id}
          className="flex min-w-0 flex-col gap-1 rounded-lg border p-3"
          data-testid="kb-passage"
        >
          <Link
            href={`/app/kb/${hit.article.id}`}
            className="font-medium break-words underline-offset-2 hover:underline"
          >
            {hit.article.title}
          </Link>
          {hit.heading_path && (
            <span className="text-xs text-muted-foreground">{hit.heading_path}</span>
          )}
          <p className="line-clamp-4 text-sm break-words">{hit.snippet}</p>
          <span className="text-xs text-muted-foreground">
            Matched by {hit.matched_by.map((m) => MATCH_TEXT[m]).join(" and ")}
          </span>
        </li>
      ))}
    </ol>
  );
}
