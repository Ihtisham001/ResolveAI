/**
 * Agent inbox state (P4-T1), free of React so it is unit-tested on its own: the built-in views
 * (D-P4T1-1), the filters, their URL form (`/app/inbox?view=mine&priority=high`) and the API
 * request they make (`GET /tickets`). The URL is the only store of the inbox state, so a filtered
 * inbox can be bookmarked and the back button works. Anything invalid in the URL is dropped,
 * never sent to the API.
 */

import type { StaffSort, TicketPriority, TicketStatus } from "@/lib/api/types";

export const PAGE_SIZE = 25;

export const STATUSES: readonly TicketStatus[] = [
  "open",
  "in_progress",
  "pending",
  "escalated",
  "resolved",
  "closed",
];

export const PRIORITIES: readonly TicketPriority[] = ["critical", "high", "medium", "low"];

/** Staff wording: unlike the portal, Pending and Escalated are shown as they are. */
export const STATUS_LABELS: Record<TicketStatus, string> = {
  open: "Open",
  in_progress: "In progress",
  pending: "Pending",
  escalated: "Escalated",
  resolved: "Resolved",
  closed: "Closed",
};

export const PRIORITY_LABELS: Record<TicketPriority, string> = {
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
};

/**
 * Default: the next SLA due time first (PRODUCT_REQUIREMENTS US-A1, Phase 9). Tickets without a
 * pending SLA target follow, oldest first.
 */
export const DEFAULT_SORT: StaffSort = "sla_due";

export const SORTS: readonly { value: StaffSort; label: string }[] = [
  { value: "sla_due", label: "SLA due soonest" },
  { value: "-sla_due", label: "SLA due latest" },
  { value: "-priority", label: "Highest priority" },
  { value: "priority", label: "Lowest priority" },
  { value: "-updated_at", label: "Recently updated" },
  { value: "updated_at", label: "Least recently updated" },
  { value: "-created_at", label: "Newest first" },
  { value: "created_at", label: "Oldest first" },
];

const NOT_CLOSED: readonly TicketStatus[] = STATUSES.filter((status) => status !== "closed");

export type InboxView = "mine" | "unassigned" | "at_risk" | "breaching" | "escalated" | "all";
export type SlaFilter = "at_risk" | "breached";

export interface ViewDefinition {
  id: InboxView;
  label: string;
  /** Assignee fixed by the view (the assignee filter is then not offered). */
  assignee: "me" | "none" | null;
  /** Statuses fixed by the view (the status filter is then not offered). */
  fixedStatuses: readonly TicketStatus[] | null;
  /** Statuses used while the status filter is empty. */
  defaultStatuses: readonly TicketStatus[];
  /** SLA state fixed by the view (P9-T2). */
  sla?: SlaFilter;
}

/**
 * Built-in views (PRODUCT_REQUIREMENTS US-A1, UI spec §2.3). "At risk": the next SLA target has
 * used 80 % of its time; "Breaching": it is overdue (P9-T2).
 */
export const VIEWS: readonly ViewDefinition[] = [
  { id: "mine", label: "Mine", assignee: "me", fixedStatuses: null, defaultStatuses: NOT_CLOSED },
  {
    id: "unassigned",
    label: "Unassigned",
    assignee: "none",
    fixedStatuses: null,
    defaultStatuses: NOT_CLOSED,
  },
  {
    id: "at_risk",
    label: "At risk",
    assignee: null,
    fixedStatuses: null,
    defaultStatuses: NOT_CLOSED,
    sla: "at_risk",
  },
  {
    id: "breaching",
    label: "Breaching",
    assignee: null,
    fixedStatuses: null,
    defaultStatuses: NOT_CLOSED,
    sla: "breached",
  },
  {
    id: "escalated",
    label: "Escalated",
    assignee: null,
    fixedStatuses: ["escalated"],
    defaultStatuses: ["escalated"],
  },
  { id: "all", label: "All", assignee: null, fixedStatuses: null, defaultStatuses: [] },
];

export const DEFAULT_VIEW: InboxView = "mine";

export function viewDefinition(view: InboxView): ViewDefinition {
  return VIEWS.find((item) => item.id === view) ?? VIEWS[0];
}

/** "any", "me", "none" or a staff member's id. */
export type AssigneeFilter = "any" | "me" | "none" | (string & {});

/** A calendar day, `YYYY-MM-DD` (the value of `<input type="date">`). */
export type Day = string;

export interface InboxState {
  view: InboxView;
  statuses: TicketStatus[];
  priorities: TicketPriority[];
  categoryId: string;
  assignee: AssigneeFilter;
  createdFrom: Day;
  createdTo: Day;
  updatedFrom: Day;
  updatedTo: Day;
  /** Search text as typed (sent only with 2+ characters). */
  q: string;
  sort: StaffSort;
}

export const EMPTY_FILTERS: Omit<InboxState, "view"> = {
  statuses: [],
  priorities: [],
  categoryId: "",
  assignee: "any",
  createdFrom: "",
  createdTo: "",
  updatedFrom: "",
  updatedTo: "",
  q: "",
  sort: DEFAULT_SORT,
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
const MAX_Q = 200;

export function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

/** A real calendar day (`2026-02-30` is not). */
export function isDay(value: unknown): value is Day {
  if (typeof value !== "string") return false;
  const match = DAY.exec(value);
  if (!match) return false;
  const [year, month, day] = match.slice(1).map(Number);
  const date = new Date(year, month - 1, day);
  return date.getFullYear() === year && date.getMonth() === month - 1 && date.getDate() === day;
}

function oneOf<T extends string>(allowed: readonly T[], value: string | null): T | null {
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

function distinct<T extends string>(allowed: readonly T[], values: readonly string[]): T[] {
  // Kept in the allowlist's order, so the same filter always gives the same URL and cache key.
  return allowed.filter((item) => values.includes(item));
}

/** The inbox state in a URL; invalid or unknown values are dropped. */
export function parseInboxParams(params: URLSearchParams): InboxState {
  const view = oneOf(
    VIEWS.map((item) => item.id),
    params.get("view"),
  );
  const assignee = params.get("assignee");
  const day = (name: string) => {
    const value = params.get(name);
    return isDay(value) ? value : "";
  };
  return {
    view: view ?? DEFAULT_VIEW,
    statuses: distinct(STATUSES, params.getAll("status")),
    priorities: distinct(PRIORITIES, params.getAll("priority")),
    categoryId: isUuid(params.get("category")) ? (params.get("category") as string) : "",
    assignee:
      assignee === "me" || assignee === "none" || isUuid(assignee) ? (assignee as string) : "any",
    createdFrom: day("created_from"),
    createdTo: day("created_to"),
    updatedFrom: day("updated_from"),
    updatedTo: day("updated_to"),
    q: (params.get("q") ?? "").slice(0, MAX_Q),
    sort:
      oneOf(
        SORTS.map((item) => item.value),
        params.get("sort"),
      ) ?? DEFAULT_SORT,
  };
}

/** The URL query of a state: only what differs from the defaults (short, shareable links). */
export function inboxSearch(state: InboxState): string {
  const params = new URLSearchParams({ view: state.view });
  for (const status of distinct(STATUSES, state.statuses)) params.append("status", status);
  for (const priority of distinct(PRIORITIES, state.priorities))
    params.append("priority", priority);
  if (isUuid(state.categoryId)) params.set("category", state.categoryId);
  if (state.assignee !== "any") params.set("assignee", state.assignee);
  if (state.createdFrom) params.set("created_from", state.createdFrom);
  if (state.createdTo) params.set("created_to", state.createdTo);
  if (state.updatedFrom) params.set("updated_from", state.updatedFrom);
  if (state.updatedTo) params.set("updated_to", state.updatedTo);
  if (state.q) params.set("q", state.q.slice(0, MAX_Q));
  if (state.sort !== DEFAULT_SORT) params.set("sort", state.sort);
  return params.toString();
}

/** True if any filter beyond the view itself is set (for the "filtered empty" state). */
export function hasFilters(state: InboxState): boolean {
  const view = viewDefinition(state.view);
  return (
    (view.fixedStatuses === null && state.statuses.length > 0) ||
    state.priorities.length > 0 ||
    state.categoryId !== "" ||
    (view.assignee === null && state.assignee !== "any") ||
    state.createdFrom !== "" ||
    state.createdTo !== "" ||
    state.updatedFrom !== "" ||
    state.updatedTo !== "" ||
    searchText(state.q) !== ""
  );
}

/** The search text the API receives: trimmed, 2-200 characters, otherwise none. */
export function searchText(q: string): string {
  const text = q.trim().slice(0, MAX_Q);
  return text.length >= 2 ? text : "";
}

/** The start of a local calendar day, as an instant with its time zone (the API requires one). */
export function dayStart(day: Day): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(year, month - 1, date).toISOString();
}

/** The start of the following local day: date ranges are half-open, `[from, to)`. */
export function dayAfter(day: Day): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(year, month - 1, date + 1).toISOString();
}

/** What a view and its filters ask the API for. */
export interface InboxQuery {
  statuses: TicketStatus[];
  priorities: TicketPriority[];
  categoryId: string;
  /** "me", "none", a staff id, or "" for anyone. */
  assignee: string;
  createdFrom: string;
  createdTo: string;
  updatedFrom: string;
  updatedTo: string;
  q: string;
  sort: StaffSort;
  sla: SlaFilter | "";
}

export function inboxQuery(state: InboxState): InboxQuery {
  const view = viewDefinition(state.view);
  const statuses = view.fixedStatuses
    ? [...view.fixedStatuses]
    : state.statuses.length > 0
      ? distinct(STATUSES, state.statuses)
      : [...view.defaultStatuses];
  const assignee = view.assignee ?? (state.assignee === "any" ? "" : state.assignee);
  // A reversed range (shown as a problem in the page) is left out rather than sent.
  const range = (from: Day, to: Day) =>
    rangeProblem(from, to)
      ? { from: "", to: "" }
      : { from: isDay(from) ? dayStart(from) : "", to: isDay(to) ? dayAfter(to) : "" };
  const created = range(state.createdFrom, state.createdTo);
  const updated = range(state.updatedFrom, state.updatedTo);
  return {
    statuses,
    priorities: distinct(PRIORITIES, state.priorities),
    categoryId: isUuid(state.categoryId) ? state.categoryId : "",
    assignee: assignee === "me" || assignee === "none" || isUuid(assignee) ? assignee : "",
    createdFrom: created.from,
    createdTo: created.to,
    updatedFrom: updated.from,
    updatedTo: updated.to,
    q: searchText(state.q),
    sort: state.sort,
    sla: view.sla ?? "",
  };
}

/** `GET /tickets` for one page of the inbox. */
export function inboxListPath(query: InboxQuery, cursor: string | null): string {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE), sort: query.sort });
  for (const status of query.statuses) params.append("status", status);
  for (const priority of query.priorities) params.append("priority", priority);
  if (query.categoryId) params.set("category_id", query.categoryId);
  if (query.assignee) params.set("assignee_id", query.assignee);
  if (query.createdFrom) params.set("created_from", query.createdFrom);
  if (query.createdTo) params.set("created_to", query.createdTo);
  if (query.updatedFrom) params.set("updated_from", query.updatedFrom);
  if (query.updatedTo) params.set("updated_to", query.updatedTo);
  if (query.q) params.set("q", query.q);
  if (query.sla) params.set("sla", query.sla);
  if (cursor) params.set("cursor", cursor);
  return `/tickets?${params.toString()}`;
}

/** A date range whose end is before its start: shown in the page, never sent. */
export function rangeProblem(from: Day, to: Day): string | null {
  if (isDay(from) && isDay(to) && to < from) return "The end date is before the start date.";
  return null;
}
