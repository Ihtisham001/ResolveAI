"use client";

import { Plus, Search } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { CustomerSort, CustomerStatus, CustomerTicketSummary } from "@/lib/api/types";
import {
  formatDate,
  formatDateTime,
  STATUS_LABELS,
  statusFilter,
  TABS,
  type TicketTab,
  tabStatuses,
} from "@/lib/portal/format";

import { useMe } from "@/components/shell/session-guard";

import { useDebounced, useTicketList } from "./hooks";
import { EmptyState, ErrorState, StatusBadge } from "./shared";

const SORTS: { value: CustomerSort; label: string }[] = [
  { value: "-created_at", label: "Newest first" },
  { value: "created_at", label: "Oldest first" },
  { value: "-updated_at", label: "Recently updated" },
  { value: "updated_at", label: "Least recently updated" },
];

/** `/portal/[orgSlug]`: My tickets (UI spec §2.2, US-C3). */
export function TicketListPage() {
  const me = useMe();
  const base = `/portal/${me.organization.slug}`;
  const [tab, setTab] = useState<TicketTab>("active");
  const [status, setStatus] = useState<CustomerStatus | "">("");
  const [sort, setSort] = useState<CustomerSort>("-created_at");
  const [search, setSearch] = useState("");
  const q = useDebounced(search.trim().length >= 2 ? search.trim() : "", 300);
  const ids = { search: useId(), status: useId(), sort: useId() };

  const list = useTicketList({ statuses: statusFilter(tab, status), q, sort });
  const tickets = list.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = q !== "" || status !== "";
  const moreError = list.isFetchNextPageError ? list.error : null;

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">My tickets</h1>
        <Link href={`${base}/tickets/new`} className={buttonVariants()}>
          <Plus aria-hidden /> New ticket
        </Link>
      </div>

      <div role="tablist" aria-label="Ticket status" className="flex gap-1 border-b">
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            className="-mb-px border-b-2 border-transparent px-3 py-2 text-sm text-muted-foreground hover:text-foreground aria-selected:border-primary aria-selected:font-medium aria-selected:text-foreground"
            onClick={() => {
              setTab(item.id);
              setStatus("");
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div className="grid gap-2 sm:grid-cols-[1fr_auto_auto]">
        <div className="relative">
          <label htmlFor={ids.search} className="sr-only">
            Search tickets
          </label>
          <Search
            aria-hidden
            className="pointer-events-none absolute top-2 left-2.5 size-4 text-muted-foreground"
          />
          <Input
            id={ids.search}
            type="search"
            placeholder="Search by subject, description or reference"
            className="pl-8"
            maxLength={200}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <div>
          <label htmlFor={ids.status} className="sr-only">
            Status
          </label>
          <NativeSelect
            id={ids.status}
            value={status}
            onChange={(event) => setStatus(event.target.value as CustomerStatus | "")}
          >
            <option value="">Any status</option>
            {tabStatuses(tab).map((value) => (
              <option key={value} value={value}>
                {STATUS_LABELS[value]}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div>
          <label htmlFor={ids.sort} className="sr-only">
            Sort
          </label>
          <NativeSelect
            id={ids.sort}
            value={sort}
            onChange={(event) => setSort(event.target.value as CustomerSort)}
          >
            {SORTS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>

      {list.isPending ? (
        <ListSkeleton />
      ) : list.isError ? (
        <ErrorState
          error={list.error}
          title="Could not load your tickets"
          onRetry={() => void list.refetch()}
        />
      ) : tickets.length === 0 ? (
        filtered ? (
          <EmptyState title="No tickets match your filters">
            Try other words or another status.
          </EmptyState>
        ) : (
          <EmptyState
            title={tab === "resolved" ? "No resolved tickets yet" : "No tickets here yet"}
          >
            {tab !== "resolved" && (
              <>
                Need help? <Link href={`${base}/tickets/new`}>Create a ticket</Link> and we will get
                back to you.
              </>
            )}
          </EmptyState>
        )
      ) : (
        <>
          <ul className="flex flex-col gap-2" aria-label="Tickets" aria-busy={list.isFetching}>
            {tickets.map((ticket) => (
              <TicketRow key={ticket.id} ticket={ticket} href={`${base}/tickets/${ticket.id}`} />
            ))}
          </ul>
          {list.hasNextPage && (
            <Button
              variant="outline"
              className="self-center"
              disabled={list.isFetchingNextPage}
              onClick={() => void list.fetchNextPage()}
            >
              {list.isFetchingNextPage ? "Loading…" : "Load more"}
            </Button>
          )}
          {moreError && <ErrorState error={moreError} title="Could not load more tickets" />}
        </>
      )}
    </section>
  );
}

function TicketRow({ ticket, href }: { ticket: CustomerTicketSummary; href: string }) {
  return (
    <li>
      <Link
        href={href}
        className="flex flex-col gap-1.5 rounded-xl border bg-card p-3 transition-colors outline-none hover:bg-muted/50 focus-visible:ring-3 focus-visible:ring-ring/50"
        data-testid="ticket-row"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-mono text-xs text-muted-foreground">{ticket.reference}</span>
          <StatusBadge status={ticket.status} />
        </div>
        <span className="font-medium break-words">{ticket.subject}</span>
        <span className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {ticket.category && <span>{ticket.category.name}</span>}
          <span>
            Created <time dateTime={ticket.created_at}>{formatDate(ticket.created_at)}</time>
          </span>
          <span>
            Updated <time dateTime={ticket.updated_at}>{formatDateTime(ticket.updated_at)}</time>
          </span>
        </span>
      </Link>
    </li>
  );
}

function ListSkeleton() {
  return (
    <ul className="flex flex-col gap-2" aria-label="Loading tickets" aria-busy>
      {[0, 1, 2].map((index) => (
        <li key={index} className="h-20 animate-pulse rounded-xl border bg-muted/40" />
      ))}
    </ul>
  );
}
