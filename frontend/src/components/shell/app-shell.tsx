"use client";

import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useState } from "react";

import { DataProvider } from "@/components/data/query-provider";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import type { SessionManager } from "@/lib/auth/session-manager";
import { cn } from "@/lib/utils";

import { isActive, STAFF_NAV, visibleNav } from "./nav";
import { NotificationBell } from "./notification-bell";
import { SessionGuard, useMe } from "./session-guard";
import { UserMenu } from "./user-menu";

/** `/app/*`: guarded staff area (agents and admins) with the app shell (UI spec §2.3). */
export function StaffApp({ children, manager }: { children: ReactNode; manager?: SessionManager }) {
  return (
    <SessionGuard area={{ kind: "staff" }} manager={manager}>
      <DataProvider>
        <AppShell>{children}</AppShell>
      </DataProvider>
    </SessionGuard>
  );
}

/** Collapsible sidebar (items by permission) and top bar (organisation, notifications, theme,
 * user menu). */
export function AppShell({ children }: { children: ReactNode }) {
  const me = useMe();
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useState(false);
  const items = visibleNav(STAFF_NAV, me);

  return (
    <div className="flex min-h-svh flex-1">
      <aside
        className={cn(
          "sticky top-0 flex h-svh shrink-0 flex-col self-start overflow-y-auto border-r bg-muted/30 transition-[width]",
          collapsed ? "w-14" : "w-14 md:w-56",
        )}
      >
        <div className="flex h-14 items-center justify-between gap-2 border-b px-3">
          <span className={cn("truncate font-semibold", collapsed ? "sr-only" : "hidden md:block")}>
            ResolveAI
          </span>
          <Button
            variant="ghost"
            size="icon"
            className="hidden md:inline-flex"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!collapsed}
          >
            {collapsed ? (
              <PanelLeftOpen aria-hidden="true" />
            ) : (
              <PanelLeftClose aria-hidden="true" />
            )}
          </Button>
        </div>
        <nav aria-label="Main" className="flex flex-col gap-1 p-2">
          {items.map((item) => {
            const active = isActive(item, pathname);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                title={item.label}
                className={cn(
                  "flex items-center gap-3 rounded-md px-2.5 py-2 text-sm hover:bg-muted",
                  active && "bg-muted font-medium",
                )}
              >
                <item.icon aria-hidden="true" className="size-4 shrink-0" />
                <span className={collapsed ? "sr-only" : "sr-only md:not-sr-only"}>
                  {item.label}
                </span>
              </Link>
            );
          })}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-3 border-b px-4">
          <p className="truncate font-medium">{me.organization.name}</p>
          <div className="flex items-center gap-1">
            {me.permissions.includes("tickets.read.all") && <NotificationBell />}
            <ThemeToggle />
            <UserMenu />
          </div>
        </header>
        <main className="flex-1 p-4 md:p-6">{children}</main>
      </div>
    </div>
  );
}
