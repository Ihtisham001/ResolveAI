/**
 * Agent inbox API calls (P4-T1). Like the portal's, every call goes through an `ApiFetch` from
 * the caller, so tokens never pass through this module, and the backend decides what may be seen.
 */

import type { ApiFetch } from "@/lib/api/client";
import type { CategoryOut, StaffTicketPage, UserOut, UserPage } from "@/lib/api/types";

import { inboxListPath, type InboxQuery } from "./query";

const USER_PAGE_SIZE = 100; // the API's maximum
const MAX_USER_PAGES = 10; // 1,000 staff: far beyond one support team

export const inboxApi = {
  listTickets: (api: ApiFetch, query: InboxQuery, cursor: string | null) =>
    api<StaffTicketPage>(inboxListPath(query, cursor)),

  /** Every category, inactive ones included (old tickets can still have them). */
  categories: (api: ApiFetch) => api<CategoryOut[]>("/ticket-categories"),

  /**
   * Active staff, for the admins' assignee filter (D-P4T1-2). `GET /users` needs `users.manage`,
   * so only admins call it; agents filter by Anyone, Me or Unassigned.
   */
  async activeStaff(api: ApiFetch): Promise<UserOut[]> {
    const users: UserOut[] = [];
    let cursor: string | null = null;
    for (let page = 0; page < MAX_USER_PAGES; page += 1) {
      const params = new URLSearchParams({ status: "active", limit: String(USER_PAGE_SIZE) });
      if (cursor) params.set("cursor", cursor);
      const body: UserPage = await api<UserPage>(`/users?${params.toString()}`);
      users.push(...body.items);
      cursor = body.next_cursor;
      if (!cursor) break;
    }
    return users.sort((a, b) => a.full_name.localeCompare(b.full_name));
  },
};
