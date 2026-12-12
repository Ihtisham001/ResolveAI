"use client";

import { ArrowLeft, Download, Lock } from "lucide-react";
import Link from "next/link";
import { type FormEvent, type ReactNode, useId, useState } from "react";

import { PriorityBadge, SlaBadge, TicketStatusBadge } from "@/components/inbox/badges";
import { SlaTargets } from "./sla-targets";
import { useStaffCategories } from "@/components/inbox/hooks";
import {
  EmptyState,
  ErrorState,
  FieldMessage,
  FilePicker,
  FormError,
} from "@/components/portal/shared";
import { useMe } from "@/components/shell/session-guard";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/client";
import type {
  AttachmentOut,
  StaffMessage,
  StaffStatusTarget,
  StaffTicket,
  TicketPriority,
} from "@/lib/api/types";
import { isUuid, PRIORITIES, PRIORITY_LABELS, STATUS_LABELS } from "@/lib/inbox/query";
import { insertDraft } from "@/lib/workspace/assistant";
import { checkFiles, formatBytes } from "@/lib/portal/files";
import { describeError, formatDateTime } from "@/lib/portal/format";
import { fieldErrors, MAX_BODY, replySchema } from "@/lib/portal/forms";
import {
  assignmentActions,
  describeEvent,
  mayEscalate,
  mayPickAssignee,
  mayReplyPublicly,
  nameBook,
} from "@/lib/workspace/format";
import { cn } from "@/lib/utils";

import { AiPanel } from "./ai-panel";
import { AssigneePicker } from "./assignee-picker";
import { CustomerPanel } from "./customer-panel";
import { EscalateDialog } from "./escalate-dialog";
import {
  type TicketAction,
  useAddMessage,
  useDecideSuggestion,
  useStaffDownload,
  useStaffMessages,
  useStaffTicket,
  useTicketAction,
  useTicketEvents,
} from "./hooks";
import { KnowledgePanel } from "./knowledge-panel";
import { SuggestReply } from "./reply-assistant";
import { SimilarPanel } from "./similar-panel";

/** `/app/tickets/[ticketId]`: the ticket workspace (P4-T2; AI triage panel under the details, P5-T8). */
export function TicketWorkspacePage({ ticketId }: { ticketId: string }) {
  const back = (
    <Link href="/app/inbox" className="flex w-fit items-center gap-1 text-sm hover:underline">
      <ArrowLeft aria-hidden className="size-4" /> Inbox
    </Link>
  );
  return (
    <section className="flex flex-col gap-4">
      {back}
      {isUuid(ticketId) ? <Workspace ticketId={ticketId} /> : <NotFound />}
    </section>
  );
}

function NotFound() {
  return (
    <EmptyState title="Ticket not found">
      It does not exist in your organisation. <Link href="/app/inbox">Back to the inbox</Link>.
    </EmptyState>
  );
}

function Workspace({ ticketId }: { ticketId: string }) {
  const me = useMe();
  const ticket = useStaffTicket(ticketId);
  if (ticket.isPending) {
    return (
      <div className="flex flex-col gap-3" aria-busy aria-label="Loading ticket">
        <div className="h-6 w-48 animate-pulse rounded bg-muted" />
        <div className="h-40 animate-pulse rounded-xl bg-muted/50" />
      </div>
    );
  }
  if (ticket.isError) {
    if (ticket.error instanceof ApiError && ticket.error.status === 404) return <NotFound />;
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
      <title>{`${data.reference} · ResolveAI`}</title>
      <header className="flex flex-col gap-1">
        <span className="font-mono text-sm text-muted-foreground" data-testid="ticket-reference">
          {data.reference}
        </span>
        <h1 className="text-xl font-semibold break-words">{data.subject}</h1>
      </header>
      {/* Phones: details, conversation, customer. Wide screens: details and customer on the left. */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[18rem_minmax(0,1fr)] lg:grid-rows-[auto_1fr]">
        <div className="flex min-w-0 flex-col gap-4 lg:col-start-1 lg:row-start-1">
          <Details ticket={data} />
          {me.permissions.includes("ai.view") && (
            <>
              <AiPanel ticket={data} permissions={me.permissions} />
              <SimilarPanel ticket={data} permissions={me.permissions} />
            </>
          )}
          {me.permissions.includes("kb.read") && <KnowledgePanel ticket={data} />}
        </div>
        <Main ticket={data} />
        <CustomerPanel
          customerId={data.customer.id}
          ticketId={data.id}
          className="lg:col-start-1 lg:row-start-2 lg:self-start"
        />
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------- left pane

const ACTION_DONE: Record<TicketAction["kind"], string> = {
  status: "Status changed.",
  update: "Ticket updated.",
  assign: "Assignment changed.",
  escalate: "Ticket escalated.",
  applyAi: "Suggested category applied.",
  applyPriority: "Recommended priority applied.",
};

function Details({ ticket }: { ticket: StaffTicket }) {
  const me = useMe();
  const action = useTicketAction(ticket);
  const categories = useStaffCategories();
  const ids = { status: useId(), priority: useId(), category: useId() };
  const { take, release } = assignmentActions(ticket, me.user, me.permissions);
  const pick = mayPickAssignee(ticket, me.permissions);
  const escalate = mayEscalate(ticket, me.permissions);
  const mayUpdate = me.permissions.includes("tickets.update");
  const closed = ticket.status === "closed";
  const busy = action.isPending;
  const run = (next: TicketAction) => action.mutate(next);

  return (
    <aside aria-label="Ticket details" className="flex flex-col gap-4">
      <dl className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-2 text-sm">
        <dt className="text-muted-foreground">Status</dt>
        <dd>
          <TicketStatusBadge status={ticket.status} />
        </dd>
        <dt className="text-muted-foreground">Priority</dt>
        <dd>
          <PriorityBadge priority={ticket.priority} />
        </dd>
        <dt className="text-muted-foreground">SLA</dt>
        <dd data-testid="sla">
          {ticket.sla ? (
            <div className="flex flex-col items-start gap-1">
              <SlaBadge sla={ticket.sla} status={ticket.status} />
              <SlaTargets sla={ticket.sla} />
            </div>
          ) : (
            <span className="text-muted-foreground">No policy</span>
          )}
        </dd>
        <dt className="text-muted-foreground">Category</dt>
        <dd>{ticket.category?.name ?? <span className="text-muted-foreground">None</span>}</dd>
        <dt className="text-muted-foreground">Assignee</dt>
        <dd data-testid="assignee">
          {ticket.assignee ? (
            ticket.assignee.id === me.user.id ? (
              `${ticket.assignee.full_name} (you)`
            ) : (
              ticket.assignee.full_name
            )
          ) : (
            <span className="text-muted-foreground">Unassigned</span>
          )}
        </dd>
        <Dated label="Created" at={ticket.created_at} />
        <Dated label="First response" at={ticket.first_response_at} />
        <Dated label="Resolved" at={ticket.resolved_at} />
        <Dated label="Closed" at={ticket.closed_at} />
        {ticket.escalated && ticket.status !== "escalated" && (
          <>
            <dt className="text-muted-foreground">Escalated</dt>
            <dd>Earlier</dd>
          </>
        )}
        {ticket.reopen_count > 0 && (
          <>
            <dt className="text-muted-foreground">Reopened</dt>
            <dd>{ticket.reopen_count === 1 ? "once" : `${ticket.reopen_count} times`}</dd>
          </>
        )}
      </dl>

      {(take || release || pick || escalate) && (
        <div className="flex flex-wrap gap-2">
          {take && (
            <Button
              size="sm"
              disabled={busy}
              onClick={() => run({ kind: "assign", assignee: "me" })}
            >
              Assign to me
            </Button>
          )}
          {release && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => run({ kind: "assign", assignee: null })}
            >
              Unassign
            </Button>
          )}
          {pick && <AssigneePicker ticket={ticket} meId={me.user.id} action={action} />}
          {escalate && <EscalateDialog ticket={ticket} action={action} />}
        </div>
      )}

      {mayUpdate && !closed && (
        <div className="flex flex-col gap-3">
          <Field id={ids.status} label="Change status">
            <NativeSelect
              id={ids.status}
              value=""
              disabled={busy || ticket.next_statuses.length === 0}
              onChange={(event) =>
                run({ kind: "status", status: event.target.value as StaffStatusTarget })
              }
            >
              <option value="" disabled>
                {ticket.next_statuses.length === 0 ? "No change possible" : "Choose…"}
              </option>
              {ticket.next_statuses.map((status) => (
                <option key={status} value={status}>
                  {STATUS_LABELS[status]}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field id={ids.priority} label="Priority">
            <NativeSelect
              id={ids.priority}
              value={ticket.priority}
              disabled={busy}
              onChange={(event) =>
                run({
                  kind: "update",
                  changes: { priority: event.target.value as TicketPriority },
                })
              }
            >
              {PRIORITIES.map((priority) => (
                <option key={priority} value={priority}>
                  {PRIORITY_LABELS[priority]}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field id={ids.category} label="Category">
            <NativeSelect
              id={ids.category}
              value={ticket.category?.id ?? ""}
              disabled={busy || categories.isPending}
              onChange={(event) =>
                run({ kind: "update", changes: { category_id: event.target.value || null } })
              }
            >
              <option value="">None</option>
              {(categories.data ?? [])
                .filter((category) => category.is_active || category.id === ticket.category?.id)
                .map((category) => (
                  <option key={category.id} value={category.id}>
                    {category.is_active ? category.name : `${category.name} (inactive)`}
                  </option>
                ))}
            </NativeSelect>
          </Field>
        </div>
      )}
      {closed && (
        <p className="text-sm text-muted-foreground">
          Closed tickets cannot be changed. Internal notes can still be added.
        </p>
      )}

      <div aria-live="polite">
        {action.isSuccess && (
          <p role="status" className="text-sm text-emerald-700 dark:text-emerald-300">
            {ACTION_DONE[action.variables.kind]}
          </p>
        )}
      </div>
      {action.isError && (
        <FormError error={action.error} fallback="The change could not be saved." />
      )}
    </aside>
  );
}

function Field({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-xs font-medium text-muted-foreground">
        {label}
      </label>
      {children}
    </div>
  );
}

function Dated({ label, at }: { label: string; at: string | null }) {
  if (!at) return null;
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd>
        <time dateTime={at}>{formatDateTime(at)}</time>
      </dd>
    </>
  );
}

// --------------------------------------------------------------------------- main pane

type Tab = "conversation" | "history";

function Main({ ticket }: { ticket: StaffTicket }) {
  const [tab, setTab] = useState<Tab>("conversation");
  const ids = { conversation: useId(), history: useId() };
  const tabs: { id: Tab; label: string }[] = [
    { id: "conversation", label: "Conversation" },
    { id: "history", label: "History" },
  ];
  return (
    <div className="flex min-w-0 flex-col gap-4 lg:col-start-2 lg:row-span-2 lg:row-start-1">
      <div role="tablist" aria-label="Ticket" className="flex gap-1 border-b">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={`${ids[item.id]}-tab`}
            aria-controls={ids[item.id]}
            aria-selected={tab === item.id}
            className="-mb-px border-b-2 border-transparent px-3 py-2 text-sm text-muted-foreground hover:text-foreground aria-selected:border-primary aria-selected:font-medium aria-selected:text-foreground"
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {tab === "conversation" ? (
        <div
          role="tabpanel"
          id={ids.conversation}
          aria-labelledby={`${ids.conversation}-tab`}
          className="flex flex-col gap-5"
        >
          <Conversation ticketId={ticket.id} />
          <Composer ticket={ticket} />
        </div>
      ) : (
        <div role="tabpanel" id={ids.history} aria-labelledby={`${ids.history}-tab`}>
          <History ticket={ticket} />
        </div>
      )}
    </div>
  );
}

function Conversation({ ticketId }: { ticketId: string }) {
  const messages = useStaffMessages(ticketId);
  if (messages.isPending) {
    return <div className="h-24 animate-pulse rounded-xl bg-muted/50" aria-busy />;
  }
  if (messages.isError) {
    return (
      <ErrorState
        error={messages.error}
        title="Could not load the conversation"
        onRetry={() => void messages.refetch()}
      />
    );
  }
  return (
    <ol className="flex flex-col gap-3" aria-label="Messages">
      {messages.data.map((message) => (
        <MessageItem key={message.id} message={message} />
      ))}
    </ol>
  );
}

function messageAuthor(message: StaffMessage, meId: string): string {
  if (message.author_type === "system") return "System";
  if (message.author?.id === meId) return "You";
  if (message.author) return message.author.full_name;
  return message.author_type === "customer" ? "Customer" : "Support team";
}

function MessageItem({ message }: { message: StaffMessage }) {
  const me = useMe();
  const note = message.visibility === "internal";
  const customer = message.author_type === "customer";
  return (
    <li
      className={cn(
        "flex flex-col gap-2 rounded-xl border p-3",
        note
          ? "border-amber-300 bg-amber-50 dark:border-amber-400/40 dark:bg-amber-400/10"
          : customer
            ? "bg-card sm:mr-8"
            : "bg-muted/40 sm:ml-8",
      )}
      data-testid="message"
      data-visibility={message.visibility}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs">
        <span className="flex items-center gap-1.5 font-medium">
          {messageAuthor(message, me.user.id)}
          {note && (
            <span className="flex items-center gap-1 text-amber-900 dark:text-amber-200">
              <Lock aria-hidden className="size-3" /> Internal note
            </span>
          )}
        </span>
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
  const download = useStaffDownload();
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

function Composer({ ticket }: { ticket: StaffTicket }) {
  const me = useMe();
  const add = useAddMessage(ticket.id);
  const mayNote = me.permissions.includes("messages.internal");
  const mayReply = mayReplyPublicly(ticket.status);
  const [chosen, setChosen] = useState<"public" | "internal">(mayReply ? "public" : "internal");
  // A ticket closed while the page is open: only notes remain possible.
  const visibility = mayReply ? chosen : "internal";
  const [body, setBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string>();
  const [sent, setSent] = useState<"public" | "internal" | null>(null);
  // P7-T5: the draft the reply was built from, recorded as used once the reply is sent.
  const [fromSuggestion, setFromSuggestion] = useState<string | null>(null);
  const decide = useDecideSuggestion();
  const id = useId();
  const mayAssist = ["ai.suggest_reply", "kb.read"].every((p) => me.permissions.includes(p));

  if (!me.permissions.includes("tickets.update") || (!mayReply && !mayNote)) return null;

  function submit(event: FormEvent) {
    event.preventDefault();
    const invalid = fieldErrors(replySchema, { body });
    setError(invalid?.body);
    setSent(null);
    if (invalid || checkFiles(files).length > 0) return;
    add.mutate(
      { body: body.trim(), visibility, files },
      {
        onSuccess: (message) => {
          setBody("");
          setFiles([]);
          setSent(visibility);
          if (fromSuggestion && visibility === "public") {
            decide.mutate({
              suggestionId: fromSuggestion,
              decision: { status: "used", message_id: message.id },
            });
          }
          setFromSuggestion(null);
        },
      },
    );
  }

  const note = visibility === "internal";
  return (
    <form
      className={cn(
        "flex flex-col gap-3 rounded-xl border p-3",
        note && "border-amber-300 bg-amber-50/60 dark:border-amber-400/40 dark:bg-amber-400/5",
      )}
      onSubmit={submit}
      noValidate
      aria-label="Write a message"
    >
      <div role="radiogroup" aria-label="Message type" className="flex gap-1">
        <ModeButton
          selected={visibility === "public"}
          disabled={!mayReply}
          onClick={() => setChosen("public")}
        >
          Reply
        </ModeButton>
        {mayNote && (
          <ModeButton selected={note} onClick={() => setChosen("internal")}>
            Internal note
          </ModeButton>
        )}
      </div>
      {!mayReply && (
        <p className="text-xs text-muted-foreground">
          The ticket is closed: the customer can no longer be replied to.
        </p>
      )}
      {!note && mayAssist && (
        <SuggestReply
          ticketId={ticket.id}
          disabled={add.isPending}
          onUse={(suggestion) => {
            setBody((current) => insertDraft(current, suggestion.draft ?? ""));
            setFromSuggestion(suggestion.id);
          }}
        />
      )}
      <Label htmlFor={id}>
        {note ? "Note for the team (not visible to the customer)" : "Reply to the customer"}
      </Label>
      <Textarea
        id={id}
        value={body}
        rows={4}
        maxLength={MAX_BODY}
        disabled={add.isPending}
        aria-invalid={!!error}
        aria-describedby={`${id}-error`}
        onChange={(event) => setBody(event.target.value)}
      />
      <FieldMessage id={`${id}-error`} message={error} />
      <FilePicker files={files} onChange={setFiles} disabled={add.isPending} />
      <FormError error={add.error} fallback="The message could not be sent." />
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" disabled={add.isPending || checkFiles(files).length > 0}>
          {add.isPending ? "Sending…" : note ? "Add note" : "Send reply"}
        </Button>
        <span aria-live="polite" className="text-sm text-muted-foreground">
          {sent === "public" && "Reply sent."}
          {fromSuggestion && !sent && "Draft from the assistant: review it before sending."}
          {sent === "internal" && "Note added."}
        </span>
      </div>
    </form>
  );
}

function ModeButton({
  selected,
  disabled,
  onClick,
  children,
}: {
  selected: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "rounded-md px-3 py-1 text-sm transition-colors outline-none hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50",
        selected && "bg-muted font-medium",
      )}
    >
      {children}
    </button>
  );
}

function History({ ticket }: { ticket: StaffTicket }) {
  const me = useMe();
  const events = useTicketEvents(ticket.id);
  const categories = useStaffCategories();
  if (events.isPending) {
    return <div className="h-24 animate-pulse rounded-xl bg-muted/50" aria-busy />;
  }
  if (events.isError) {
    return (
      <ErrorState
        error={events.error}
        title="Could not load the history"
        onRetry={() => void events.refetch()}
      />
    );
  }
  const names = nameBook(me.user, ticket, events.data, categories.data ?? []);
  return (
    <ol className="flex flex-col gap-3 border-l pl-4" aria-label="History">
      {events.data.map((event) => {
        const view = describeEvent(event, names);
        return (
          <li key={event.id} className="flex flex-col gap-0.5 text-sm" data-testid="event">
            <span>
              <span className="font-medium">{view.actor}</span> {view.summary}
            </span>
            {view.detail && (
              <span className="text-muted-foreground break-words">“{view.detail}”</span>
            )}
            <time dateTime={event.created_at} className="text-xs text-muted-foreground">
              {formatDateTime(event.created_at)}
            </time>
          </li>
        );
      })}
    </ol>
  );
}
