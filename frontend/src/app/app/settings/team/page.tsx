import type { Metadata } from "next";

import { TeamPage } from "@/components/settings/team-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Team & invitations" };

export default function AppTeamSettingsPage() {
  return (
    <RequirePermission permissions={["users.manage"]}>
      <TeamPage />
    </RequirePermission>
  );
}
