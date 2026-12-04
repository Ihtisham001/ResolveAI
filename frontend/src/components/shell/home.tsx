"use client";

import Link from "next/link";

import { buttonVariants } from "@/components/ui/button";
import { hasPermissions } from "@/lib/auth/route-guard";

import { useMe } from "./session-guard";

/** `/app`: staff home, with the way to the inbox (P4-T1). */
export function StaffHome() {
  const me = useMe();
  return (
    <section className="flex flex-col gap-2">
      <h1 className="text-xl font-semibold">Welcome, {me.user.full_name}</h1>
      <p className="text-sm text-muted-foreground">
        You are signed in to {me.organization.name} as {me.user.role}.
      </p>
      {hasPermissions(me, ["tickets.read.all"]) && (
        <Link href="/app/inbox" className={buttonVariants({ className: "self-start" })}>
          Open the inbox
        </Link>
      )}
    </section>
  );
}
