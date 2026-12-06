"use client";

/** TanStack Query hooks of the ticket workspace (P4-T2). */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import { inboxKeys } from "@/components/inbox/hooks";
import { saveBlob } from "@/components/portal/hooks";
import { ApiError } from "@/lib/api/client";
import type { StaffStatusTarget, StaffTicket, TicketPriority } from "@/lib/api/types";
import { multipartBody } from "@/lib/portal/api";
import {
  type Assignee,
  type LinkDecision,
  type TicketChanges,
  workspaceApi,
} from "@/lib/workspace/api";
import { type AiWait, awaitingAnalysis } from "@/lib/workspace/ai";
import { assistantApi } from "@/lib/workspace/assistant";
import { isConflict } from "@/lib/workspace/format";

export const workspaceKeys = {
  ticket: (id: string) => [...inboxKeys.all, "ticket", id] as const,
  messages: (id: string) => [...inboxKeys.all, "ticket", id, "messages"] as const,
  events: (id: string) => [...inboxKeys.all, "ticket", id, "events"] as const,
  // P4-T3b: under the inbox lists, so any ticket change refreshes a customer's counts and list.
  customer: (id: string) => [...inboxKeys.lists(), "customer", id] as const,
  customerTickets: (id: string) => [...inboxKeys.lists(), "customer", id, "tickets"] as const,
  // P5-T8: under the ticket, so any ticket change also refreshes the panel's "applied" state.
  ai: (id: string) => [...inboxKeys.all, "ticket", id, "ai"] as const,
  // P6-T3: under the ticket as well; a link decision refreshes both tickets' lists and history.
  similar: (id: string) => [...inboxKeys.all, "ticket", id, "similar"] as const,
  links: (id: string) => [...inboxKeys.all, "ticket", id, "links"] as const,
};

/** P6-T3: how often, and for how long, the similar list asks again while not yet embedded. */
export const SIMILAR_POLL_MS = 3_000;
export const SIMILAR_WAIT_LIMIT_MS = 60_000;

/** How often the AI panel asks again while an analysis is awaited. */
export const AI_POLL_MS = 3_000;

/** Tickets the customer panel lists (newest first); the profile's counts give the total. */
export const CUSTOMER_TICKETS_SHOWN = 5;

export function useStaffTicket(ticketId: string) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.ticket(ticketId),
    queryFn: () => workspaceApi.getTicket(api, ticketId),
  });
}

export function useCustomerProfile(customerId: string) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.customer(customerId),
    queryFn: () => workspaceApi.getCustomer(api, customerId),
  });
}

export function useCustomerTickets(customerId: string) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.customerTickets(customerId),
    // One more than shown, so the current ticket can be left out and five others still shown.
    queryFn: () => workspaceApi.customerTickets(api, customerId, CUSTOMER_TICKETS_SHOWN + 1),
  });
}

export function useStaffMessages(ticketId: string) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.messages(ticketId),
    queryFn: () => workspaceApi.listMessages(api, ticketId),
  });
}

export function useTicketEvents(ticketId: string) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.events(ticketId),
    queryFn: () => workspaceApi.listEvents(api, ticketId),
  });
}

/**
 * After a change: show the ticket the server returned, refresh its history and the inbox lists.
 * After a refusal (409): reload the ticket, so the page shows what changed. An assignee refused
 * as invalid (422: disabled meanwhile) also reloads the staff list the picker offers.
 */
function useTicketChanged(ticketId: string) {
  const queries = useQueryClient();
  return {
    changed(ticket: StaffTicket) {
      queries.setQueryData(workspaceKeys.ticket(ticketId), ticket);
      void queries.invalidateQueries({ queryKey: workspaceKeys.events(ticketId) });
      void queries.invalidateQueries({ queryKey: inboxKeys.lists() });
    },
    refused(error: unknown, action: TicketAction) {
      if (action.kind === "assign" && error instanceof ApiError && error.status === 422) {
        void queries.invalidateQueries({ queryKey: inboxKeys.staff() });
        return;
      }
      if (!isConflict(error)) return;
      void queries.invalidateQueries({ queryKey: workspaceKeys.ticket(ticketId), exact: true });
      void queries.invalidateQueries({ queryKey: workspaceKeys.events(ticketId) });
    },
  };
}

/** One mutation for every versioned ticket change, so the page shows one outcome at a time. */
export type TicketAction =
  | { kind: "status"; status: StaffStatusTarget }
  | { kind: "update"; changes: TicketChanges }
  | { kind: "assign"; assignee: Assignee }
  | { kind: "escalate"; reason: string }
  | { kind: "applyAi"; analysisId: string }
  | { kind: "applyPriority"; analysisId: string; level: TicketPriority };

export function useTicketAction(ticket: StaffTicket | undefined) {
  const api = useApi();
  const { changed, refused } = useTicketChanged(ticket?.id ?? "");
  return useMutation({
    mutationFn: (action: TicketAction) => {
      if (!ticket) throw new Error("ticket not loaded");
      if (action.kind === "status") return workspaceApi.changeStatus(api, ticket, action.status);
      if (action.kind === "update") return workspaceApi.update(api, ticket, action.changes);
      if (action.kind === "escalate") return workspaceApi.escalate(api, ticket, action.reason);
      if (action.kind === "applyAi") {
        return workspaceApi.applyAiAnalysis(api, ticket, action.analysisId);
      }
      if (action.kind === "applyPriority") {
        return workspaceApi.applyAiPriority(api, ticket, action.analysisId, action.level);
      }
      return workspaceApi.assign(api, ticket, action.assignee);
    },
    onSuccess: changed,
    onError: refused,
  });
}

export function useAddMessage(ticketId: string) {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({
      body,
      visibility,
      files,
    }: {
      body: string;
      visibility: "public" | "internal";
      files: File[];
    }) => workspaceApi.addMessage(api, ticketId, multipartBody({ body, visibility }, files)),
    // A first public reply sets first_response_at, and a refused one (ticket closed meanwhile)
    // should show the current state: reload the ticket and its conversation either way.
    onSettled: () => {
      void queries.invalidateQueries({ queryKey: workspaceKeys.messages(ticketId) });
      void queries.invalidateQueries({ queryKey: workspaceKeys.ticket(ticketId), exact: true });
      void queries.invalidateQueries({ queryKey: inboxKeys.lists() });
    },
  });
}

export function useStaffDownload() {
  const api = useApi();
  return useMutation({
    mutationFn: async ({ id, filename }: { id: string; filename: string }) => {
      saveBlob(await workspaceApi.downloadAttachment(api, id), filename);
    },
  });
}

/**
 * P5-T8: the ticket's latest analysis. While one is awaited (none stored yet, or a re-run was just
 * queued) the panel asks again every few seconds, for up to a minute from `wait.since`; after that
 * "Retry analysis" is the way forward.
 */
export function useAiAnalysis(ticketId: string, enabled: boolean, wait: AiWait) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.ai(ticketId),
    queryFn: () => workspaceApi.getAiAnalysis(api, ticketId),
    enabled,
    refetchInterval: (query) =>
      awaitingAnalysis(query.state.data, wait, Date.now()) ? AI_POLL_MS : false,
  });
}

export function useRerunAnalysis(ticketId: string) {
  const api = useApi();
  return useMutation({ mutationFn: () => workspaceApi.rerunAiAnalysis(api, ticketId) });
}

/**
 * P6-T3: the most similar tickets. While the ticket is not embedded yet ("pending") the list asks
 * again every few seconds, for up to a minute after it was first loaded.
 */
export function useSimilarTickets(ticketId: string, enabled: boolean, since: number) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.similar(ticketId),
    queryFn: () => workspaceApi.getSimilar(api, ticketId),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.state === "pending" && Date.now() - since < SIMILAR_WAIT_LIMIT_MS
        ? SIMILAR_POLL_MS
        : false,
  });
}

export function useTicketLinks(ticketId: string) {
  const api = useApi();
  return useQuery({
    queryKey: workspaceKeys.links(ticketId),
    queryFn: () => workspaceApi.getLinks(api, ticketId),
  });
}

/** P6-T3: confirm or reject a link; refreshes both tickets' similar lists, links and history. */
export function useLinkDecision(ticketId: string) {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (decision: LinkDecision) => workspaceApi.decideLink(api, ticketId, decision),
    onSettled: (_link, _error, decision) => {
      for (const id of [ticketId, decision.target]) {
        void queries.invalidateQueries({ queryKey: workspaceKeys.similar(id) });
        void queries.invalidateQueries({ queryKey: workspaceKeys.links(id) });
        void queries.invalidateQueries({ queryKey: workspaceKeys.events(id) });
      }
    },
  });
}

/** P7-T5: ask the assistant for a reply draft (stored for audit; never sent). */
export function useSuggestReply(ticketId: string) {
  const api = useApi();
  return useMutation({ mutationFn: () => assistantApi.suggest(api, ticketId) });
}

/** P7-T5: record what the agent did with a draft. */
export function useDecideSuggestion() {
  const api = useApi();
  return useMutation({
    mutationFn: ({
      suggestionId,
      decision,
    }: {
      suggestionId: string;
      decision: { status: "used"; message_id: string } | { status: "discarded" };
    }) => assistantApi.decide(api, suggestionId, decision),
  });
}
