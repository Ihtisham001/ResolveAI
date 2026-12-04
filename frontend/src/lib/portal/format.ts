/**
 * Display logic of the customer portal (P3-T6), free of React so it is unit-tested on its own:
 * status labels and tabs, the status timeline, and error messages.
 */

import { ApiError } from "@/lib/api/client";
import type { CustomerStatus, CustomerTicket } from "@/lib/api/types";

/** Customer wording (D-3.1): Pending means the team is waiting on the customer. */
export const STATUS_LABELS: Record<CustomerStatus, string> = {
  open: "Open",
  in_progress: "In progress",
  pending: "Waiting on you",
  resolved: "Resolved",
  closed: "Closed",
};

export type StatusTone = "active" | "attention" | "done";

export function statusTone(status: CustomerStatus): StatusTone {
  if (status === "pending") return "attention";
  if (status === "resolved" || status === "closed") return "done";
  return "active";
}

export type TicketTab = "active" | "resolved" | "all";

export const TABS: readonly { id: TicketTab; label: string; statuses: CustomerStatus[] }[] = [
  { id: "active", label: "Active", statuses: ["open", "in_progress", "pending"] },
  { id: "resolved", label: "Resolved", statuses: ["resolved", "closed"] },
  { id: "all", label: "All", statuses: ["open", "in_progress", "pending", "resolved", "closed"] },
];

export function tabStatuses(tab: TicketTab): CustomerStatus[] {
  return TABS.find((item) => item.id === tab)?.statuses ?? [];
}

/**
 * The statuses to request: one status picked inside the tab, else the tab's set ("All" sends
 * none, which the API reads as every status).
 */
export function statusFilter(tab: TicketTab, picked: CustomerStatus | ""): CustomerStatus[] {
  const allowed = tabStatuses(tab);
  if (picked && allowed.includes(picked)) return [picked];
  return tab === "all" ? [] : allowed;
}

const DATE_TIME = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

export function formatDateTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : DATE_TIME.format(date);
}

export function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : DATE.format(date);
}

export interface TimelineStep {
  key: "created" | "resolved" | "closed";
  label: string;
  at: string;
}

/**
 * The customer-visible timeline (D3): built from the ticket's own dates only, never from the
 * internal event history. A reopened ticket has no resolved date until it is resolved again.
 */
export function timeline(ticket: Pick<CustomerTicket, "created_at" | "resolved_at" | "closed_at">) {
  const steps: TimelineStep[] = [{ key: "created", label: "Submitted", at: ticket.created_at }];
  if (ticket.resolved_at)
    steps.push({ key: "resolved", label: "Resolved", at: ticket.resolved_at });
  if (ticket.closed_at) steps.push({ key: "closed", label: "Closed", at: ticket.closed_at });
  return steps;
}

export interface ErrorView {
  message: string;
  requestId: string | null;
  /** Server messages for named fields (`subject`, `files`, ...). */
  fields: Record<string, string>;
}

function fieldName(loc: (string | number)[]): string | null {
  const [where, name] = loc;
  if (where !== "body" || typeof name !== "string") return null;
  return name;
}

/** A message for a failed portal request. Server details are shown: they never echo input. */
export function describeError(error: unknown, fallback = "Something went wrong."): ErrorView {
  if (!(error instanceof ApiError)) {
    return { message: `${fallback} Please try again.`, requestId: null, fields: {} };
  }
  const base = { requestId: error.requestId, fields: {} as Record<string, string> };
  if (error.kind === "network") {
    return { ...base, message: "Could not reach the server. Check your connection and try again." };
  }
  if (error.status === 429) {
    const wait = error.retryAfterSeconds;
    return {
      ...base,
      message: wait
        ? `Too many requests. Try again in ${wait} s.`
        : "Too many requests. Wait a moment and try again.",
    };
  }
  if (error.status === 413) {
    return {
      ...base,
      message: error.detail ?? "The files are too large (5 MB each, 9 MB in total).",
    };
  }
  if (error.status === 404) {
    return { ...base, message: "This ticket was not found." };
  }
  if (error.status === 502 || error.status === 503 || error.status === 504) {
    return {
      ...base,
      message: "The service is temporarily unavailable. Please try again shortly.",
    };
  }
  if (error.status === 422 && error.fieldErrors.length > 0) {
    const fields: Record<string, string> = {};
    const general: string[] = [];
    for (const item of error.fieldErrors) {
      const name = fieldName(item.loc);
      if (name && !(name in fields)) fields[name] = item.msg;
      else if (!name) general.push(item.msg);
    }
    return { ...base, fields, message: general[0] ?? "Please correct the highlighted fields." };
  }
  return { ...base, message: error.detail ?? `${fallback} Please try again.` };
}
