import type { Metadata } from "next";

import { SlaPage } from "@/components/settings/sla-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "SLA policies" };

export default function AppSlaSettingsPage() {
  return (
    <RequirePermission permissions={["settings.manage"]}>
      <SlaPage />
    </RequirePermission>
  );
}
