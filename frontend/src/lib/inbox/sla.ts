/** What a ticket's SLA badge says (P9-T2): its most urgent target not met yet.
 *
 * Only a target with no `met_at` runs a clock. One met late (state "breached" with `met_at`) is
 * history: it never makes an active ticket "Overdue", and when nothing is pending any more (a
 * finished or reopened ticket) the badge is a fixed "SLA breached". */

import type { SlaTarget, TicketSla, TicketStatus } from "@/lib/api/types";
import { formatDateTime } from "@/lib/portal/format";

export type PendingState = "on_track" | "at_risk" | "breached";

export interface SlaHeadline {
  state: PendingState;
  label: string;
  title: string;
}

const TARGET_NAMES = { first_response: "First response", resolution: "Resolution" } as const;
const RANK: Record<PendingState, number> = { breached: 0, at_risk: 1, on_track: 2 };

const MINUTE = 60_000;

/** Statuses whose SLA targets are settled: a breach is history, not a running clock. */
const FINISHED: ReadonlySet<TicketStatus> = new Set(["resolved", "closed"]);

/** "45 min", "3 h", "2 d": the coarsest unit that is at least 1. */
export function shortDuration(ms: number): string {
  const minutes = Math.max(Math.round(Math.abs(ms) / MINUTE), 1);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h`;
  return `${Math.floor(hours / 24)} d`;
}

export function slaHeadline(
  sla: TicketSla | null | undefined,
  now: number = Date.now(),
  status?: TicketStatus,
): SlaHeadline | null {
  if (!sla) return null;
  if (status !== undefined && FINISHED.has(status)) return settledHeadline(sla);
  const pending = (Object.keys(TARGET_NAMES) as (keyof typeof TARGET_NAMES)[])
    .map((key) => ({ key, target: sla[key] as SlaTarget }))
    .filter(
      (
        item,
      ): item is { key: keyof typeof TARGET_NAMES; target: SlaTarget & { state: PendingState } } =>
        isRunning(item.target),
    )
    .sort(
      (a, b) =>
        RANK[a.target.state] - RANK[b.target.state] ||
        Date.parse(a.target.due_at) - Date.parse(b.target.due_at),
    );
  const first = pending[0];
  if (!first) return settledHeadline(sla);
  const due = Date.parse(first.target.due_at);
  const name = TARGET_NAMES[first.key];
  const label =
    first.target.state === "breached"
      ? `Overdue ${shortDuration(now - due)}`
      : `Due in ${shortDuration(due - now)}`;
  const title = `${name} ${first.target.state === "breached" ? "was due" : "due"} ${formatDateTime(first.target.due_at)}`;
  return { state: first.target.state, label, title };
}

/** A target whose clock still runs: it applies, is not met on time, and was not met late. */
export function isRunning(target: SlaTarget): boolean {
  return target.state !== null && target.state !== "met" && !target.met_at;
}

/** No clock running (finished, reopened, or every target met): a fixed "SLA breached" if a
 * target was missed, else nothing. A target met late is "breached" too, so its due time must
 * not count on. */
function settledHeadline(sla: TicketSla): SlaHeadline | null {
  const missed = (Object.keys(TARGET_NAMES) as (keyof typeof TARGET_NAMES)[]).filter(
    (key) => sla[key].state === "breached",
  );
  if (missed.length === 0) return null;
  const title = missed
    .map((key) => `${TARGET_NAMES[key]} was due ${formatDateTime(sla[key].due_at)}`)
    .join("; ");
  return { state: "breached", label: "SLA breached", title };
}
