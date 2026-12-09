import type { Metadata } from "next";

import { NewArticlePage } from "@/components/kb/new-article";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "New article" };

export default function AppNewArticlePage() {
  return (
    <RequirePermission permissions={["kb.manage"]}>
      <NewArticlePage />
    </RequirePermission>
  );
}
