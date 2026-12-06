/**
 * Display rules of the ticket workspace (P4-T2), free of React so they are unit-tested on their
 * own: history wording, who may take or release a ticket, and which failures are conflicts.
 */

import { ApiError } from "@/lib/api/client";
import type {
  CustomerCsat,
  StaffTicket,
  TicketEvent,
  TicketPriority,
  TicketStatus,
} from "@/lib/api/types";
import { PRIORITY_LABELS, STATUS_LABELS } from "@/lib/inbox/query";

/** Names the page knows for ids found in events (events store ids, not names). */
export interface NameBook {
  me: string;
  users: Record<string, string>;
  categories: Record<string, string>;
}

export function nameBook(
  me: { id: string },
  ticket: Pick<StaffTicket, "assignee">,
  events: readonly TicketEvent[],
  categories: readonly { id: string; name: string }[],
): NameBook {
  const users: Record<string, string> = {};
  for (const event of events) if (event.actor) users[event.actor.id] = event.actor.full_name;
  if (ticket.assignee) users[ticket.assignee.id] = ticket.assignee.full_name;
  return {
    me: me.id,
    users,
    categories: Object.fromEntries(categories.map((category) => [category.id, category.name])),
  };
}

function text(value: Record<string, unknown> | null | undefined, key: string): string | null {
  const item = value?.[key];
  return typeof item === "string" ? item : null;
}

function statusLabel(value: string | null): string {
  return value && value in STATUS_LABELS ? STATUS_LABELS[value as TicketStatus] : "unknown";
}

function priorityLabel(value: string | null): string {
  return value && value in PRIORITY_LABELS ? PRIORITY_LABELS[value as TicketPriority] : "unknown";
}

function person(id: string | null, names: NameBook): string {
  if (!id) return "nobody";
  if (id === names.me) return "you";
  return names.users[id] ?? "a team member";
}

function category(id: string | null, names: NameBook): string {
  if (!id) return "none";
  return names.categories[id] ?? "a removed category";
}

export interface EventView {
  /** Who did it ("You", a name, "AI" or "System"). */
  actor: string;
  /** What happened, in a sentence fragment after the actor. */
  summary: string;
  /** A reason or comment recorded with the change. */
  detail: string | null;
}

function linkTarget(event: TicketEvent): string {
  const reference = event.metadata.other_reference;
  return typeof reference === "string" ? reference : "another ticket";
}

function linkKind(event: TicketEvent, article = true): string {
  const related = event.metadata.link_type === "related";
  if (!article) return related ? "related" : "duplicate";
  return related ? "related" : "a duplicate";
}

/** One history entry in words ("changed the status from Open to In progress"). */
export function describeEvent(event: TicketEvent, names: NameBook): EventView {
  const actor = !event.actor
    ? event.actor_type === "ai"
      ? "AI"
      : "System"
    : event.actor.id === names.me
      ? "You"
      : event.actor.full_name;
  const from = event.from_value;
  const to = event.to_value;
  const reason = typeof event.metadata.reason === "string" ? event.metadata.reason : null;
  const view = (summary: string, detail: string | null = null) => ({ actor, summary, detail });

  switch (event.event_type) {
    case "created":
      return view("created the ticket");
    case "status_changed": {
      const change = `from ${statusLabel(text(from, "status"))} to ${statusLabel(text(to, "status"))}`;
      if (event.metadata.trigger === "customer_reply") {
        return view(`replied, which moved the status ${change}`);
      }
      if (event.metadata.trigger === "customer_confirmed") {
        return view("confirmed the resolution, which closed the ticket");
      }
      return view(`changed the status ${change}`, reason);
    }
    case "priority_changed": {
      const change = `from ${priorityLabel(text(from, "priority"))} to ${priorityLabel(text(to, "priority"))}`;
      // P6-T4: an agent accepting the recommended priority.
      if (event.metadata.accepted_suggestion === true) {
        return view(`applied the recommended priority, ${change}`);
      }
      return view(`changed the priority ${change}`);
    }
    case "category_changed": {
      const change = `from ${category(text(from, "category_id"), names)} to ${category(text(to, "category_id"), names)}`;
      // P5-T8: an agent accepting the AI's suggestion, or the AI applying it (auto-apply).
      if (event.metadata.accepted_suggestion === true) {
        return view(`applied the AI's suggested category, ${change}`);
      }
      return view(`changed the category ${change}`);
    }
    case "assigned": {
      const assignee = text(to, "assignee_id");
      if (!assignee) return view(`unassigned ${person(text(from, "assignee_id"), names)}`);
      if (event.actor && assignee === event.actor.id) return view("took the ticket");
      return view(`assigned the ticket to ${person(assignee, names)}`);
    }
    case "escalated":
      return view("escalated the ticket", reason);
    case "reopened":
      return view("reopened the ticket");
    case "feedback_submitted": {
      const rating = to?.rating;
      return view(typeof rating === "number" ? `rated the support ${rating}/5` : "left feedback");
    }
    // P6-T3 ticket links: recorded on both tickets (a rejected suggestion only on this one).
    case "ticket_linked":
      return view(`linked this ticket to ${linkTarget(event)} as ${linkKind(event)}`);
    case "ticket_unlinked":
      return view(`removed the ${linkKind(event, false)} link to ${linkTarget(event)}`);
    case "duplicate_suggestion_rejected":
      return view(`marked ${linkTarget(event)} as not a duplicate`);
    default:
      return view(event.event_type.replaceAll("_", " "));
  }
}

/**
 * The take / release actions (FR-2.8): without `tickets.assign.any` a user may only take an
 * unassigned ticket (or one already theirs) and release their own. The server checks again.
 */
export function assignmentActions(
  ticket: Pick<StaffTicket, "assignee" | "status">,
  me: { id: string },
  permissions: readonly string[],
): { take: boolean; release: boolean } {
  if (ticket.status === "closed") return { take: false, release: false };
  const anyone = permissions.includes("tickets.assign.any");
  const mayAssignSelf = anyone || permissions.includes("tickets.assign.self");
  const current = ticket.assignee?.id ?? null;
  return {
    take: mayAssignSelf && current !== me.id && (anyone || current === null),
    release: current !== null && (anyone || (mayAssignSelf && current === me.id)),
  };
}

/**
 * The "Assign to…" picker (P4-T3, D-P4T3-1): assigning someone else needs `tickets.assign.any`,
 * and the list of staff comes from `GET /users`, which needs `users.manage`. Both are admin
 * permissions today; the server checks the assignment again.
 */
export function mayPickAssignee(
  ticket: Pick<StaffTicket, "status">,
  permissions: readonly string[],
): boolean {
  return (
    ticket.status !== "closed" &&
    permissions.includes("tickets.assign.any") &&
    permissions.includes("users.manage")
  );
}

/** Escalation (FR-2.9, P4-T3): the server says whether the status allows it (D-P4T3-2). */
export function mayEscalate(
  ticket: Pick<StaffTicket, "can_escalate">,
  permissions: readonly string[],
): boolean {
  return ticket.can_escalate && permissions.includes("tickets.escalate");
}

/** The server's limit for an escalation reason (characters, after trimming). */
export const ESCALATION_REASON_MAX = 1000;

/** Why an escalation reason cannot be sent, or null when it can. */
export function escalationReasonProblem(reason: string): string | null {
  const trimmed = reason.trim();
  if (!trimmed) return "Give a reason for the escalation.";
  if (trimmed.length > ESCALATION_REASON_MAX) {
    return `Keep the reason to ${ESCALATION_REASON_MAX.toLocaleString("en")} characters or fewer.`;
  }
  return null;
}

/** Staff whose name or email contains the search text (any case), in the given order. */
export function filterStaff<T extends { full_name: string; email: string }>(
  staff: readonly T[],
  search: string,
): T[] {
  const needle = search.trim().toLocaleLowerCase();
  if (!needle) return [...staff];
  return staff.filter(
    (person) =>
      person.full_name.toLocaleLowerCase().includes(needle) ||
      person.email.toLocaleLowerCase().includes(needle),
  );
}

/** Staff may reply publicly while the ticket is not closed (notes are always allowed). */
export function mayReplyPublicly(status: TicketStatus): boolean {
  return status !== "closed";
}

/**
 * A change refused because of the ticket's current state: someone else changed it (stale
 * version), or the move is no longer allowed (e.g. it was closed meanwhile). The API answers both
 * with 409 `conflict` and a message; the page shows the message and reloads the ticket.
 */
export function isConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409;
}

/**
 * Past CSAT in words (FR-2.12, P4-T3b), as PRODUCT_REQUIREMENTS §6 defines it: the share of
 * ratings that are 4 or 5, the mean rating and how many ratings there are. Null without ratings.
 */
export function csatSummary(csat: Pick<CustomerCsat, "ratings" | "satisfied" | "average">): {
  percent: string;
  detail: string;
} | null {
  if (csat.ratings === 0 || csat.average === null) return null;
  const percent = Math.round((csat.satisfied / csat.ratings) * 100);
  const ratings = csat.ratings === 1 ? "1 rating" : `${csat.ratings.toLocaleString("en")} ratings`;
  return {
    percent: `${percent}%`,
    detail: `${csat.satisfied} of ${ratings} at 4 or 5 · average ${csat.average.toFixed(1)} / 5`,
  };
}
