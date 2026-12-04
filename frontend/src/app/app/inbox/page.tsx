import type { Metadata } from "next";
import { Suspense } from "react";

import { InboxPage } from "@/components/inbox/inbox-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Inbox" };

// The inbox state lives in the URL (`useSearchParams`), which needs a Suspense boundary.
export default function AppInboxPage() {
  return (
    <RequirePermission permissions={["tickets.read.all"]}>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading…</p>}>
        <InboxPage />
      </Suspense>
    </RequirePermission>
  );
}
