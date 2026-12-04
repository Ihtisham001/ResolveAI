"use client";

/** TanStack Query hooks of the customer portal (P3-T6). */

import {
  type InfiniteData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { useEffect, useState } from "react";

import type { CustomerTicket, CustomerTicketPage, FeedbackCreate } from "@/lib/api/types";
import { multipartBody, portalApi, type TicketListQuery } from "@/lib/portal/api";

import { usePortalApi } from "./query-provider";

export const portalKeys = {
  all: ["portal"] as const,
  lists: () => [...portalKeys.all, "tickets"] as const,
  list: (query: TicketListQuery) => [...portalKeys.lists(), query] as const,
  ticket: (id: string) => [...portalKeys.all, "ticket", id] as const,
  messages: (id: string) => [...portalKeys.all, "ticket", id, "messages"] as const,
  categories: () => [...portalKeys.all, "categories"] as const,
};

export function useTicketList(query: TicketListQuery) {
  const api = usePortalApi();
  return useInfiniteQuery<
    CustomerTicketPage,
    Error,
    InfiniteData<CustomerTicketPage>,
    ReturnType<typeof portalKeys.list>,
    string | null
  >({
    queryKey: portalKeys.list(query),
    queryFn: ({ pageParam }) => portalApi.listTickets(api, query, pageParam),
    initialPageParam: null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
}

export function useTicket(ticketId: string) {
  const api = usePortalApi();
  return useQuery({
    queryKey: portalKeys.ticket(ticketId),
    queryFn: () => portalApi.getTicket(api, ticketId),
  });
}

export function useMessages(ticketId: string) {
  const api = usePortalApi();
  return useQuery({
    queryKey: portalKeys.messages(ticketId),
    queryFn: () => portalApi.listMessages(api, ticketId),
  });
}

export function useCategories() {
  const api = usePortalApi();
  return useQuery({
    queryKey: portalKeys.categories(),
    queryFn: () => portalApi.categories(api),
    staleTime: 5 * 60_000,
  });
}

export interface NewTicket {
  subject: string;
  description: string;
  category_id: string;
  files: File[];
}

export function useCreateTicket() {
  const api = usePortalApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ files, category_id, ...text }: NewTicket) => {
      const fields: Record<string, string> = { ...text };
      if (category_id) fields.category_id = category_id;
      return portalApi.createTicket(api, multipartBody(fields, files));
    },
    onSuccess: (ticket) => {
      queries.setQueryData(portalKeys.ticket(ticket.id), ticket);
      void queries.invalidateQueries({ queryKey: portalKeys.lists() });
    },
  });
}

/** After a change to a ticket: show its new state, refresh its conversation and the lists. */
function useTicketChanged(ticketId: string) {
  const queries = useQueryClient();
  return (ticket?: CustomerTicket) => {
    if (ticket) queries.setQueryData(portalKeys.ticket(ticketId), ticket);
    else void queries.invalidateQueries({ queryKey: portalKeys.ticket(ticketId), exact: true });
    void queries.invalidateQueries({ queryKey: portalKeys.messages(ticketId) });
    void queries.invalidateQueries({ queryKey: portalKeys.lists() });
  };
}

export function useReply(ticketId: string) {
  const api = usePortalApi();
  const changed = useTicketChanged(ticketId);
  return useMutation({
    mutationFn: ({ body, files }: { body: string; files: File[] }) =>
      portalApi.reply(api, ticketId, multipartBody({ body }, files)),
    // A reply can move the ticket (Waiting on you -> In progress): reload it too. A refused
    // reply (e.g. the ticket was resolved meanwhile) also reloads it, to show the current state.
    onSettled: () => changed(),
  });
}

export function useReopen(ticketId: string) {
  const api = usePortalApi();
  const changed = useTicketChanged(ticketId);
  return useMutation({
    mutationFn: (message: string) => portalApi.reopen(api, ticketId, message),
    onSuccess: (ticket) => changed(ticket),
    onError: () => changed(),
  });
}

export function useConfirmResolved(ticketId: string) {
  const api = usePortalApi();
  const changed = useTicketChanged(ticketId);
  return useMutation({
    mutationFn: () => portalApi.close(api, ticketId),
    onSuccess: (ticket) => changed(ticket),
    onError: () => changed(),
  });
}

export function useRate(ticketId: string) {
  const api = usePortalApi();
  const changed = useTicketChanged(ticketId);
  return useMutation({
    mutationFn: (feedback: FeedbackCreate) => portalApi.rate(api, ticketId, feedback),
    onSettled: () => changed(),
  });
}

export function useDownload() {
  const api = usePortalApi();
  return useMutation({
    mutationFn: async ({ id, filename }: { id: string; filename: string }) => {
      const blob = await portalApi.downloadAttachment(api, id);
      saveBlob(blob, filename);
    },
  });
}

/** Save a downloaded file under its original name; the object URL is released right after. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.rel = "noopener";
    link.style.display = "none";
    document.body.append(link);
    link.click();
    link.remove();
  } finally {
    // Revoke after the click has been handled (the download keeps its own reference).
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

/** `value`, once it has stopped changing for `delayMs` (search as you type). */
export function useDebounced<T>(value: T, delayMs: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);
  return settled;
}
