/**
 * AI triage panel logic (P5-T8): when to keep asking for an analysis, and how to show one.
 * Pure functions, so they are unit tested without a page.
 */

import type { AiAnalysis, PriorityReason, StaffTicket, TicketAiAnalyses } from "@/lib/api/types";

/** Stop asking this long after the wait began; "Retry analysis" is offered instead. */
export const AI_WAIT_LIMIT_MS = 60_000;

/**
 * The backend's sweep re-queues only tickets created in the last seven days (SWEEP_WINDOW in
 * backend/app/modules/ai_triage/jobs.py). An older ticket with no analysis (imported, or created
 * before the AI service ran) is analysed only on request, so the panel does not wait for one.
 */
export const AI_SWEEP_WINDOW_MS = 7 * 24 * 60 * 60 * 1000;

/** Whether an unanalysed ticket can still expect an automatic analysis. */
export function expectsAutomaticAnalysis(createdAt: string, now: number): boolean {
  return now - Date.parse(createdAt) < AI_SWEEP_WINDOW_MS;
}

/** The wait the panel starts with: none for a ticket no sweep will analyse. */
export function initialAiWait(createdAt: string, now: number): AiWait {
  return expectsAutomaticAnalysis(createdAt, now)
    ? { since: now }
    : { since: now - AI_WAIT_LIMIT_MS };
}

export interface AiWait {
  /** When the wait began: the panel opened, or a re-run was queued (ms since the epoch). */
  since: number;
  /** After a re-run: the analysis that was latest when it was queued (null: there was none). */
  after?: string | null;
}

/** Whether an analysis is still awaited, so the panel should ask again. */
export function awaitingAnalysis(
  data: TicketAiAnalyses | undefined,
  wait: AiWait,
  now: number,
): boolean {
  if (!data || now - wait.since >= AI_WAIT_LIMIT_MS) return false;
  if (data.state === "pending") return true;
  return wait.after !== undefined && (data.latest?.id ?? null) === wait.after;
}

/** "84%": confidences are shown as whole percentages. */
export function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

/** `refund_requests` → "Refund requests", for a label no category carries. */
export function labelText(label: string): string {
  const words = label.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const SENTIMENT_LABELS: Record<NonNullable<AiAnalysis["sentiment"]>["label"], string> = {
  negative: "Negative",
  neutral: "Neutral",
  positive: "Positive",
};

/** "-0.42" / "+0.10": the polarity score, signed. */
export function signed(value: number): string {
  const fixed = Math.abs(value).toFixed(2);
  return value < 0 ? `−${fixed}` : `+${fixed}`;
}

export type SuggestionState =
  /** The ticket already has the suggested category. */
  | "current"
  /** The agent may apply it. */
  | "applicable"
  /** No single active category carries the label: it cannot be applied. */
  | "unmapped";

export function suggestionState(analysis: AiAnalysis, ticket: StaffTicket): SuggestionState {
  const suggested = analysis.category?.category;
  if (!suggested) return "unmapped";
  return ticket.category?.id === suggested.id ? "current" : "applicable";
}

/** The model versions behind an analysis, for the panel's footnote. */
export function modelsText(analysis: AiAnalysis): string {
  const parts = [analysis.models.classification, analysis.models.sentiment]
    .filter((model) => model !== null)
    .map((model) => model.version);
  return parts.length > 0 ? parts.join(" · ") : "unknown models";
}

/** P6-T4: one reason of a priority recommendation in words ("+40 security term: hacked"). */
export function priorityReasonText(reason: PriorityReason): string {
  const detail = (() => {
    switch (reason.code) {
      case "category":
        return `category: ${labelText(reason.detail)}`;
      case "security":
        return `security term: ${reason.detail}`;
      case "urgency":
        return `urgency term: ${reason.detail}`;
      case "sentiment":
        return `negative sentiment (${reason.detail.replace("-", "\u2212")})`;
      case "repeat_contacts": {
        const n = Number(reason.detail);
        return `${n} other ticket${n === 1 ? "" : "s"} from this customer in 7 days`;
      }
      case "duplicate_cluster": {
        const n = Number(reason.detail);
        return `${n} similar ticket${n === 1 ? "" : "s"} from other customers within 24 hours`;
      }
    }
  })();
  return `+${reason.points} ${detail}`;
}
