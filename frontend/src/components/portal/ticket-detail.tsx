"use client";

import { ArrowLeft, CheckCircle2, Download, Star } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useId, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/client";
import type { AttachmentOut, CustomerMessage, CustomerTicket } from "@/lib/api/types";
import { isTicketId } from "@/lib/portal/api";
import { checkFiles, formatBytes } from "@/lib/portal/files";
import { describeError, formatDateTime, timeline } from "@/lib/portal/format";
import {
  feedbackSchema,
  fieldErrors,
  MAX_BODY,
  reopenSchema,
  replySchema,
} from "@/lib/portal/forms";
import { cn } from "@/lib/utils";

import { useMe } from "@/components/shell/session-guard";

import {
  useConfirmResolved,
  useDownload,
  useMessages,
  useRate,
  useReopen,
  useReply,
  useTicket,
} from "./hooks";
import { EmptyState, ErrorState, FieldMessage, FilePicker, FormError, StatusBadge } from "./shared";

/** `/portal/[orgSlug]/tickets/[ticketId]` (UI spec §2.2, US-C4, US-C5, FR-2.11). */
export function TicketDetailPage({ ticketId }: { ticketId: string }) {
  const me = useMe();
  const base = `/portal/${me.organization.slug}`;
  const back = (
    <Link href={base} className="flex w-fit items-center gap-1 text-sm hover:underline">
      <ArrowLeft aria-hidden className="size-4" /> My tickets
    </Link>
  );
  if (!isTicketId(ticketId)) {
    return (
      <section className="flex flex-col gap-4">
        {back}
        <NotFound base={base} />
      </section>
    );
  }
  return (
    <section className="flex flex-col gap-5">
      {back}
      <TicketView ticketId={ticketId} base={base} />
    </section>
  );
}

function NotFound({ base }: { base: string }) {
  return (
    <EmptyState title="Ticket not found">
      It does not exist or is not one of your tickets. <Link href={base}>See your tickets</Link>.
    </EmptyState>
  );
}

function TicketView({ ticketId, base }: { ticketId: string; base: string }) {
  const ticket = useTicket(ticketId);
  if (ticket.isPending) {
    return (
      <div className="flex flex-col gap-3" aria-busy aria-label="Loading ticket">
        <div className="h-6 w-40 animate-pulse rounded bg-muted" />
        <div className="h-24 animate-pulse rounded-xl bg-muted/50" />
      </div>
    );
  }
  if (ticket.isError) {
    if (ticket.error instanceof ApiError && ticket.error.status === 404) {
      return <NotFound base={base} />;
    }
    return (
      <ErrorState
        error={ticket.error}
        title="Could not load this ticket"
        onRetry={() => void ticket.refetch()}
      />
    );
  }
  const data = ticket.data;
  return (
    <>
      <TicketHeader ticket={data} />
      <Timeline ticket={data} />
      <Actions ticket={data} />
      <Conversation ticketId={data.id} />
      {(data.status === "open" || data.status === "in_progress" || data.status === "pending") && (
        <ReplyForm ticket={data} />
      )}
    </>
  );
}

function TicketHeader({ ticket }: { ticket: CustomerTicket }) {
  return (
    <header className="flex flex-col gap-2">
      <title>{`${ticket.reference} · ResolveAI`}</title>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-semibold" data-testid="ticket-reference">
          {ticket.reference}
        </span>
        <StatusBadge status={ticket.status} />
        {ticket.category && (
          <span className="text-xs text-muted-foreground">{ticket.category.name}</span>
        )}
      </div>
      <h1 className="text-xl font-semibold break-words">{ticket.subject}</h1>
      <p className="text-xs text-muted-foreground">
        Created <time dateTime={ticket.created_at}>{formatDateTime(ticket.created_at)}</time> · Last
        update <time dateTime={ticket.updated_at}>{formatDateTime(ticket.updated_at)}</time>
      </p>
    </header>
  );
}

function Timeline({ ticket }: { ticket: CustomerTicket }) {
  return (
    <ol aria-label="Status timeline" className="flex flex-col gap-2 sm:flex-row sm:gap-6">
      {timeline(ticket).map((step) => (
        <li key={step.key} className="flex items-center gap-2 text-sm">
          <CheckCircle2 aria-hidden className="size-4 text-primary" />
          <span className="font-medium">{step.label}</span>
          <time dateTime={step.at} className="text-muted-foreground">
            {formatDateTime(step.at)}
          </time>
        </li>
      ))}
    </ol>
  );
}

// ------------------------------------------------------------------------------ actions

function Actions({ ticket }: { ticket: CustomerTicket }) {
  return (
    <div className="flex flex-col gap-3">
      {ticket.status === "pending" && (
        <Alert>
          <AlertTitle>We are waiting for your reply</AlertTitle>
          <AlertDescription>Answer below so we can continue.</AlertDescription>
        </Alert>
      )}
      {ticket.status === "resolved" && <ResolvedPanel ticket={ticket} />}
      {ticket.status === "closed" && (
        <p className="text-sm text-muted-foreground" data-testid="closed-note">
          This ticket is closed. If you need more help, create a new ticket.
        </p>
      )}
      {ticket.feedback ? (
        <p className="text-sm" data-testid="feedback-given">
          You rated this ticket {ticket.feedback.rating} out of 5. Thank you for your feedback.
        </p>
      ) : (
        ticket.can_rate && <RatingForm ticketId={ticket.id} />
      )}
    </div>
  );
}

function ResolvedPanel({ ticket }: { ticket: CustomerTicket }) {
  const confirm = useConfirmResolved(ticket.id);
  const [reopening, setReopening] = useState(false);
  return (
    <div className="flex flex-col gap-3 rounded-xl border p-4" data-testid="resolved-panel">
      <div>
        <p className="font-medium">Is your problem solved?</p>
        <p className="text-sm text-muted-foreground">
          {ticket.can_reopen && ticket.reopen_until
            ? `If not, you can reopen this ticket until ${formatDateTime(ticket.reopen_until)}.`
            : "The time to reopen this ticket has passed. Create a new ticket if you need more help."}
        </p>
      </div>
      {!reopening && (
        <div className="flex flex-wrap gap-2">
          <Button disabled={confirm.isPending} onClick={() => confirm.mutate()}>
            {confirm.isPending ? "Saving…" : "Yes, this is solved"}
          </Button>
          {ticket.can_reopen && (
            <Button
              variant="outline"
              disabled={confirm.isPending}
              onClick={() => setReopening(true)}
            >
              No, reopen ticket
            </Button>
          )}
        </div>
      )}
      <FormError error={confirm.error} fallback="The ticket could not be closed." />
      {reopening && ticket.can_reopen && (
        <ReopenForm ticketId={ticket.id} onCancel={() => setReopening(false)} />
      )}
    </div>
  );
}

function ReopenForm({ ticketId, onCancel }: { ticketId: string; onCancel: () => void }) {
  const reopen = useReopen(ticketId);
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string>();
  const id = useId();

  function submit(event: FormEvent) {
    event.preventDefault();
    const invalid = fieldErrors(reopenSchema, { message });
    setError(invalid?.message);
    if (!invalid) reopen.mutate(message.trim());
  }

  return (
    <form className="flex flex-col gap-2" onSubmit={submit} noValidate>
      <Label htmlFor={id}>What is still wrong?</Label>
      <Textarea
        id={id}
        value={message}
        rows={3}
        maxLength={MAX_BODY}
        disabled={reopen.isPending}
        aria-invalid={!!error}
        aria-describedby={`${id}-error`}
        onChange={(event) => setMessage(event.target.value)}
      />
      <FieldMessage id={`${id}-error`} message={error} />
      <FormError error={reopen.error} fallback="The ticket could not be reopened." />
      <div className="flex gap-2">
        <Button type="submit" disabled={reopen.isPending}>
          {reopen.isPending ? "Reopening…" : "Reopen ticket"}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel} disabled={reopen.isPending}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function RatingForm({ ticketId }: { ticketId: string }) {
  const rate = useRate(ticketId);
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const commentId = useId();
  const ratingError = useId();

  function submit(event: FormEvent) {
    event.preventDefault();
    const invalid = fieldErrors(feedbackSchema, { rating, comment });
    setErrors(invalid ?? {});
    if (invalid) return;
    const trimmed = comment.trim();
    rate.mutate({ rating, ...(trimmed ? { comment: trimmed } : {}) });
  }

  return (
    <form
      className="flex flex-col gap-3 rounded-xl border p-4"
      onSubmit={submit}
      noValidate
      data-testid="rating-form"
    >
      <fieldset className="flex flex-col gap-2" aria-describedby={ratingError}>
        <legend className="mb-1 font-medium">How did we do?</legend>
        <div className="flex gap-1" role="radiogroup" aria-label="Rating from 1 to 5">
          {[1, 2, 3, 4, 5].map((value) => (
            <label key={value} className="cursor-pointer">
              <input
                type="radio"
                name="rating"
                value={value}
                className="peer sr-only"
                checked={rating === value}
                disabled={rate.isPending}
                onChange={() => setRating(value)}
                aria-label={`${value} out of 5`}
              />
              <Star
                aria-hidden
                className={cn(
                  "size-7 rounded-sm text-muted-foreground peer-focus-visible:ring-3 peer-focus-visible:ring-ring/50",
                  value <= rating && "fill-amber-400 text-amber-500",
                )}
              />
            </label>
          ))}
        </div>
        <FieldMessage id={ratingError} message={errors.rating} />
      </fieldset>
      <div className="flex flex-col gap-2">
        <Label htmlFor={commentId}>
          Comment <span className="font-normal text-muted-foreground">(optional)</span>
        </Label>
        <Textarea
          id={commentId}
          value={comment}
          rows={2}
          maxLength={2000}
          disabled={rate.isPending}
          aria-invalid={!!errors.comment}
          onChange={(event) => setComment(event.target.value)}
        />
        <FieldMessage id={`${commentId}-error`} message={errors.comment} />
      </div>
      <FormError error={rate.error} fallback="Your rating could not be saved." />
      <div>
        <Button type="submit" disabled={rate.isPending}>
          {rate.isPending ? "Sending…" : "Send rating"}
        </Button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------- conversation

function Conversation({ ticketId }: { ticketId: string }) {
  const messages = useMessages(ticketId);
  return (
    <section aria-labelledby="conversation-heading" className="flex flex-col gap-3">
      <h2 id="conversation-heading" className="font-semibold">
        Conversation
      </h2>
      {messages.isPending ? (
        <div className="h-24 animate-pulse rounded-xl bg-muted/50" aria-busy />
      ) : messages.isError ? (
        <ErrorState
          error={messages.error}
          title="Could not load the conversation"
          onRetry={() => void messages.refetch()}
        />
      ) : (
        <ol className="flex flex-col gap-3" aria-label="Messages">
          {messages.data.map((message) => (
            <MessageItem key={message.id} message={message} />
          ))}
        </ol>
      )}
    </section>
  );
}

function author(message: CustomerMessage): string {
  if (message.author_type === "customer") return "You";
  if (message.author_type === "system") return "System";
  return message.author_name ?? "Support team";
}

function MessageItem({ message }: { message: CustomerMessage }) {
  const mine = message.author_type === "customer";
  return (
    <li
      className={cn(
        "flex flex-col gap-2 rounded-xl border p-3",
        mine ? "bg-card sm:ml-8" : "bg-muted/40 sm:mr-8",
      )}
      data-testid="message"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs">
        <span className="font-medium">{author(message)}</span>
        <time dateTime={message.created_at} className="text-muted-foreground">
          {formatDateTime(message.created_at)}
        </time>
      </div>
      <p className="text-sm break-words whitespace-pre-wrap">{message.body}</p>
      {message.attachments.length > 0 && (
        <ul className="flex flex-wrap gap-2" aria-label="Attachments">
          {message.attachments.map((file) => (
            <li key={file.id}>
              <DownloadButton file={file} />
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function DownloadButton({ file }: { file: AttachmentOut }) {
  const download = useDownload();
  return (
    <span className="flex flex-col gap-1">
      <Button
        variant="outline"
        size="sm"
        disabled={download.isPending}
        onClick={() => download.mutate({ id: file.id, filename: file.filename })}
        aria-label={`Download ${file.filename}`}
      >
        <Download aria-hidden />
        <span className="max-w-48 truncate">{file.filename}</span>
        <span className="text-muted-foreground">({formatBytes(file.size_bytes)})</span>
      </Button>
      {download.isError && (
        <span className="text-xs text-destructive" role="alert">
          {describeError(download.error, "The download failed.").message}
        </span>
      )}
    </span>
  );
}

function ReplyForm({ ticket }: { ticket: CustomerTicket }) {
  const reply = useReply(ticket.id);
  const [body, setBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string>();
  const id = useId();

  function submit(event: FormEvent) {
    event.preventDefault();
    const invalid = fieldErrors(replySchema, { body });
    setError(invalid?.body);
    if (invalid || checkFiles(files).length > 0) return;
    reply.mutate(
      { body: body.trim(), files },
      {
        onSuccess: () => {
          setBody("");
          setFiles([]);
        },
      },
    );
  }

  return (
    <form className="flex flex-col gap-3" onSubmit={submit} noValidate aria-label="Reply">
      <Label htmlFor={id}>Your reply</Label>
      <Textarea
        id={id}
        value={body}
        rows={4}
        maxLength={MAX_BODY}
        disabled={reply.isPending}
        aria-invalid={!!error}
        aria-describedby={`${id}-error`}
        onChange={(event) => setBody(event.target.value)}
      />
      <FieldMessage id={`${id}-error`} message={error} />
      <FilePicker files={files} onChange={setFiles} disabled={reply.isPending} />
      <FormError error={reply.error} fallback="Your reply could not be sent." />
      <div>
        <Button type="submit" disabled={reply.isPending || checkFiles(files).length > 0}>
          {reply.isPending ? "Sending…" : "Send reply"}
        </Button>
      </div>
    </form>
  );
}
