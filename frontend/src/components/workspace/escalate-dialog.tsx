"use client";

/**
 * Escalate (FR-2.9, P4-T3): a reason is required; the server moves the ticket to Escalated,
 * records the reason in its history and notifies the admins. The assignee stays (D-P4T3-3), and
 * customers keep seeing the ticket as In progress (D-3.1).
 */

import { type FormEvent, useId, useState } from "react";

import { FieldMessage, FormError } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import type { StaffTicket } from "@/lib/api/types";
import { ESCALATION_REASON_MAX, escalationReasonProblem } from "@/lib/workspace/format";

import type { useTicketAction } from "./hooks";

export function EscalateDialog({
  ticket,
  action,
}: {
  ticket: StaffTicket;
  action: ReturnType<typeof useTicketAction>;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [tried, setTried] = useState(false);
  const ids = { reason: useId(), problem: useId(), count: useId() };
  const busy = action.isPending;
  const length = reason.trim().length;

  function openChange(next: boolean) {
    setOpen(next);
    if (!next) {
      setReason("");
      setProblem(null);
      setTried(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = escalationReasonProblem(reason);
    setProblem(found);
    if (found) return;
    setTried(true);
    action.mutate(
      { kind: "escalate", reason: reason.trim() },
      { onSuccess: () => openChange(false) },
    );
  }

  const failed = tried && action.isError && action.variables?.kind === "escalate";

  return (
    <Dialog open={open} onOpenChange={openChange}>
      <DialogTrigger render={<Button size="sm" variant="outline" />}>Escalate</DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <form noValidate aria-label="Escalate ticket" onSubmit={submit} className="contents">
          <DialogHeader>
            <DialogTitle>Escalate {ticket.reference}</DialogTitle>
            <DialogDescription>
              The admins are notified. The customer still sees the ticket as In progress.
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.reason} className="text-sm font-medium">
              Reason
            </label>
            <Textarea
              id={ids.reason}
              value={reason}
              rows={4}
              required
              aria-invalid={problem ? true : undefined}
              aria-describedby={`${ids.count}${problem ? ` ${ids.problem}` : ""}`}
              onChange={(event) => {
                setReason(event.target.value);
                if (problem) setProblem(null);
              }}
            />
            <span
              id={ids.count}
              className={`text-xs ${length > ESCALATION_REASON_MAX ? "text-destructive" : "text-muted-foreground"}`}
            >
              {length.toLocaleString("en")} / {ESCALATION_REASON_MAX.toLocaleString("en")}
            </span>
            <FieldMessage id={ids.problem} message={problem ?? undefined} />
          </div>
          {failed && (
            <FormError error={action.error} fallback="The ticket could not be escalated." />
          )}
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>Cancel</DialogClose>
            <Button type="submit" disabled={busy}>
              {busy ? "Escalating…" : "Escalate"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
