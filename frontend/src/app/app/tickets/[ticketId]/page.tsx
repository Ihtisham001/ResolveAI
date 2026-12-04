"use client";

import { useParams } from "next/navigation";

import { RequirePermission } from "@/components/shell/require-permission";
import { TicketWorkspacePage } from "@/components/workspace/ticket-workspace";

// The URL carries the ticket's internal id (D-P4T2-1); the page shows its reference. The id is
// checked before any request, and the API answers 404 for tickets of other organisations.
export default function AppTicketPage() {
  const { ticketId } = useParams<{ ticketId: string }>();
  return (
    <RequirePermission permissions={["tickets.read.all"]}>
      <TicketWorkspacePage key={ticketId} ticketId={ticketId} />
    </RequirePermission>
  );
}
