/**
 * Staff sidebar items (UI_UX_SPECIFICATION.md §2.3), shown by permission. Only pages that exist
 * are listed (D-7.6-2): each later page adds its item here with the permissions it needs.
 */

import {
  BookOpen,
  ChartColumn,
  House,
  Inbox,
  Lightbulb,
  type LucideIcon,
  Settings,
  Upload,
  UsersRound,
} from "lucide-react";

import type { MeResponse } from "@/lib/api/types";
import { hasPermissions } from "@/lib/auth/route-guard";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Every one of these is needed to see the item (none: everyone in the area). */
  permissions?: readonly string[];
  /** Or: any one of these sets is enough (a section whose pages need different permissions). */
  anyOf?: readonly (readonly string[])[];
}

/** The settings pages (P4-T6), as tabs of `/app/settings`, each with the permissions it needs. */
export const SETTINGS_PAGES: readonly {
  href: string;
  label: string;
  permissions: readonly string[];
}[] = [
  { href: "/app/settings/team", label: "Team & invitations", permissions: ["users.manage"] },
  { href: "/app/settings/categories", label: "Categories", permissions: ["settings.manage"] },
  { href: "/app/settings/sla", label: "SLA policies", permissions: ["settings.manage"] },
  { href: "/app/settings/ai", label: "AI triage", permissions: ["settings.manage"] },
];

export const STAFF_NAV: readonly NavItem[] = [
  { href: "/app", label: "Home", icon: House },
  { href: "/app/inbox", label: "Inbox", icon: Inbox, permissions: ["tickets.read.all"] },
  { href: "/app/kb", label: "Knowledge base", icon: BookOpen, permissions: ["kb.read"] },
  {
    href: "/app/workload",
    label: "Workload",
    icon: UsersRound,
    permissions: ["tickets.assign.any"],
  },
  {
    href: "/app/analytics",
    label: "Analytics",
    icon: ChartColumn,
    permissions: ["analytics.view"],
  },
  {
    href: "/app/insights",
    label: "Insights",
    icon: Lightbulb,
    permissions: ["analytics.view"],
  },
  { href: "/app/imports", label: "Imports", icon: Upload, permissions: ["imports.manage"] },
  {
    href: "/app/settings",
    label: "Settings",
    icon: Settings,
    anyOf: SETTINGS_PAGES.map((page) => page.permissions),
  },
];

export function visibleNav(items: readonly NavItem[], me: MeResponse): NavItem[] {
  return items.filter(
    (item) =>
      hasPermissions(me, item.permissions ?? []) &&
      (!item.anyOf || item.anyOf.some((permissions) => hasPermissions(me, permissions))),
  );
}

/** True if `pathname` is the item's page or below it (`/app` itself matches only exactly). */
export function isActive(item: NavItem, pathname: string): boolean {
  if (item.href === "/app") return pathname === "/app";
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}
