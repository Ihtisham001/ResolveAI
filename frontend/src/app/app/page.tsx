import type { Metadata } from "next";

import { StaffHome } from "@/components/shell/home";

export const metadata: Metadata = { title: "Home" };

export default function AppHomePage() {
  return <StaffHome />;
}
