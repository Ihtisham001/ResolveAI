import { Suspense } from "react";

import { StaffApp } from "@/components/shell/app-shell";

// Every /app page is guarded and wrapped in the staff shell (P2-T7.6). The Suspense boundary is
// needed by dynamic routes such as /app/tickets/[ticketId] (P4-T2): the shell reads the URL
// (`usePathname`), which cannot be prerendered for them.
export default function StaffLayout({ children }: LayoutProps<"/app">) {
  return (
    <Suspense fallback={<p className="p-6 text-sm text-muted-foreground">Loading…</p>}>
      <StaffApp>{children}</StaffApp>
    </Suspense>
  );
}
