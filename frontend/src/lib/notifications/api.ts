/**
 * In-app notification API calls (P4-T4, FR-2.13). Like the inbox's, every call goes through an
 * `ApiFetch` from the caller. The server returns and changes only the caller's own notifications.
 */

import type { ApiFetch } from "@/lib/api/client";
import type { NotificationPage, UnreadCount } from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

/** How many notifications the bell lists (newest first). */
export const NOTIFICATIONS_SHOWN = 20;

export const notificationsApi = {
  list: (api: ApiFetch) => api<NotificationPage>(`/notifications?limit=${NOTIFICATIONS_SHOWN}`),

  unreadCount: (api: ApiFetch) => api<UnreadCount>("/notifications/unread-count"),

  /** Marks the listed notifications read, or all of them; answers the new unread count. */
  markRead(api: ApiFetch, which: readonly string[] | "all"): Promise<UnreadCount> {
    if (which !== "all" && (which.length === 0 || !which.every(isUuid))) {
      throw new TypeError("not notification ids");
    }
    return api<UnreadCount>("/notifications/read", {
      method: "POST",
      body: which === "all" ? { all: true } : { ids: [...which] },
    });
  },
};
