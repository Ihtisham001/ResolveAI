import type { Metadata } from "next";
import { Suspense } from "react";

import { PortalHome } from "@/components/auth/signed-in-placeholder";

export const metadata: Metadata = { title: "Portal" };

// Placeholder until P2-T7.6 (portal shell and guards).
export default function PortalHomePage() {
  return (
    <Suspense fallback={<p className="p-6 text-sm text-muted-foreground">Loading…</p>}>
      <PortalHome />
    </Suspense>
  );
}
