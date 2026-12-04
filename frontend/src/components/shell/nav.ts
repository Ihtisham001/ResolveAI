/**
 * Staff sidebar items (UI_UX_SPECIFICATION.md §2.3), shown by permission. Only pages that exist
 * are listed (D-7.6-2): each later page adds its item here with the permissions it needs.
 */

import { House, Inbox, type LucideIcon } from "lucide-react";

import type { MeResponse } from "@/lib/api/types";
import { hasPermissions } from "@/lib/auth/route-guard";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Every one of these is needed to see the item (none: everyone in the area). */
  permissions?: readonly string[];
}

export const STAFF_NAV: readonly NavItem[] = [
  { href: "/app", label: "Home", icon: House },
  { href: "/app/inbox", label: "Inbox", icon: Inbox, permissions: ["tickets.read.all"] },
];

export function visibleNav(items: readonly NavItem[], me: MeResponse): NavItem[] {
  return items.filter((item) => hasPermissions(me, item.permissions ?? []));
}

/** True if `pathname` is the item's page or below it (`/app` itself matches only exactly). */
export function isActive(item: NavItem, pathname: string): boolean {
  if (item.href === "/app") return pathname === "/app";
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}
