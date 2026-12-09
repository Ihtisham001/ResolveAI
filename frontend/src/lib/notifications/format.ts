/** Pure helpers of the notifications bell (P4-T4): what each notification says, and when. */

import type { NotificationOut } from "@/lib/api/types";
import { formatDate } from "@/lib/portal/format";

/** What happened, before the ticket reference: e.g. "Alex Admin assigned you". */
export function notificationLead(notification: Pick<NotificationOut, "type" | "actor">): string {
  const who = notification.actor?.full_name ?? "Someone";
  switch (notification.type) {
    case "ticket_assigned":
      // No actor: auto-assignment (P9-T3).
      return notification.actor ? `${who} assigned you` : "You were assigned";
    case "customer_replied":
      return `${who} replied on`;
    case "ticket_escalated":
      return `${who} escalated`;
    case "sla_at_risk":
      return "SLA at risk on";
    case "sla_breached":
      return "SLA breached on";
  }
}

/** One line in words, e.g. "Alex Admin assigned you ACME-000123". */
export function describeNotification(
  notification: Pick<NotificationOut, "type" | "reference" | "actor">,
): string {
  return `${notificationLead(notification)} ${notification.reference}`;
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** "just now", "5 min ago", "3 h ago", "2 d ago", then the date. */
export function timeAgo(iso: string, now: number = Date.now()): string {
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return "";
  const elapsed = Math.max(now - at, 0);
  if (elapsed < MINUTE) return "just now";
  if (elapsed < HOUR) return `${Math.floor(elapsed / MINUTE)} min ago`;
  if (elapsed < DAY) return `${Math.floor(elapsed / HOUR)} h ago`;
  if (elapsed < 7 * DAY) return `${Math.floor(elapsed / DAY)} d ago`;
  return formatDate(iso);
}

/** The badge on the bell: nothing at 0, the number up to 99, then "99+". */
export function unreadBadge(count: number): string | null {
  if (count <= 0) return null;
  return count > 99 ? "99+" : String(count);
}
