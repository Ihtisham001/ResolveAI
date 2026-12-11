"use client";

/**
 * Similar tickets (P6-T3; US-A4, FR-5.2 to FR-5.4): the organisation's five most similar tickets
 * by text, with their status, similarity and the latest agent reply, so an agent can reuse an
 * answer or spot a repeat.
 *
 * A "Possible duplicate" hint appears at or above the organisation's threshold (Settings → AI
 * triage). It is a hint, not a finding: the threshold was set from an intent-similarity
 * evaluation, not from measured duplicate accuracy, so linking always needs an agent's
 * confirmation. Linking never closes, merges or changes either ticket; it is recorded in both
 * tickets' history. "Not a duplicate" hides the hint for that pair.
 */

import { Link2, Link2Off, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { TicketStatusBadge } from "@/components/inbox/badges";
import { ErrorState, FormError } from "@/components/portal/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type {
  LinkedTicket,
  SimilarTicket,
  SimilarTickets,
  StaffTicket,
  TicketLink,
} from "@/lib/api/types";
import { formatDate } from "@/lib/portal/format";
import { percent } from "@/lib/workspace/ai";
import type { LinkDecision } from "@/lib/workspace/api";
import { cn } from "@/lib/utils";

import { useLinkDecision, useSimilarTickets, useTicketLinks } from "./hooks";

type Decide = (decision: LinkDecision) => void;

export function SimilarPanel({
  ticket,
  permissions,
  className,
}: {
  ticket: StaffTicket;
  permissions: readonly string[];
  className?: string;
}) {
  const mayChange = permissions.includes("tickets.update");
  const [since] = useState(() => Date.now());
  const similar = useSimilarTickets(ticket.id, true, since);
  const links = useTicketLinks(ticket.id);
  const decision = useLinkDecision(ticket.id);
  const [confirming, setConfirming] = useState<LinkedTicket | null>(null);

  const decide: Decide = (next) => decision.mutate(next);
  const pending = decision.isPending ? decision.variables?.target : undefined;

  return (
    <section
      aria-labelledby="similar-heading"
      data-testid="similar-panel"
      className={cn("flex min-w-0 flex-col gap-3 rounded-xl border bg-card p-4 text-sm", className)}
    >
      <h2 id="similar-heading" className="flex items-center gap-1.5 text-base font-semibold">
        <Sparkles aria-hidden className="size-4 text-primary" /> Similar tickets
      </h2>

      {similar.isPending ? (
        <div
          role="status"
          aria-busy
          aria-label="Loading similar tickets"
          className="flex flex-col gap-2"
        >
          <div className="h-10 animate-pulse rounded-lg bg-muted/50" />
          <div className="h-10 animate-pulse rounded-lg bg-muted/50" />
        </div>
      ) : similar.isError ? (
        <ErrorState
          error={similar.error}
          title="Could not load similar tickets"
          onRetry={() => void similar.refetch()}
        />
      ) : (
        <SimilarList
          data={similar.data}
          mayChange={mayChange}
          pending={pending}
          onConfirm={setConfirming}
          onDecide={decide}
        />
      )}

      <LinkedList
        links={links.data?.items ?? []}
        mayChange={mayChange}
        pending={pending}
        onDecide={decide}
      />
      {decision.isError && (
        <FormError error={decision.error} fallback="The link could not be changed." />
      )}

      <ConfirmDuplicate
        ticket={ticket}
        other={confirming}
        busy={decision.isPending}
        onClose={() => setConfirming(null)}
        onConfirm={(other) =>
          decision.mutate(
            {
              kind: "confirm",
              target: other.id,
              linkType: "duplicate",
              origin: similarItemOrigin(similar.data, other.id),
            },
            { onSuccess: () => setConfirming(null) },
          )
        }
      />
    </section>
  );
}

function similarItemOrigin(data: SimilarTickets | undefined, id: string): LinkDecision["origin"] {
  const item = data?.items.find((i) => i.ticket.id === id);
  return item?.possible_duplicate ? "suggestion" : "manual";
}

function SimilarList({
  data,
  mayChange,
  pending,
  onConfirm,
  onDecide,
}: {
  data: SimilarTickets;
  mayChange: boolean;
  pending?: string;
  onConfirm: (ticket: LinkedTicket) => void;
  onDecide: Decide;
}) {
  if (data.state === "unavailable") {
    return (
      <p className="text-muted-foreground" data-testid="similar-unavailable">
        Similar tickets are unavailable: no text-similarity model is active.
      </p>
    );
  }
  if (data.state === "pending") {
    return (
      <p className="text-muted-foreground" data-testid="similar-pending">
        Looking for similar tickets… this usually takes a few seconds.
      </p>
    );
  }
  if (data.items.length === 0) {
    return (
      <p className="text-muted-foreground" data-testid="similar-empty">
        No similar tickets from the last {data.window_days} days.
      </p>
    );
  }
  return (
    <>
      <ol aria-label="Most similar tickets" className="flex flex-col gap-2">
        {data.items.map((item) => (
          <SimilarItem
            key={item.ticket.id}
            item={item}
            mayChange={mayChange}
            busy={pending === item.ticket.id}
            onConfirm={onConfirm}
            onDecide={onDecide}
          />
        ))}
      </ol>
      <p className="text-xs text-muted-foreground" data-testid="similar-caption">
        Ranked by similarity of the ticket text
        {data.model ? ` (${data.model.version})` : ""}.{" "}
        {data.suggestions_enabled
          ? `"Possible duplicate" from ${percent(data.duplicate_threshold)}, your organisation's setting. `
          : "Duplicate hints are off for your organisation. "}
        Similar wording is not proof of a duplicate; check before linking.
      </p>
    </>
  );
}

function SimilarItem({
  item,
  mayChange,
  busy,
  onConfirm,
  onDecide,
}: {
  item: SimilarTicket;
  mayChange: boolean;
  busy: boolean;
  onConfirm: (ticket: LinkedTicket) => void;
  onDecide: Decide;
}) {
  const duplicate = item.links.find((link) => link.link_type === "duplicate");
  const linked = duplicate?.status === "confirmed";
  const rejected = duplicate?.status === "rejected";
  return (
    <li
      className={cn(
        "flex min-w-0 flex-col gap-1 rounded-lg border p-2.5",
        item.possible_duplicate && "border-amber-300 dark:border-amber-400/40",
      )}
      data-testid="similar-item"
    >
      <TicketLine ticket={item.ticket} similarity={item.similarity} />
      <div className="flex flex-wrap items-center gap-1.5">
        {item.possible_duplicate && (
          <Badge variant="attention" data-testid="possible-duplicate">
            Possible duplicate
          </Badge>
        )}
        {linked && <Badge variant="success">Linked as duplicate</Badge>}
        {rejected && <Badge variant="outline">Not a duplicate</Badge>}
      </div>
      {mayChange && (
        <div className="flex flex-wrap gap-1.5">
          {linked ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() =>
                onDecide({
                  kind: "reject",
                  target: item.ticket.id,
                  linkType: "duplicate",
                  origin: "manual",
                })
              }
            >
              <Link2Off aria-hidden /> Unlink
            </Button>
          ) : (
            <Button
              size="sm"
              variant={item.possible_duplicate ? "default" : "outline"}
              disabled={busy}
              onClick={() => onConfirm(item.ticket)}
            >
              <Link2 aria-hidden /> Mark as duplicate
            </Button>
          )}
          {item.possible_duplicate && (
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() =>
                onDecide({
                  kind: "reject",
                  target: item.ticket.id,
                  linkType: "duplicate",
                  origin: "suggestion",
                })
              }
            >
              Not a duplicate
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

function TicketLine({ ticket, similarity }: { ticket: LinkedTicket; similarity?: number | null }) {
  return (
    <>
      <div className="flex min-w-0 items-center gap-2">
        <Link
          href={`/app/tickets/${ticket.id}`}
          className="font-mono text-xs text-muted-foreground underline-offset-2 hover:underline"
        >
          {ticket.reference}
        </Link>
        <TicketStatusBadge status={ticket.status} />
        {similarity !== undefined && similarity !== null && (
          <span
            className="ml-auto text-xs tabular-nums text-muted-foreground"
            title="Text similarity (cosine)"
          >
            {percent(Math.max(similarity, 0))}
          </span>
        )}
      </div>
      <Link
        href={`/app/tickets/${ticket.id}`}
        className="line-clamp-2 font-medium break-words underline-offset-2 hover:underline"
      >
        {ticket.subject}
      </Link>
      <span className="text-xs text-muted-foreground">
        {ticket.category?.name ?? "No category"} · opened {formatDate(ticket.created_at)}
        {ticket.resolved_at ? ` · resolved ${formatDate(ticket.resolved_at)}` : ""}
      </span>
      {ticket.latest_agent_reply && (
        <p className="line-clamp-3 border-l-2 pl-2 text-xs break-words text-muted-foreground">
          <span className="font-medium">Latest reply: </span>
          {ticket.latest_agent_reply}
        </p>
      )}
    </>
  );
}

function LinkedList({
  links,
  mayChange,
  pending,
  onDecide,
}: {
  links: TicketLink[];
  mayChange: boolean;
  pending?: string;
  onDecide: Decide;
}) {
  if (links.length === 0) return null;
  return (
    <div className="flex flex-col gap-2 border-t pt-3" data-testid="linked-tickets">
      <h3 className="text-sm font-semibold">Linked tickets</h3>
      <ul className="flex flex-col gap-2">
        {links.map((link) => (
          <li key={link.id} className="flex min-w-0 flex-col gap-1">
            <TicketLine ticket={link.ticket} />
            <span className="text-xs text-muted-foreground">
              {link.link_type === "duplicate" ? "Duplicate" : "Related"}
              {link.decided_by ? `, linked by ${link.decided_by.full_name}` : ""} on{" "}
              {formatDate(link.decided_at)}
            </span>
            {mayChange && (
              <Button
                size="sm"
                variant="ghost"
                className="w-fit"
                disabled={pending === link.ticket.id}
                onClick={() =>
                  onDecide({
                    kind: "reject",
                    target: link.ticket.id,
                    linkType: link.link_type,
                    origin: "manual",
                  })
                }
              >
                <Link2Off aria-hidden /> Unlink
              </Button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ConfirmDuplicate({
  ticket,
  other,
  busy,
  onClose,
  onConfirm,
}: {
  ticket: StaffTicket;
  other: LinkedTicket | null;
  busy: boolean;
  onClose: () => void;
  onConfirm: (other: LinkedTicket) => void;
}) {
  return (
    <Dialog open={other !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Mark as duplicate?</DialogTitle>
          <DialogDescription>
            {ticket.reference} and {other?.reference} will be linked as duplicates. Both stay as
            they are: nothing is closed, merged or deleted, and the link is shown in both
            tickets&apos; history.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose render={<Button variant="outline" />}>Cancel</DialogClose>
          <Button disabled={busy || other === null} onClick={() => other && onConfirm(other)}>
            Link as duplicate
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
