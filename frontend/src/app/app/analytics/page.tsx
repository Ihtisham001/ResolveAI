import type { Metadata } from "next";

import { AnalyticsDashboard } from "@/components/analytics/dashboard";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Analytics" };

export default function AppAnalyticsPage() {
  return (
    <RequirePermission permissions={["analytics.view"]}>
      <AnalyticsDashboard />
    </RequirePermission>
  );
}
