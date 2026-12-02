import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthPage } from "@/components/auth/auth-form";
import { PortalLogin } from "@/components/auth/flows";

export const metadata: Metadata = { title: "Log in" };

export default function PortalLoginPage() {
  return (
    <AuthPage>
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading…</p>}>
        <PortalLogin />
      </Suspense>
    </AuthPage>
  );
}
