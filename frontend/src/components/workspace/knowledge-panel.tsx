"use client";

/**
 * Knowledge (P7-T2; FR-6.3): published articles that match the ticket, best passage of each,
 * found by meaning and by words. The agent opens the article to read it; nothing is sent.
 */

import { BookOpen } from "lucide-react";

import { Passages } from "@/components/kb/passages";
import { useKbSuggestions } from "@/components/kb/hooks";
import { ErrorState } from "@/components/portal/shared";
import type { StaffTicket } from "@/lib/api/types";
import { cn } from "@/lib/utils";

export function KnowledgePanel({ ticket, className }: { ticket: StaffTicket; className?: string }) {
  const suggestions = useKbSuggestions(ticket.id);
  return (
    <section
      aria-labelledby="knowledge-heading"
      data-testid="knowledge-panel"
      className={cn("flex min-w-0 flex-col gap-3 rounded-xl border bg-card p-4 text-sm", className)}
    >
      <h2 id="knowledge-heading" className="flex items-center gap-1.5 text-base font-semibold">
        <BookOpen aria-hidden className="size-4 text-primary" /> Knowledge
      </h2>
      {suggestions.isPending ? (
        <div
          aria-busy
          aria-label="Loading knowledge suggestions"
          className="h-16 animate-pulse rounded-lg bg-muted/50"
        />
      ) : suggestions.isError ? (
        <ErrorState
          error={suggestions.error}
          title="Could not load knowledge suggestions"
          onRetry={() => void suggestions.refetch()}
        />
      ) : suggestions.data.results.length === 0 ? (
        <p className="text-muted-foreground" data-testid="knowledge-empty">
          No published article matches this ticket.
        </p>
      ) : (
        <>
          <Passages hits={suggestions.data.results} label="Suggested articles" />
          {suggestions.data.mode === "keyword_only" && (
            <p className="text-xs text-muted-foreground">
              Matching words only: the text-similarity model is not available right now.
            </p>
          )}
        </>
      )}
    </section>
  );
}
