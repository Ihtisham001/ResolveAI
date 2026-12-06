/**
 * Ticket workspace API calls (P4-T2). Like the portal's and the inbox's, every call goes through
 * an `ApiFetch` from the caller. Changes send the version the page last saw as `If-Match`; a
 * stale one is answered with 409 (shown as a conflict, never retried silently).
 */

import type { ApiFetch } from "@/lib/api/client";
import type {
  CustomerProfile,
  LinkType,
  RerunQueued,
  SimilarTickets,
  TicketLink,
  TicketLinks,
  TicketAiAnalyses,
  StaffMessage,
  StaffStatusTarget,
  StaffTicket,
  StaffTicketPage,
  TicketEvent,
  TicketPriority,
} from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

const PAGE_SIZE = 100; // the API's maximum
const MAX_PAGES = 50; // 5,000 entries: far beyond any real ticket

export type LinkDecision = {
  kind: "confirm" | "reject";
  target: string;
  linkType: LinkType;
  origin: "suggestion" | "manual";
};

function ticketPath(ticketId: string, suffix = ""): string {
  if (!isUuid(ticketId)) throw new TypeError("not a ticket id");
  return `/tickets/${ticketId}${suffix}`;
}

function ifMatch(version: number): Record<string, string> {
  return { "If-Match": `"${version}"` };
}

/** Every page of a list, oldest first (follows the cursor to the end). */
async function allPages<T>(api: ApiFetch, path: string): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
    if (cursor) params.set("cursor", cursor);
    const body: { items: T[]; next_cursor: string | null } = await api(
      `${path}?${params.toString()}`,
    );
    items.push(...body.items);
    cursor = body.next_cursor;
    if (!cursor) break;
  }
  return items;
}

export interface TicketChanges {
  priority?: TicketPriority;
  /** A category id, or null to clear it. */
  category_id?: string | null;
}

/** Who a ticket is assigned to: the caller (`"me"`), a staff member's id, or nobody. */
export type Assignee = "me" | string | null;

export const workspaceApi = {
  getTicket: (api: ApiFetch, ticketId: string) => api<StaffTicket>(ticketPath(ticketId)),

  listMessages: (api: ApiFetch, ticketId: string) =>
    allPages<StaffMessage>(api, ticketPath(ticketId, "/messages")),

  listEvents: (api: ApiFetch, ticketId: string) =>
    allPages<TicketEvent>(api, ticketPath(ticketId, "/events")),

  changeStatus: (api: ApiFetch, ticket: StaffTicket, status: StaffStatusTarget) =>
    api<StaffTicket>(ticketPath(ticket.id, "/status"), {
      method: "POST",
      body: { status },
      headers: ifMatch(ticket.version),
    }),

  update: (api: ApiFetch, ticket: StaffTicket, changes: TicketChanges) =>
    api<StaffTicket>(ticketPath(ticket.id), {
      method: "PATCH",
      body: changes,
      headers: ifMatch(ticket.version),
    }),

  /** `"me"`, a staff member's id (needs `tickets.assign.any`, P4-T3), or null to unassign. */
  assign(api: ApiFetch, ticket: StaffTicket, assignee: Assignee): Promise<StaffTicket> {
    if (assignee !== null && assignee !== "me" && !isUuid(assignee)) {
      throw new TypeError("not a user id");
    }
    return api<StaffTicket>(ticketPath(ticket.id, "/assign"), {
      method: "POST",
      body: { assignee_id: assignee },
      headers: ifMatch(ticket.version),
    });
  },

  /** FR-2.9 (P4-T3): needs a reason; the server notifies the organisation's admins. */
  escalate: (api: ApiFetch, ticket: StaffTicket, reason: string) =>
    api<StaffTicket>(ticketPath(ticket.id, "/escalate"), {
      method: "POST",
      body: { reason },
      headers: ifMatch(ticket.version),
    }),

  /** A public reply or an internal note, with optional files (multipart). */
  addMessage: (api: ApiFetch, ticketId: string, form: FormData) =>
    api<StaffMessage>(ticketPath(ticketId, "/messages"), { method: "POST", body: form }),

  downloadAttachment(api: ApiFetch, attachmentId: string): Promise<Blob> {
    if (!isUuid(attachmentId)) throw new TypeError("not an attachment id");
    return api<Blob>(`/attachments/${attachmentId}/download`, { responseType: "blob" });
  },

  /** P5-T8: the latest analysis (`state: "pending"` until the worker has stored one). */
  getAiAnalysis: (api: ApiFetch, ticketId: string) =>
    api<TicketAiAnalyses>(ticketPath(ticketId, "/ai-analysis")),

  /** P5-T8: queue a new analysis; earlier ones are kept. */
  rerunAiAnalysis: (api: ApiFetch, ticketId: string) =>
    api<RerunQueued>(ticketPath(ticketId, "/ai-analysis/rerun"), { method: "POST" }),

  /** P5-T8: accept an analysis's suggested category (recorded as the agent's change). */
  applyAiAnalysis(api: ApiFetch, ticket: StaffTicket, analysisId: string): Promise<StaffTicket> {
    if (!isUuid(analysisId)) throw new TypeError("not an analysis id");
    return api<StaffTicket>(ticketPath(ticket.id, "/ai-analysis/apply"), {
      method: "POST",
      body: { analysis_id: analysisId },
      headers: ifMatch(ticket.version),
    });
  },

  /** P6-T4: accept the recommended priority the agent saw (409 if it has changed since). */
  applyAiPriority(
    api: ApiFetch,
    ticket: StaffTicket,
    analysisId: string,
    level: TicketPriority,
  ): Promise<StaffTicket> {
    if (!isUuid(analysisId)) throw new TypeError("not an analysis id");
    return api<StaffTicket>(ticketPath(ticket.id, "/ai-analysis/apply-priority"), {
      method: "POST",
      body: { analysis_id: analysisId, level },
      headers: ifMatch(ticket.version),
    });
  },

  /** P6-T3: the organisation's most similar tickets (default 5), with possible-duplicate hints. */
  getSimilar: (api: ApiFetch, ticketId: string) =>
    api<SimilarTickets>(ticketPath(ticketId, "/similar")),

  /** P6-T3: the ticket's confirmed links (either direction). */
  getLinks: (api: ApiFetch, ticketId: string) => api<TicketLinks>(ticketPath(ticketId, "/links")),

  /**
   * P6-T3: confirm a link, or record "not linked" (rejects a suggestion / removes a link).
   * Neither closes, merges or changes a ticket.
   */
  decideLink(api: ApiFetch, ticketId: string, decision: LinkDecision): Promise<TicketLink> {
    if (!isUuid(decision.target)) throw new TypeError("not a ticket id");
    const confirm = decision.kind === "confirm";
    return api<TicketLink>(ticketPath(ticketId, confirm ? "/links" : "/links/reject"), {
      method: "POST",
      body: confirm
        ? {
            target_ticket_id: decision.target,
            link_type: decision.linkType,
            origin: decision.origin,
          }
        : { target_ticket_id: decision.target, link_type: decision.linkType },
    });
  },

  /** FR-2.12 (P4-T3b): contact details, ticket counts and past CSAT. */
  getCustomer(api: ApiFetch, customerId: string): Promise<CustomerProfile> {
    if (!isUuid(customerId)) throw new TypeError("not a customer id");
    return api<CustomerProfile>(`/customers/${customerId}`);
  },

  /** A customer's latest tickets, newest first (the inbox list, filtered by customer). */
  customerTickets(api: ApiFetch, customerId: string, limit: number): Promise<StaffTicketPage> {
    if (!isUuid(customerId)) throw new TypeError("not a customer id");
    const params = new URLSearchParams({ customer_id: customerId, limit: String(limit) });
    return api<StaffTicketPage>(`/tickets?${params.toString()}`);
  },
};
