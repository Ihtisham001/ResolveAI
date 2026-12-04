"use client";

import { useParams } from "next/navigation";

import { TicketDetailPage } from "@/components/portal/ticket-detail";

// The URL carries the ticket's id (D2); the page shows its reference. The id is checked before
// any request, and the API answers 404 for tickets that are not the customer's.
export default function PortalTicketPage() {
  const { ticketId } = useParams<{ ticketId: string }>();
  return <TicketDetailPage key={ticketId} ticketId={ticketId} />;
}
