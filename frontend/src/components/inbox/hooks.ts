"use client";

/** TanStack Query hooks of the agent inbox (P4-T1). */

import { type InfiniteData, useInfiniteQuery, useQuery } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import type { StaffTicketPage } from "@/lib/api/types";
import { inboxApi } from "@/lib/inbox/api";
import type { InboxQuery } from "@/lib/inbox/query";

export const inboxKeys = {
  all: ["staff"] as const,
  lists: () => [...inboxKeys.all, "tickets"] as const,
  list: (query: InboxQuery) => [...inboxKeys.lists(), query] as const,
  categories: () => [...inboxKeys.all, "categories"] as const,
  staff: () => [...inboxKeys.all, "users", "active"] as const,
};

export function useInboxList(query: InboxQuery) {
  const api = useApi();
  return useInfiniteQuery<
    StaffTicketPage,
    Error,
    InfiniteData<StaffTicketPage>,
    ReturnType<typeof inboxKeys.list>,
    string | null
  >({
    queryKey: inboxKeys.list(query),
    queryFn: ({ pageParam }) => inboxApi.listTickets(api, query, pageParam),
    initialPageParam: null,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
}

export function useStaffCategories() {
  const api = useApi();
  return useQuery({
    queryKey: inboxKeys.categories(),
    queryFn: () => inboxApi.categories(api),
    staleTime: 5 * 60_000,
  });
}

/** Active staff for the assignee filter; only fetched when `enabled` (admins, D-P4T1-2). */
export function useActiveStaff(enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: inboxKeys.staff(),
    queryFn: () => inboxApi.activeStaff(api),
    staleTime: 5 * 60_000,
    enabled,
  });
}
