import type { Metadata } from "next";

import { PortalHome } from "@/components/shell/home";

export const metadata: Metadata = { title: "My tickets" };

export default function PortalHomePage() {
  return <PortalHome />;
}
