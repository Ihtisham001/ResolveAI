/** What a ticket's SLA badge says (P9-T2): its most urgent target not met yet. */

import type { SlaTarget, TicketSla } from "@/lib/api/types";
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
): SlaHeadline | null {
  if (!sla) return null;
  const pending = (Object.keys(TARGET_NAMES) as (keyof typeof TARGET_NAMES)[])
    .map((key) => ({ key, target: sla[key] as SlaTarget }))
    .filter(
      (
        item,
      ): item is { key: keyof typeof TARGET_NAMES; target: SlaTarget & { state: PendingState } } =>
        item.target.state !== null && item.target.state !== "met",
    )
    .sort(
      (a, b) =>
        RANK[a.target.state] - RANK[b.target.state] ||
        Date.parse(a.target.due_at) - Date.parse(b.target.due_at),
    );
  const first = pending[0];
  if (!first) return null;
  const due = Date.parse(first.target.due_at);
  const name = TARGET_NAMES[first.key];
  const label =
    first.target.state === "breached"
      ? `Overdue ${shortDuration(now - due)}`
      : `Due in ${shortDuration(due - now)}`;
  const title = `${name} ${first.target.state === "breached" ? "was due" : "due"} ${formatDateTime(first.target.due_at)}`;
  return { state: first.target.state, label, title };
}
