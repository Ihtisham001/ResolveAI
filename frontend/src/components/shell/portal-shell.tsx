"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { ThemeToggle } from "@/components/theme-toggle";
import type { SessionManager } from "@/lib/auth/session-manager";
import { cn } from "@/lib/utils";

import { SessionGuard, useMe } from "./session-guard";
import { UserMenu } from "./user-menu";

/**
 * `/portal/[orgSlug]/*` (except login and registration): guarded customer area with the portal
 * shell (UI spec §2.2).
 */
export function CustomerPortal({
  children,
  manager,
}: {
  children: ReactNode;
  manager?: SessionManager;
}) {
  const { orgSlug } = useParams<{ orgSlug: string }>();
  return (
    <SessionGuard area={{ kind: "portal", slug: orgSlug }} manager={manager}>
      <PortalShell>{children}</PortalShell>
    </SessionGuard>
  );
}

/** Single-column, mobile-first: organisation · My tickets · user menu. */
export function PortalShell({ children }: { children: ReactNode }) {
  const me = useMe();
  const pathname = usePathname();
  const home = `/portal/${me.organization.slug}`;
  const onHome = pathname === home;

  return (
    <div className="flex min-h-svh flex-1 flex-col">
      <header className="border-b">
        <div className="mx-auto flex h-14 w-full max-w-3xl items-center justify-between gap-3 px-4">
          <div className="flex min-w-0 items-center gap-4">
            <Link href={home} className="truncate font-semibold">
              {me.organization.name}
            </Link>
            <nav aria-label="Portal">
              <Link
                href={home}
                aria-current={onHome ? "page" : undefined}
                className={cn("text-sm hover:underline", onHome && "font-medium")}
              >
                My tickets
              </Link>
            </nav>
          </div>
          <div className="flex items-center gap-1">
            <ThemeToggle />
            <UserMenu />
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-6">{children}</main>
    </div>
  );
}
