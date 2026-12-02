import type { Metadata } from "next";

import { AuthPage } from "@/components/auth/auth-form";
import { AcceptInvitation } from "@/components/auth/flows";

export const metadata: Metadata = { title: "Accept invitation" };

// The invitation token is in the URL fragment (`#token=...`): never sent to the server, read in
// the browser only.
export default function AcceptInvitationPage() {
  return (
    <AuthPage>
      <AcceptInvitation />
    </AuthPage>
  );
}
