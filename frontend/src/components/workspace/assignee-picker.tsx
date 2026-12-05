"use client";

/**
 * "Assign to…" (P4-T3, D-P4T3-1): admins choose any active agent or admin, or nobody. The staff
 * list is the inbox's (`GET /users?status=active`, cached); the server checks the choice again
 * (active staff of this organisation, `tickets.assign.any`).
 */

import { type ReactNode, useId, useState } from "react";

import { useActiveStaff } from "@/components/inbox/hooks";
import { ErrorState, FormError } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { StaffTicket } from "@/lib/api/types";
import type { Assignee } from "@/lib/workspace/api";
import { filterStaff } from "@/lib/workspace/format";

import type { useTicketAction } from "./hooks";

const ROLE_LABELS: Record<string, string> = { admin: "Admin", agent: "Agent" };

export function AssigneePicker({
  ticket,
  meId,
  action,
}: {
  ticket: StaffTicket;
  meId: string;
  action: ReturnType<typeof useTicketAction>;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [tried, setTried] = useState(false);
  const staff = useActiveStaff(open);
  const searchId = useId();
  const current = ticket.assignee?.id ?? null;
  const busy = action.isPending;

  function openChange(next: boolean) {
    setOpen(next);
    if (!next) {
      setSearch("");
      setTried(false);
    }
  }

  function choose(assignee: Assignee) {
    setTried(true);
    action.mutate({ kind: "assign", assignee }, { onSuccess: () => openChange(false) });
  }

  const matches = filterStaff(staff.data ?? [], search);
  const failed = tried && action.isError && action.variables?.kind === "assign";

  return (
    <Dialog open={open} onOpenChange={openChange}>
      <DialogTrigger render={<Button size="sm" variant="outline" />}>Assign to…</DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Assign ticket</DialogTitle>
          <DialogDescription>
            Choose who works on {ticket.reference}. They are notified.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1">
          <label htmlFor={searchId} className="text-xs font-medium text-muted-foreground">
            Search staff
          </label>
          <Input
            id={searchId}
            type="search"
            value={search}
            placeholder="Name or email"
            autoComplete="off"
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>

        {staff.isPending ? (
          <p aria-busy className="text-sm text-muted-foreground">
            Loading staff…
          </p>
        ) : staff.isError ? (
          <ErrorState
            error={staff.error}
            title="Could not load the staff list"
            onRetry={() => void staff.refetch()}
          />
        ) : (
          <ul aria-label="Staff" className="flex max-h-72 flex-col gap-1 overflow-y-auto">
            {current !== null && !search.trim() && (
              <li>
                <Option disabled={busy} onClick={() => choose(null)}>
                  <span className="font-medium">Unassigned</span>
                  <span className="text-xs text-muted-foreground">Nobody works on it</span>
                </Option>
              </li>
            )}
            {matches.map((person) => {
              const isCurrent = person.id === current;
              return (
                <li key={person.id}>
                  <Option
                    disabled={busy || isCurrent}
                    current={isCurrent}
                    onClick={() => choose(person.id === meId ? "me" : person.id)}
                  >
                    <span className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-medium">
                        {person.full_name}
                        {person.id === meId && " (you)"}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {ROLE_LABELS[person.role] ?? person.role}
                        {isCurrent && " · current assignee"}
                      </span>
                    </span>
                    <span className="truncate text-xs text-muted-foreground">{person.email}</span>
                  </Option>
                </li>
              );
            })}
            {matches.length === 0 && (
              <li className="px-2 py-4 text-center text-sm text-muted-foreground">
                {search.trim() ? `No staff match “${search.trim()}”.` : "No active staff."}
              </li>
            )}
          </ul>
        )}
        {failed && <FormError error={action.error} fallback="The ticket could not be assigned." />}
      </DialogContent>
    </Dialog>
  );
}

function Option({
  disabled,
  current = false,
  onClick,
  children,
}: {
  disabled: boolean;
  current?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      aria-current={current || undefined}
      onClick={onClick}
      className="flex w-full min-w-0 flex-col items-start rounded-lg px-2 py-1.5 text-left hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-60 aria-[current]:bg-muted/60"
    >
      {children}
    </button>
  );
}
