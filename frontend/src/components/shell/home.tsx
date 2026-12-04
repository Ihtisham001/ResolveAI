"use client";

import { useMe } from "./session-guard";

/** `/app`: staff home until the inbox exists (Phase 4). */
export function StaffHome() {
  const me = useMe();
  return (
    <section className="flex flex-col gap-2">
      <h1 className="text-xl font-semibold">Welcome, {me.user.full_name}</h1>
      <p className="text-sm text-muted-foreground">
        You are signed in to {me.organization.name} as {me.user.role}.
      </p>
    </section>
  );
}
