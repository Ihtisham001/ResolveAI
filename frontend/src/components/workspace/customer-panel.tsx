"use client";

/**
 * Customer profile panel (FR-2.12, P4-T3b): who the customer is, their other tickets and past
 * CSAT, beside the ticket an agent is working on. The profile comes from `GET /customers/{id}`
 * and the tickets from the inbox list filtered by customer; both need `tickets.read.all`.
 */

import { Mail, Phone, Star } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { TicketStatusBadge } from "@/components/inbox/badges";
import { ErrorState } from "@/components/portal/shared";
import type { CustomerProfile, StaffTicketSummary } from "@/lib/api/types";
import { formatDate } from "@/lib/portal/format";
import { csatSummary } from "@/lib/workspace/format";
import { cn } from "@/lib/utils";

import { CUSTOMER_TICKETS_SHOWN, useCustomerProfile, useCustomerTickets } from "./hooks";

export function CustomerPanel({
  customerId,
  ticketId,
  className,
}: {
  customerId: string;
  ticketId: string;
  className?: string;
}) {
  return (
    <section
      aria-labelledby="customer-panel-heading"
      data-testid="customer-panel"
      className={cn("flex min-w-0 flex-col gap-4 rounded-xl border bg-card p-4 text-sm", className)}
    >
      <h2 id="customer-panel-heading" className="text-base font-semibold">
        Customer
      </h2>
      <Profile customerId={customerId} ticketId={ticketId} />
    </section>
  );
}

function Profile({ customerId, ticketId }: { customerId: string; ticketId: string }) {
  const profile = useCustomerProfile(customerId);
  if (profile.isPending) {
    return (
      <div role="status" aria-busy aria-label="Loading customer" className="flex flex-col gap-2">
        <div className="h-4 w-32 animate-pulse rounded bg-muted" />
        <div className="h-4 w-44 animate-pulse rounded bg-muted" />
        <div className="h-16 animate-pulse rounded-lg bg-muted/50" />
      </div>
    );
  }
  if (profile.isError) {
    return (
      <ErrorState
        error={profile.error}
        title="Could not load the customer"
        onRetry={() => void profile.refetch()}
      />
    );
  }
  const customer = profile.data;
  return (
    <>
      <Contact customer={customer} />
      <Csat customer={customer} />
      <OtherTickets customer={customer} ticketId={ticketId} />
    </>
  );
}

function Contact({ customer }: { customer: CustomerProfile }) {
  const { tickets } = customer;
  return (
    <div className="flex flex-col gap-2">
      <div className="min-w-0">
        <p className="truncate font-medium" data-testid="customer-name">
          {customer.full_name ?? "Unnamed customer"}
        </p>
        <p className="text-xs text-muted-foreground">
          Customer since {formatDate(customer.created_at)}
          {customer.has_portal_account ? " · portal account" : " · no portal account"}
        </p>
      </div>
      <ul aria-label="Contact details" className="flex flex-col gap-1">
        <ContactLine icon={<Mail aria-hidden className="size-3.5" />} label="Email">
          {customer.email ? (
            <a
              href={`mailto:${customer.email}`}
              className="truncate underline-offset-2 hover:underline"
            >
              {customer.email}
            </a>
          ) : (
            <span className="text-muted-foreground">No email</span>
          )}
        </ContactLine>
        <ContactLine icon={<Phone aria-hidden className="size-3.5" />} label="Phone">
          {customer.phone ? (
            <a href={`tel:${customer.phone}`} className="underline-offset-2 hover:underline">
              {customer.phone}
            </a>
          ) : (
            <span className="text-muted-foreground">No phone</span>
          )}
        </ContactLine>
        {customer.external_ref && (
          <li className="text-xs text-muted-foreground">
            External ref: <span className="font-mono">{customer.external_ref}</span>
          </li>
        )}
      </ul>
      <dl
        aria-label="Ticket counts"
        className="grid grid-cols-3 gap-2 rounded-lg bg-muted/50 p-2 text-center"
        data-testid="customer-ticket-counts"
      >
        <Count label="Tickets" value={tickets.total} />
        <Count label="Open" value={tickets.open} />
        <Count label="Resolved" value={tickets.resolved} />
      </dl>
    </div>
  );
}

function ContactLine({
  icon,
  label,
  children,
}: {
  icon: ReactNode;
  label: string;
  children: ReactNode;
}) {
  return (
    <li className="flex min-w-0 items-center gap-2">
      <span className="text-muted-foreground">{icon}</span>
      <span className="sr-only">{label}: </span>
      <span className="flex min-w-0">{children}</span>
    </li>
  );
}

function Count({ label, value }: { label: string; value: number }) {
  return (
    <div className="flex flex-col-reverse">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-base font-semibold tabular-nums">{value.toLocaleString("en")}</dd>
    </div>
  );
}

function Csat({ customer }: { customer: CustomerProfile }) {
  const summary = csatSummary(customer.csat);
  return (
    <div className="flex flex-col gap-2" data-testid="customer-csat">
      <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
        Past CSAT
      </h3>
      {summary ? (
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className="text-2xl font-semibold tabular-nums">{summary.percent}</span>
          <span className="text-xs text-muted-foreground">{summary.detail}</span>
        </p>
      ) : (
        <p className="text-muted-foreground">No ratings yet.</p>
      )}
      {customer.csat.recent.length > 0 && (
        <ul aria-label="Recent ratings" className="flex flex-col gap-2">
          {customer.csat.recent.map((rating) => (
            <li key={rating.ticket_id} className="flex min-w-0 flex-col gap-0.5">
              <span className="flex items-center gap-2">
                <span className="inline-flex items-center gap-1 font-medium tabular-nums">
                  <Star aria-hidden className="size-3.5 fill-current text-amber-500" />
                  <span className="sr-only">Rated </span>
                  {rating.rating}/5
                </span>
                <Link
                  href={`/app/tickets/${rating.ticket_id}`}
                  className="font-mono text-xs text-muted-foreground underline-offset-2 hover:underline"
                >
                  {rating.reference}
                </Link>
                <span className="ml-auto text-xs text-muted-foreground">
                  {formatDate(rating.created_at)}
                </span>
              </span>
              {rating.comment && (
                <q className="line-clamp-2 text-xs break-words text-muted-foreground">
                  {rating.comment}
                </q>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function OtherTickets({ customer, ticketId }: { customer: CustomerProfile; ticketId: string }) {
  const tickets = useCustomerTickets(customer.id);
  const othersTotal = Math.max(customer.tickets.total - 1, 0);
  let body: ReactNode;
  if (tickets.isPending) {
    body = (
      <div
        aria-busy
        aria-label="Loading tickets"
        className="h-12 animate-pulse rounded-lg bg-muted/50"
      />
    );
  } else if (tickets.isError) {
    body = (
      <ErrorState
        error={tickets.error}
        title="Could not load the customer's tickets"
        onRetry={() => void tickets.refetch()}
      />
    );
  } else {
    const others = tickets.data.items
      .filter((item) => item.id !== ticketId)
      .slice(0, CUSTOMER_TICKETS_SHOWN);
    body =
      others.length === 0 ? (
        <p className="text-muted-foreground">No other tickets.</p>
      ) : (
        <>
          <ul aria-label="Other tickets" className="flex flex-col divide-y">
            {others.map((item) => (
              <TicketLine key={item.id} ticket={item} />
            ))}
          </ul>
          {othersTotal > others.length && (
            <p className="text-xs text-muted-foreground">
              Latest {others.length} of {othersTotal.toLocaleString("en")} other tickets.
            </p>
          )}
        </>
      );
  }
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
        Other tickets
      </h3>
      {body}
    </div>
  );
}

function TicketLine({ ticket }: { ticket: StaffTicketSummary }) {
  return (
    <li className="flex min-w-0 flex-col gap-1 py-2 first:pt-0 last:pb-0">
      <span className="flex min-w-0 items-center gap-2">
        <Link
          href={`/app/tickets/${ticket.id}`}
          title={ticket.subject}
          className="min-w-0 flex-1 truncate font-medium underline-offset-2 hover:underline"
        >
          {ticket.subject}
        </Link>
        <span className="shrink-0">
          <TicketStatusBadge status={ticket.status} />
        </span>
      </span>
      <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
        <span className="font-mono">{ticket.reference}</span>
        <span aria-hidden>·</span>
        <span>{formatDate(ticket.created_at)}</span>
      </span>
    </li>
  );
}
