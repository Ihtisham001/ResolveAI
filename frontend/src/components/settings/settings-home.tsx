"use client";

/** `/app/settings`: opens the first settings page the user may see, or says there is none. */

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useMe } from "@/components/shell/session-guard";
import { SETTINGS_PAGES } from "@/components/shell/nav";
import { RequirePermission } from "@/components/shell/require-permission";
import { hasPermissions } from "@/lib/auth/route-guard";

export function SettingsHome() {
  const me = useMe();
  const router = useRouter();
  const first = SETTINGS_PAGES.find((page) => hasPermissions(me, page.permissions));

  useEffect(() => {
    if (first) router.replace(first.href);
  }, [first, router]);

  if (first) return <p className="text-sm text-muted-foreground">Loading…</p>;
  // Nothing allowed: the usual "no access" card.
  return <RequirePermission permissions={SETTINGS_PAGES[0].permissions}>{null}</RequirePermission>;
}
