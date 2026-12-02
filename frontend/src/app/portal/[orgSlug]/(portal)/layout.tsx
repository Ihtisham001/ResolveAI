import { Suspense } from "react";

import { CustomerPortal } from "@/components/shell/portal-shell";

// Portal pages except login and registration (in the (auth) group) are guarded and wrapped in
// the portal shell (P2-T7.6). Route groups do not change the URLs. The Suspense boundary is
// needed because the shell reads the organisation slug from the URL (`useParams`).
export default function PortalLayout({ children }: LayoutProps<"/portal/[orgSlug]">) {
  return (
    <Suspense fallback={<p className="p-6 text-sm text-muted-foreground">Loading…</p>}>
      <CustomerPortal>{children}</CustomerPortal>
    </Suspense>
  );
}
