"use client";

import type { ReactNode } from "react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { hasPermissions } from "@/lib/auth/route-guard";

import { useMe } from "./session-guard";

/**
 * Shows `children` only if the signed-in user holds every one of `permissions`; otherwise a
 * "no access" state (P2-T7.6). For pages inside a guarded area. Like the guards, this only
 * decides what is shown: the backend refuses the page's API calls with 403 regardless.
 */
export function RequirePermission({
  permissions,
  children,
}: {
  permissions: readonly string[];
  children: ReactNode;
}) {
  const me = useMe();
  if (hasPermissions(me, permissions)) return <>{children}</>;
  return (
    <Card className="mx-auto w-full max-w-md">
      <CardHeader>
        <CardTitle>
          <h1 className="text-lg font-semibold">No access</h1>
        </CardTitle>
      </CardHeader>
      <CardContent className="text-sm text-muted-foreground">
        Your role does not include this page. Ask an administrator of your organisation if you need
        it.
      </CardContent>
    </Card>
  );
}
