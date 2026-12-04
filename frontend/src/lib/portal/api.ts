/**
 * Customer portal API calls (P3-T6). Every call goes through an `ApiFetch` supplied by the caller
 * (the session client in the app, a fake in tests), so tokens never pass through this module.
 * The backend decides what a customer may see: these functions only build requests.
 */

import type { ApiFetch } from "@/lib/api/client";
import type {
  CategoryRef,
  CustomerMessage,
  CustomerMessagePage,
  CustomerSort,
  CustomerStatus,
  CustomerTicket,
  CustomerTicketPage,
  FeedbackCreate,
  FeedbackOut,
} from "@/lib/api/types";

export const PAGE_SIZE = 20;
const MESSAGE_PAGE_SIZE = 100; // the API's maximum
const MAX_MESSAGE_PAGES = 50; // 5,000 messages: far beyond any real conversation

export interface TicketListQuery {
  statuses: readonly CustomerStatus[];
  /** Search text; sent only when it has at least 2 characters (the API's minimum). */
  q: string;
  sort: CustomerSort;
}

export function ticketListPath(query: TicketListQuery, cursor: string | null): string {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE), sort: query.sort });
  for (const status of query.statuses) params.append("status", status);
  const q = query.q.trim();
  if (q.length >= 2) params.set("q", q.slice(0, 200));
  if (cursor) params.set("cursor", cursor);
  return `/portal/tickets?${params.toString()}`;
}

/** Ticket ids are UUIDs: anything else never reaches the API (and its path). */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isTicketId(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

function ticketPath(ticketId: string, suffix = ""): string {
  if (!isTicketId(ticketId)) throw new TypeError("not a ticket id");
  return `/portal/tickets/${ticketId}${suffix}`;
}

export const portalApi = {
  listTickets: (api: ApiFetch, query: TicketListQuery, cursor: string | null) =>
    api<CustomerTicketPage>(ticketListPath(query, cursor)),

  getTicket: (api: ApiFetch, ticketId: string) => api<CustomerTicket>(ticketPath(ticketId)),

  /** The whole public conversation, oldest first (follows the cursor to the end). */
  async listMessages(api: ApiFetch, ticketId: string): Promise<CustomerMessage[]> {
    const messages: CustomerMessage[] = [];
    let cursor: string | null = null;
    for (let page = 0; page < MAX_MESSAGE_PAGES; page += 1) {
      const params = new URLSearchParams({ limit: String(MESSAGE_PAGE_SIZE) });
      if (cursor) params.set("cursor", cursor);
      const body: CustomerMessagePage = await api<CustomerMessagePage>(
        `${ticketPath(ticketId, "/messages")}?${params.toString()}`,
      );
      messages.push(...body.items);
      cursor = body.next_cursor;
      if (!cursor) break;
    }
    return messages;
  },

  categories: (api: ApiFetch) => api<CategoryRef[]>("/portal/categories"),

  createTicket: (api: ApiFetch, form: FormData) =>
    api<CustomerTicket>("/portal/tickets", { method: "POST", body: form }),

  reply: (api: ApiFetch, ticketId: string, form: FormData) =>
    api<CustomerMessage>(ticketPath(ticketId, "/messages"), { method: "POST", body: form }),

  reopen: (api: ApiFetch, ticketId: string, message: string) =>
    api<CustomerTicket>(ticketPath(ticketId, "/reopen"), { method: "POST", body: { message } }),

  close: (api: ApiFetch, ticketId: string) =>
    api<CustomerTicket>(ticketPath(ticketId, "/close"), { method: "POST" }),

  rate: (api: ApiFetch, ticketId: string, feedback: FeedbackCreate) =>
    api<FeedbackOut>(ticketPath(ticketId, "/feedback"), { method: "POST", body: feedback }),

  downloadAttachment(api: ApiFetch, attachmentId: string): Promise<Blob> {
    if (!isTicketId(attachmentId)) throw new TypeError("not an attachment id");
    return api<Blob>(`/portal/attachments/${attachmentId}/download`, { responseType: "blob" });
  },
};

/** A multipart body: the text fields, then up to five `files` parts. */
export function multipartBody(fields: Record<string, string>, files: readonly File[]): FormData {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields)) form.append(name, value);
  for (const file of files) form.append("files", file, file.name);
  return form;
}
