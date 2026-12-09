import type { Metadata } from "next";

import { KbListPage } from "@/components/kb/kb-list";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Knowledge base" };

export default function AppKbPage() {
  return (
    <RequirePermission permissions={["kb.read"]}>
      <KbListPage />
    </RequirePermission>
  );
}
