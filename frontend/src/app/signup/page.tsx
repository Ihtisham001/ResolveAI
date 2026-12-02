import type { Metadata } from "next";

import { AuthPage } from "@/components/auth/auth-form";
import { OrganizationSignup } from "@/components/auth/flows";

export const metadata: Metadata = { title: "Create your organisation" };

export default function SignupPage() {
  return (
    <AuthPage>
      <OrganizationSignup />
    </AuthPage>
  );
}
