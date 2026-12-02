import type { Metadata } from "next";

import { SignedInPlaceholder } from "@/components/auth/signed-in-placeholder";

export const metadata: Metadata = { title: "Home" };

// Placeholder until P2-T7.6 (staff app shell and guards).
export default function AppHomePage() {
  return <SignedInPlaceholder loginHref="/login?next=%2Fapp" />;
}
