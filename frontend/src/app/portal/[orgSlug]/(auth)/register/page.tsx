import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthPage } from "@/components/auth/auth-form";
import { PortalRegister } from "@/components/auth/flows";

export const metadata: Metadata = { title: "Create your account" };

export default function PortalRegisterPage() {
  return (
    <AuthPage>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading…</p>}>
        <PortalRegister />
      </Suspense>
    </AuthPage>
  );
}
