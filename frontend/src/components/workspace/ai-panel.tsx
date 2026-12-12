"use client";

/**
 * AI triage panel (P5-T8; US-A2, FR-3.2, FR-3.3, FR-4.1): the latest analysis of the ticket.
 *
 * Every AI value carries the sparkle marker, its confidence and the model versions (UI spec §1).
 * The category is a *suggestion* (dashed border) until an agent applies it. An agent overrides it
 * simply by choosing another category in the details. Below the organisation's threshold the
 * suggestion is marked "Needs review". Pending and failed analyses say so and offer "Retry
 * analysis".
 *
 * P6-T4: the recommended priority with every contributing reason and its points. It is never
 * applied by the AI; an agent applies it (recorded with its reasons) or chooses another priority
 * in the details. Signals that could not be computed are listed, not guessed.
 */

import { RefreshCw, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

import { ErrorState, FormError } from "@/components/portal/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { AiAnalysis, PriorityRecommendation, StaffTicket } from "@/lib/api/types";
import { PRIORITY_LABELS } from "@/lib/inbox/query";
import {
  AI_WAIT_LIMIT_MS,
  type AiWait,
  awaitingAnalysis,
  expectsAutomaticAnalysis,
  initialAiWait,
  labelText,
  modelsText,
  percent,
  priorityReasonText,
  SENTIMENT_LABELS,
  signed,
  suggestionState,
} from "@/lib/workspace/ai";
import { cn } from "@/lib/utils";

import { useAiAnalysis, useRerunAnalysis, useTicketAction } from "./hooks";

export function AiPanel({
  ticket,
  permissions,
  className,
}: {
  ticket: StaffTicket;
  permissions: readonly string[];
  className?: string;
}) {
  const mayChange = permissions.includes("tickets.update") && ticket.status !== "closed";
  const [wait, setWait] = useState<AiWait>(() => initialAiWait(ticket.created_at, Date.now()));
  const analysis = useAiAnalysis(ticket.id, true, wait);
  const rerun = useRerunAnalysis(ticket.id);

  function retry() {
    const after = analysis.data?.latest?.id ?? null;
    rerun.mutate(undefined, {
      onSuccess: () => {
        setWait({ since: Date.now(), after });
        void analysis.refetch();
      },
    });
  }

  // Re-render when the wait runs out, so "Analysing…" turns into the retry offer.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const left = wait.since + AI_WAIT_LIMIT_MS - Date.now();
    if (left <= 0) return;
    const timer = setTimeout(() => setNow(Date.now()), left + 50);
    return () => clearTimeout(timer);
  }, [wait.since]);
  // "Now" is the latest of the timer and the last answer: both are values, not render-time clocks.
  const awaiting = awaitingAnalysis(analysis.data, wait, Math.max(now, analysis.dataUpdatedAt));
  const polling = analysis.data !== undefined && analysis.isRefetching;

  return (
    <section
      aria-labelledby="ai-panel-heading"
      data-testid="ai-panel"
      className={cn("flex min-w-0 flex-col gap-3 rounded-xl border bg-card p-4 text-sm", className)}
    >
      <div className="flex items-center justify-between gap-2">
        <h2 id="ai-panel-heading" className="flex items-center gap-1.5 text-base font-semibold">
          <Sparkles aria-hidden className="size-4 text-primary" /> AI triage
        </h2>
        {polling && <span className="text-xs text-muted-foreground">Checking…</span>}
      </div>

      {analysis.isPending ? (
        <div role="status" aria-busy aria-label="Loading AI triage" className="flex flex-col gap-2">
          <div className="h-4 w-40 animate-pulse rounded bg-muted" />
          <div className="h-12 animate-pulse rounded-lg bg-muted/50" />
        </div>
      ) : analysis.isError ? (
        <ErrorState
          error={analysis.error}
          title="Could not load the AI triage"
          onRetry={() => void analysis.refetch()}
        />
      ) : analysis.data.latest === null ? (
        <Waiting
          stillWaiting={awaiting}
          automatic={
            wait.after !== undefined || expectsAutomaticAnalysis(ticket.created_at, wait.since)
          }
          onRetry={mayChange ? retry : undefined}
          busy={rerun.isPending}
        />
      ) : (
        <Result
          analysis={analysis.data.latest}
          priority={analysis.data.priority ?? null}
          ticket={ticket}
          mayChange={mayChange}
          rerunQueued={wait.after !== undefined && awaiting}
          onRetry={mayChange ? retry : undefined}
          retrying={rerun.isPending}
        />
      )}
      {rerun.isError && (
        <FormError error={rerun.error} fallback="The analysis could not be queued." />
      )}
    </section>
  );
}

function RetryButton({ onRetry, busy }: { onRetry?: () => void; busy: boolean }) {
  if (!onRetry) return null;
  return (
    <Button size="sm" variant="outline" className="w-fit" disabled={busy} onClick={onRetry}>
      <RefreshCw aria-hidden /> Retry analysis
    </Button>
  );
}

function Waiting({
  stillWaiting,
  automatic,
  onRetry,
  busy,
}: {
  stillWaiting: boolean;
  automatic: boolean;
  onRetry?: () => void;
  busy: boolean;
}) {
  return (
    <div className="flex flex-col gap-2" data-testid="ai-pending">
      <p>
        {stillWaiting
          ? "Analysing this ticket… this usually takes a few seconds."
          : automatic
            ? "No analysis yet. The AI service may be unavailable; the ticket works as usual."
            : "Not analysed yet. Tickets older than seven days are analysed on request."}
      </p>
      {!stillWaiting && <RetryButton onRetry={onRetry} busy={busy} />}
    </div>
  );
}

function Result({
  analysis,
  priority,
  ticket,
  mayChange,
  rerunQueued,
  onRetry,
  retrying,
}: {
  analysis: AiAnalysis;
  priority: PriorityRecommendation | null;
  ticket: StaffTicket;
  mayChange: boolean;
  rerunQueued: boolean;
  onRetry?: () => void;
  retrying: boolean;
}) {
  return (
    <div className="flex flex-col gap-3" data-testid="ai-result" data-status={analysis.status}>
      {analysis.status === "failed" ? (
        <p data-testid="ai-failed">
          The last analysis failed{analysis.error ? ` (${analysis.error})` : ""}. The ticket works
          as usual.
        </p>
      ) : (
        <>
          <Category analysis={analysis} ticket={ticket} mayChange={mayChange} />
          <Sentiment analysis={analysis} />
        </>
      )}
      {priority && <Priority priority={priority} ticket={ticket} mayChange={mayChange} />}
      {analysis.status === "partial" && (
        <p className="text-xs text-muted-foreground">Part of the analysis is unavailable.</p>
      )}
      <p className="text-xs text-muted-foreground" data-testid="ai-models">
        Models: {modelsText(analysis)}
      </p>
      {rerunQueued ? (
        <p className="text-xs text-muted-foreground">A new analysis is queued…</p>
      ) : (
        <RetryButton onRetry={onRetry} busy={retrying} />
      )}
    </div>
  );
}

function Category({
  analysis,
  ticket,
  mayChange,
}: {
  analysis: AiAnalysis;
  ticket: StaffTicket;
  mayChange: boolean;
}) {
  const action = useTicketAction(ticket);
  const suggestion = analysis.category;
  if (!suggestion) {
    return <p className="text-muted-foreground">No category suggestion for this text.</p>;
  }
  const state = suggestionState(analysis, ticket);
  const name = suggestion.category?.name ?? labelText(suggestion.label);
  return (
    <div
      className={cn(
        "flex flex-col gap-2 rounded-lg p-3",
        state === "current" ? "border bg-muted/30" : "border border-dashed",
      )}
      data-testid="ai-category"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">
          {state === "current" ? "Category (matches AI)" : "Suggested category"}
        </span>
        {suggestion.needs_review && (
          <Badge variant="attention" data-testid="needs-review">
            Needs review
          </Badge>
        )}
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="flex items-center gap-1 font-medium">
          <Sparkles aria-hidden className="size-3 text-primary" />
          {name}
        </span>
        <span title={`Model: ${modelsText(analysis)}`}>{percent(suggestion.confidence)}</span>
      </div>
      <Meter value={suggestion.confidence} label={`Confidence ${percent(suggestion.confidence)}`} />
      {suggestion.needs_review && suggestion.review_threshold !== null && (
        <p className="text-xs text-muted-foreground">
          Below your organisation&apos;s {percent(suggestion.review_threshold)} threshold.
        </p>
      )}
      {suggestion.top_k.length > 1 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted-foreground">Alternatives</summary>
          <ol className="mt-1 flex flex-col gap-0.5" aria-label="Top suggestions">
            {suggestion.top_k.map((option) => (
              <li key={option.label} className="flex justify-between gap-2">
                <span>{option.category?.name ?? labelText(option.label)}</span>
                <span>{percent(option.probability)}</span>
              </li>
            ))}
          </ol>
        </details>
      )}
      {state === "unmapped" && (
        <p className="text-xs text-muted-foreground">
          No active category uses this label, so it cannot be applied.
        </p>
      )}
      {state === "applicable" && mayChange && (
        <div className="flex flex-col gap-1">
          <Button
            size="sm"
            className="w-fit"
            disabled={action.isPending}
            onClick={() => action.mutate({ kind: "applyAi", analysisId: analysis.id })}
          >
            Apply {name}
          </Button>
          <p className="text-xs text-muted-foreground">
            Or choose another category in the details to override it.
          </p>
        </div>
      )}
      <div aria-live="polite">
        {action.isSuccess && (
          <p role="status" className="text-xs text-emerald-700 dark:text-emerald-300">
            Category applied.
          </p>
        )}
      </div>
      {action.isError && (
        <FormError error={action.error} fallback="The category could not be applied." />
      )}
    </div>
  );
}

function Priority({
  priority,
  ticket,
  mayChange,
}: {
  priority: PriorityRecommendation;
  ticket: StaffTicket;
  mayChange: boolean;
}) {
  const action = useTicketAction(ticket);
  const label = PRIORITY_LABELS[priority.level];
  const current = ticket.priority === priority.level;
  return (
    <div
      className={cn(
        "flex flex-col gap-2 rounded-lg p-3",
        current ? "border bg-muted/30" : "border border-dashed",
      )}
      data-testid="ai-priority"
    >
      <span className="text-xs text-muted-foreground">
        {current ? "Priority (matches recommendation)" : "Recommended priority"}
      </span>
      <div className="flex items-baseline justify-between gap-2">
        <span className="flex items-center gap-1 font-medium">
          <Sparkles aria-hidden className="size-3 text-primary" />
          {label}
        </span>
        <span className="text-xs text-muted-foreground" title={priority.rules_version}>
          {priority.score} points
        </span>
      </div>
      {priority.reasons.length > 0 ? (
        <ul aria-label="Why this priority" className="flex flex-col gap-0.5 text-xs">
          {priority.reasons.map((reason) => (
            <li key={reason.code} data-testid="priority-reason">
              {priorityReasonText(reason)}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">No signal raised the priority.</p>
      )}
      {priority.capped_by_sentiment_rule && (
        <p className="text-xs text-muted-foreground">
          Kept at Medium: sentiment alone never raises a priority above Medium.
        </p>
      )}
      {priority.notes.length > 0 && (
        <p className="text-xs text-muted-foreground" data-testid="priority-notes">
          Not counted: {priority.notes.join("; ")}.
        </p>
      )}
      {!current && mayChange && (
        <div className="flex flex-col gap-1">
          <Button
            size="sm"
            className="w-fit"
            disabled={action.isPending}
            onClick={() =>
              action.mutate({
                kind: "applyPriority",
                analysisId: priority.analysis_id,
                level: priority.level,
              })
            }
          >
            Set priority to {label}
          </Button>
          <p className="text-xs text-muted-foreground">
            Or choose another priority in the details.
          </p>
        </div>
      )}
      <div aria-live="polite">
        {action.isSuccess && (
          <p role="status" className="text-xs text-emerald-700 dark:text-emerald-300">
            Priority applied.
          </p>
        )}
      </div>
      {action.isError && (
        <FormError error={action.error} fallback="The priority could not be applied." />
      )}
    </div>
  );
}

function Sentiment({ analysis }: { analysis: AiAnalysis }) {
  const sentiment = analysis.sentiment;
  if (!sentiment) return <p className="text-muted-foreground">No sentiment for this text.</p>;
  return (
    <div className="flex items-baseline justify-between gap-2" data-testid="ai-sentiment">
      <span className="flex items-center gap-1">
        <Sparkles aria-hidden className="size-3 text-primary" />
        <span className="text-muted-foreground">Sentiment</span>{" "}
        <span className="font-medium">{SENTIMENT_LABELS[sentiment.label]}</span>
      </span>
      <span
        className="text-xs text-muted-foreground"
        title={`Polarity ${signed(sentiment.score)}; model: ${modelsText(analysis)}`}
      >
        {percent(sentiment.confidence)} · {signed(sentiment.score)}
      </span>
    </div>
  );
}

function Meter({ value, label }: { value: number; label: string }) {
  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(value * 100)}
      className="h-1.5 overflow-hidden rounded-full bg-muted"
    >
      <div className="h-full rounded-full bg-primary" style={{ width: percent(value) }} />
    </div>
  );
}
