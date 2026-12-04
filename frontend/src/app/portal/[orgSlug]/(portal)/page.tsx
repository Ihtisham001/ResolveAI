import type { Metadata } from "next";

import { TicketListPage } from "@/components/portal/ticket-list";

export const metadata: Metadata = { title: "My tickets" };

export default function PortalHomePage() {
  return <TicketListPage />;
}
