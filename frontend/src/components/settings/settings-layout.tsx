"use client";

/**
 * Settings area (P4-T6; UI spec §2.3 "Settings"): a heading and tabs for the settings pages the
 * signed-in admin may open. Each page also checks its own permission (`RequirePermission`).
 */

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { useMe } from "@/components/shell/session-guard";
import { SETTINGS_PAGES } from "@/components/shell/nav";
import { hasPermissions } from "@/lib/auth/route-guard";
import { cn } from "@/lib/utils";

export function SettingsLayout({ children }: { children: ReactNode }) {
  const me = useMe();
  const pathname = usePathname();
  const pages = SETTINGS_PAGES.filter((page) => hasPermissions(me, page.permissions));

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Settings</h1>
      {pages.length > 0 && (
        <nav aria-label="Settings" className="flex gap-1 overflow-x-auto border-b">
          {pages.map((page) => {
            const active = pathname === page.href;
            return (
              <Link
                key={page.href}
                href={page.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "-mb-px border-b-2 px-3 py-2 text-sm whitespace-nowrap text-muted-foreground hover:text-foreground",
                  active ? "border-primary font-medium text-foreground" : "border-transparent",
                )}
              >
                {page.label}
              </Link>
            );
          })}
        </nav>
      )}
      {children}
    </div>
  );
}
