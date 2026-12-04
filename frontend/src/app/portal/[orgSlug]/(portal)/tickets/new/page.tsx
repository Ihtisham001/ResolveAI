import type { Metadata } from "next";

import { NewTicketPage } from "@/components/portal/new-ticket";

export const metadata: Metadata = { title: "New ticket" };

export default function PortalNewTicketPage() {
  return <NewTicketPage />;
}
