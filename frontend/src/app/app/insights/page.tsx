import type { Metadata } from "next";

import { InsightsPage } from "@/components/insights/insights-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Insights" };

export default function AppInsightsPage() {
  return (
    <RequirePermission permissions={["analytics.view"]}>
      <InsightsPage />
    </RequirePermission>
  );
}
