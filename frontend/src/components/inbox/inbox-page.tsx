"use client";

import { Search, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";

import { EmptyState, ErrorState } from "@/components/portal/shared";
import { useDebounced } from "@/components/portal/hooks";
import { useMe } from "@/components/shell/session-guard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { StaffSort, StaffTicketSummary } from "@/lib/api/types";
import { hasPermissions } from "@/lib/auth/route-guard";
import {
  type Day,
  EMPTY_FILTERS,
  hasFilters,
  inboxQuery,
  inboxSearch,
  type InboxState,
  type InboxView,
  parseInboxParams,
  PRIORITIES,
  PRIORITY_LABELS,
  rangeProblem,
  SORTS,
  STATUSES,
  STATUS_LABELS,
  viewDefinition,
  VIEWS,
} from "@/lib/inbox/query";
import { formatDateTime } from "@/lib/portal/format";
import { cn } from "@/lib/utils";

import { PriorityBadge, SlaBadge, TicketStatusBadge } from "./badges";
import { useActiveStaff, useInboxList, useStaffCategories } from "./hooks";

/** `/app/inbox`: the organisation's tickets in built-in views with filters (P4-T1, US-A1). */
export function InboxPage() {
  const me = useMe();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const state = useMemo(() => parseInboxParams(new URLSearchParams(params.toString())), [params]);
  const view = viewDefinition(state.view);
  const isAdmin = hasPermissions(me, ["users.manage"]);

  const navigate = (next: InboxState, mode: "push" | "replace" = "push") => {
    const url = `${pathname}?${inboxSearch(next)}`;
    if (mode === "push") router.push(url, { scroll: false });
    else router.replace(url, { scroll: false });
  };
  const update = (patch: Partial<InboxState>) => navigate({ ...state, ...patch });

  const query = useMemo(() => inboxQuery(state), [state]);
  const list = useInboxList(query);
  const categories = useStaffCategories();
  const staff = useActiveStaff(isAdmin && view.assignee === null);

  const tickets = list.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = hasFilters(state);
  const moreError = list.isFetchNextPageError ? list.error : null;

  return (
    <section className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">Inbox</h1>

      <nav aria-label="Views" className="flex gap-1 overflow-x-auto border-b">
        {VIEWS.map((item) => (
          <Link
            key={item.id}
            href={`${pathname}?${inboxSearch(viewState(item.id))}`}
            aria-current={item.id === state.view ? "page" : undefined}
            scroll={false}
            className="-mb-px border-b-2 border-transparent px-3 py-2 text-sm whitespace-nowrap text-muted-foreground hover:text-foreground aria-[current=page]:border-primary aria-[current=page]:font-medium aria-[current=page]:text-foreground"
          >
            {item.label}
          </Link>
        ))}
      </nav>

      <Filters
        key={state.view}
        state={state}
        isAdmin={isAdmin}
        categories={categories.data ?? []}
        staff={staff.data ?? []}
        onChange={update}
        onSearch={(q) => navigate({ ...state, q }, "replace")}
        onClear={() => navigate({ ...viewState(state.view), sort: state.sort })}
      />

      {list.isPending ? (
        <TableSkeleton />
      ) : list.isError ? (
        <ErrorState
          error={list.error}
          title="Could not load the tickets"
          onRetry={() => void list.refetch()}
        />
      ) : tickets.length === 0 ? (
        filtered ? (
          <EmptyState title="No tickets match your filters">
            Change or clear the filters to see more.
          </EmptyState>
        ) : (
          <EmptyState title={EMPTY_TITLES[state.view]}>{EMPTY_HINTS[state.view]}</EmptyState>
        )
      ) : (
        <>
          <TicketTable tickets={tickets} busy={list.isFetching} />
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

function viewState(view: InboxView): InboxState {
  return { view, ...EMPTY_FILTERS };
}

const EMPTY_TITLES: Record<InboxView, string> = {
  mine: "Nothing assigned to you",
  unassigned: "No unassigned tickets",
  at_risk: "No tickets at risk",
  breaching: "No tickets breaching their SLA",
  escalated: "No escalated tickets",
  all: "No tickets yet",
};

const EMPTY_HINTS: Record<InboxView, ReactNode> = {
  mine: "Tickets assigned to you that are not closed appear here.",
  unassigned: "New tickets without an assignee appear here.",
  at_risk: "Open tickets that have used 80% of the time for their next SLA target appear here.",
  breaching: "Open tickets past the due time of their next SLA target appear here.",
  escalated: "Tickets escalated for attention appear here.",
  all: "Tickets your customers create appear here.",
};

interface FiltersProps {
  state: InboxState;
  isAdmin: boolean;
  categories: { id: string; name: string; is_active: boolean }[];
  staff: { id: string; full_name: string }[];
  onChange: (patch: Partial<InboxState>) => void;
  onSearch: (q: string) => void;
  onClear: () => void;
}

function Filters({ state, isAdmin, categories, staff, onChange, onSearch, onClear }: FiltersProps) {
  const view = viewDefinition(state.view);
  const ids = {
    search: useId(),
    category: useId(),
    assignee: useId(),
    sort: useId(),
  };

  // The search box is typed into locally; the URL follows once typing pauses. A URL change from
  // elsewhere (back button, Clear) replaces what is in the box.
  const [search, setSearch] = useState(state.q);
  const [shownQ, setShownQ] = useState(state.q);
  if (state.q !== shownQ) {
    setShownQ(state.q);
    setSearch(state.q);
  }
  const settled = useDebounced(search, 300);
  const lastSent = useRef(settled);
  useEffect(() => {
    if (settled === lastSent.current) return;
    lastSent.current = settled;
    if (settled !== state.q) onSearch(settled);
  }, [settled, state.q, onSearch]);

  const toggle = <T extends string>(values: readonly T[], value: T): T[] =>
    values.includes(value) ? values.filter((item) => item !== value) : [...values, value];

  const createdProblem = rangeProblem(state.createdFrom, state.createdTo);
  const updatedProblem = rangeProblem(state.updatedFrom, state.updatedTo);

  return (
    <div className="flex flex-col gap-3" data-testid="inbox-filters">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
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
          <label htmlFor={ids.sort} className="sr-only">
            Sort
          </label>
          <NativeSelect
            id={ids.sort}
            value={state.sort}
            onChange={(event) => onChange({ sort: event.target.value as StaffSort })}
          >
            {SORTS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>

      {view.fixedStatuses === null && (
        <ToggleGroup label="Status">
          {STATUSES.map((status) => (
            <Toggle
              key={status}
              pressed={state.statuses.includes(status)}
              onClick={() => onChange({ statuses: toggle(state.statuses, status) })}
            >
              {STATUS_LABELS[status]}
            </Toggle>
          ))}
        </ToggleGroup>
      )}

      <ToggleGroup label="Priority">
        {PRIORITIES.map((priority) => (
          <Toggle
            key={priority}
            pressed={state.priorities.includes(priority)}
            onClick={() => onChange({ priorities: toggle(state.priorities, priority) })}
          >
            {PRIORITY_LABELS[priority]}
          </Toggle>
        ))}
      </ToggleGroup>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.category} className="text-xs font-medium text-muted-foreground">
            Category
          </label>
          <NativeSelect
            id={ids.category}
            value={state.categoryId}
            onChange={(event) => onChange({ categoryId: event.target.value })}
          >
            <option value="">Any category</option>
            {categories.map((category) => (
              <option key={category.id} value={category.id}>
                {category.is_active ? category.name : `${category.name} (inactive)`}
              </option>
            ))}
          </NativeSelect>
        </div>
        {view.assignee === null && (
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.assignee} className="text-xs font-medium text-muted-foreground">
              Assignee
            </label>
            <NativeSelect
              id={ids.assignee}
              value={state.assignee}
              onChange={(event) => onChange({ assignee: event.target.value })}
            >
              <option value="any">Anyone</option>
              <option value="me">Me</option>
              <option value="none">Unassigned</option>
              {isAdmin &&
                staff.map((user) => (
                  <option key={user.id} value={user.id}>
                    {user.full_name}
                  </option>
                ))}
            </NativeSelect>
          </div>
        )}
        <DateRange
          label="Created"
          from={state.createdFrom}
          to={state.createdTo}
          problem={createdProblem}
          onChange={(from, to) => onChange({ createdFrom: from, createdTo: to })}
        />
        <DateRange
          label="Updated"
          from={state.updatedFrom}
          to={state.updatedTo}
          problem={updatedProblem}
          onChange={(from, to) => onChange({ updatedFrom: from, updatedTo: to })}
        />
      </div>

      {hasFilters(state) && (
        <Button variant="ghost" size="sm" className="self-start" onClick={onClear}>
          <X aria-hidden /> Clear filters
        </Button>
      )}
    </div>
  );
}

function ToggleGroup({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1.5">
      <span aria-hidden className="mr-1 text-xs font-medium text-muted-foreground">
        {label}
      </span>
      {children}
    </div>
  );
}

function Toggle({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        "rounded-full border px-2.5 py-0.5 text-xs transition-colors outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50",
        pressed && "border-primary bg-primary text-primary-foreground hover:bg-primary/90",
      )}
    >
      {children}
    </button>
  );
}

function DateRange({
  label,
  from,
  to,
  problem,
  onChange,
}: {
  label: string;
  from: Day;
  to: Day;
  problem: string | null;
  onChange: (from: Day, to: Day) => void;
}) {
  const ids = { from: useId(), to: useId(), problem: useId() };
  return (
    // min-w-0: a fieldset is at least as wide as its content by default, which would push two
    // date inputs past a phone's width.
    <fieldset className="flex min-w-0 flex-col gap-1">
      <legend className="text-xs font-medium text-muted-foreground">{label}</legend>
      <div className="flex items-center gap-1">
        <label htmlFor={ids.from} className="sr-only">
          {label} from
        </label>
        <Input
          id={ids.from}
          type="date"
          className="min-w-0 flex-1"
          value={from}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? ids.problem : undefined}
          onChange={(event) => onChange(event.target.value, to)}
        />
        <span aria-hidden className="text-muted-foreground">
          –
        </span>
        <label htmlFor={ids.to} className="sr-only">
          {label} to
        </label>
        <Input
          id={ids.to}
          type="date"
          className="min-w-0 flex-1"
          value={to}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? ids.problem : undefined}
          onChange={(event) => onChange(from, event.target.value)}
        />
      </div>
      {problem && (
        <p id={ids.problem} className="text-xs text-destructive">
          {problem}
        </p>
      )}
    </fieldset>
  );
}

function TicketTable({ tickets, busy }: { tickets: StaffTicketSummary[]; busy: boolean }) {
  return (
    <div className="rounded-xl border" aria-busy={busy}>
      <Table aria-label="Tickets">
        <TableHeader>
          <TableRow>
            <TableHead>Ticket</TableHead>
            <TableHead className="hidden sm:table-cell">Customer</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Priority</TableHead>
            <TableHead>SLA</TableHead>
            <TableHead className="hidden lg:table-cell">Category</TableHead>
            <TableHead className="hidden md:table-cell">Assignee</TableHead>
            <TableHead className="hidden md:table-cell">Updated</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {tickets.map((ticket) => (
            // The subject links to the ticket workspace (P4-T2); the whole row is not a link,
            // so the table stays a table for screen readers.
            <TableRow key={ticket.id} data-testid="inbox-row" data-reference={ticket.reference}>
              <TableCell className="max-w-xs min-w-40">
                <span className="block font-mono text-xs text-muted-foreground">
                  {ticket.reference}
                </span>
                <Link
                  href={`/app/tickets/${ticket.id}`}
                  className="block truncate font-medium hover:underline focus-visible:underline"
                  title={ticket.subject}
                >
                  {ticket.subject}
                </Link>
              </TableCell>
              <TableCell className="hidden max-w-48 truncate sm:table-cell">
                {customerName(ticket.customer)}
              </TableCell>
              <TableCell>
                <TicketStatusBadge status={ticket.status} />
              </TableCell>
              <TableCell>
                <PriorityBadge priority={ticket.priority} />
              </TableCell>
              <TableCell className="whitespace-nowrap">
                <SlaBadge sla={ticket.sla} status={ticket.status} />
              </TableCell>
              <TableCell className="hidden lg:table-cell">
                {ticket.category?.name ?? <span className="text-muted-foreground">None</span>}
              </TableCell>
              <TableCell className="hidden md:table-cell">
                {ticket.assignee?.full_name ?? (
                  <span className="text-muted-foreground">Unassigned</span>
                )}
              </TableCell>
              <TableCell className="hidden whitespace-nowrap text-muted-foreground md:table-cell">
                <time dateTime={ticket.updated_at}>{formatDateTime(ticket.updated_at)}</time>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function customerName(customer: StaffTicketSummary["customer"]): string {
  return customer.full_name || customer.email || "Customer";
}

function TableSkeleton() {
  return (
    <ul className="flex flex-col gap-2" aria-label="Loading tickets" aria-busy>
      {[0, 1, 2, 3].map((index) => (
        <li key={index} className="h-12 animate-pulse rounded-lg border bg-muted/40" />
      ))}
    </ul>
  );
}
