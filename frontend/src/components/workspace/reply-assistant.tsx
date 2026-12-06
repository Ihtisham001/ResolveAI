"use client";

/**
 * Suggest reply (P7-T5; US-A5, FR-6.4 to FR-6.7). The assistant drafts a reply from the
 * knowledge base with numbered sources. The agent reads it, then **Use draft** puts it into the
 * reply box (without the [n] markers, which are for the agent) or **Discard** drops it. Nothing
 * is sent until the agent presses Send. Flagged sentences (numbers, money or times without a
 * source, or a citation of a source that does not exist) are listed so the agent checks them.
 */

import { AlertTriangle, Sparkles } from "lucide-react";
import Link from "next/link";

import { FormError } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import type { ReplySuggestion } from "@/lib/api/types";
import { draftParts } from "@/lib/workspace/assistant";

import { useDecideSuggestion, useSuggestReply } from "./hooks";

export function SuggestReply({
  ticketId,
  disabled,
  onUse,
}: {
  ticketId: string;
  disabled: boolean;
  onUse: (suggestion: ReplySuggestion) => void;
}) {
  const suggest = useSuggestReply(ticketId);
  const decide = useDecideSuggestion();
  const suggestion = suggest.data;
  const open = suggestion !== undefined && suggestion.status === "generated" && !decide.isSuccess;

  function discard() {
    if (!suggestion) return;
    decide.mutate(
      { suggestionId: suggestion.id, decision: { status: "discarded" } },
      { onSuccess: () => suggest.reset() },
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="w-fit"
        disabled={disabled || suggest.isPending}
        onClick={() => {
          decide.reset();
          suggest.mutate();
        }}
      >
        <Sparkles aria-hidden /> {suggest.isPending ? "Drafting…" : "Suggest reply"}
      </Button>
      {suggest.isPending && (
        <p className="text-xs text-muted-foreground" aria-live="polite">
          Searching the knowledge base and drafting a reply. This can take up to a minute.
        </p>
      )}
      {suggest.isError && (
        <FormError error={suggest.error} fallback="A reply could not be suggested." />
      )}
      {open && suggestion && (
        <Suggestion
          suggestion={suggestion}
          busy={decide.isPending}
          onUse={() => {
            onUse(suggestion);
            suggest.reset();
          }}
          onDiscard={discard}
        />
      )}
      {decide.isError && (
        <FormError error={decide.error} fallback="The decision could not be saved." />
      )}
    </div>
  );
}

function Suggestion({
  suggestion,
  busy,
  onUse,
  onDiscard,
}: {
  suggestion: ReplySuggestion;
  busy: boolean;
  onUse: () => void;
  onDiscard: () => void;
}) {
  const flags = suggestion.validation;
  const flagged = flags !== null && !flags.ok;
  return (
    <section
      aria-label="Suggested reply"
      data-testid="reply-suggestion"
      data-outcome={suggestion.outcome}
      className="flex flex-col gap-2 rounded-lg border border-dashed p-3 text-sm"
    >
      <p
        className={
          flagged ? "flex gap-1.5 text-amber-800 dark:text-amber-200" : "text-muted-foreground"
        }
        data-testid="suggestion-message"
      >
        {flagged && <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0" />}
        {suggestion.message}
      </p>
      {suggestion.draft && (
        <p className="whitespace-pre-wrap" data-testid="suggestion-draft">
          {draftParts(suggestion.draft).map((part, index) =>
            part.sources ? (
              <sup key={index} className="text-primary">
                {part.text}
              </sup>
            ) : (
              <span key={index}>{part.text}</span>
            ),
          )}
        </p>
      )}
      {flags && flags.uncited_claims.length > 0 && (
        <div className="flex flex-col gap-1" data-testid="uncited-claims">
          <span className="text-xs font-medium">Sentences to check (no source cited):</span>
          <ul className="ml-4 list-disc text-xs">
            {flags.uncited_claims.map((claim) => (
              <li key={claim}>{claim}</li>
            ))}
          </ul>
        </div>
      )}
      {flags && flags.invalid_citations.length > 0 && (
        <p className="text-xs">
          Cites source {flags.invalid_citations.map((n) => `[${n}]`).join(", ")}, which does not
          exist.
        </p>
      )}
      {suggestion.sources.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="text-xs font-medium">
            {suggestion.outcome === "answered" ? "Sources" : "Knowledge base passages"}
          </span>
          <ol
            className="flex flex-col gap-1.5"
            aria-label="Sources"
            data-testid="suggestion-sources"
          >
            {suggestion.sources.map((source) => (
              <li key={source.number} className="flex flex-col text-xs">
                <span>
                  <span className="font-mono">[{source.number}]</span>{" "}
                  <Link
                    href={`/app/kb/${source.article_id}`}
                    className="font-medium underline-offset-2 hover:underline"
                  >
                    {source.title}
                  </Link>
                  {source.heading_path ? ` › ${source.heading_path}` : ""}
                </span>
                {suggestion.outcome !== "answered" && (
                  <span className="line-clamp-3 text-muted-foreground">{source.snippet}</span>
                )}
              </li>
            ))}
          </ol>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {suggestion.draft && (
          <Button type="button" size="sm" disabled={busy} onClick={onUse}>
            Use draft
          </Button>
        )}
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={onDiscard}>
          Discard
        </Button>
        <span className="text-xs text-muted-foreground">
          {suggestion.model === "none" ? "No AI model" : suggestion.model} ·{" "}
          {suggestion.prompt_version}
        </span>
      </div>
    </section>
  );
}
