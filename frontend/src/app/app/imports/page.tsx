import type { Metadata } from "next";

import { ImportsPage } from "@/components/imports/imports-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Imports" };

export default function AppImportsPage() {
  return (
    <RequirePermission permissions={["imports.manage"]}>
      <ImportsPage />
    </RequirePermission>
  );
}
