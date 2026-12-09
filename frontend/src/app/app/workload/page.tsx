import type { Metadata } from "next";

import { RequirePermission } from "@/components/shell/require-permission";
import { WorkloadPage } from "@/components/workload/workload-page";

export const metadata: Metadata = { title: "Workload" };

export default function AppWorkloadPage() {
  return (
    <RequirePermission permissions={["tickets.assign.any"]}>
      <WorkloadPage />
    </RequirePermission>
  );
}
