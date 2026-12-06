import type { Metadata } from "next";

import { AiSettingsPage } from "@/components/settings/ai-settings-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "AI triage" };

export default function AppAiSettingsPage() {
  return (
    <RequirePermission permissions={["settings.manage"]}>
      <AiSettingsPage />
    </RequirePermission>
  );
}
