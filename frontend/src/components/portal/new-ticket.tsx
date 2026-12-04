"use client";

import { CheckCircle2 } from "lucide-react";
import Link from "next/link";
import { type FormEvent, useId, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import type { CustomerTicket } from "@/lib/api/types";
import { checkFiles } from "@/lib/portal/files";
import { describeError } from "@/lib/portal/format";
import { fieldErrors, MAX_BODY, newTicketSchema } from "@/lib/portal/forms";

import { useMe } from "@/components/shell/session-guard";

import { useCategories, useCreateTicket } from "./hooks";
import { FieldMessage, FilePicker, FormError } from "./shared";

/** `/portal/[orgSlug]/tickets/new` (US-C2): one multipart request with up to five files. */
export function NewTicketPage() {
  const me = useMe();
  const base = `/portal/${me.organization.slug}`;
  const [created, setCreated] = useState<CustomerTicket | null>(null);

  if (created) {
    return (
      <section className="flex flex-col gap-4">
        <Alert data-testid="ticket-created">
          <CheckCircle2 aria-hidden />
          <AlertTitle>Ticket {created.reference} created</AlertTitle>
          <AlertDescription>
            <p>We have received your request and will reply here. Keep the reference for later.</p>
          </AlertDescription>
        </Alert>
        <div className="flex flex-wrap gap-2">
          <Link href={`${base}/tickets/${created.id}`} className={buttonVariants()}>
            View ticket {created.reference}
          </Link>
          <Link href={base} className={buttonVariants({ variant: "outline" })}>
            Back to my tickets
          </Link>
        </div>
      </section>
    );
  }
  return <NewTicketForm onCreated={setCreated} />;
}

function NewTicketForm({ onCreated }: { onCreated: (ticket: CustomerTicket) => void }) {
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const categories = useCategories();
  const create = useCreateTicket();
  const ids = { subject: useId(), description: useId(), category: useId() };
  const server = create.error ? describeError(create.error).fields : {};
  const message = (field: string) => errors[field] ?? server[field];

  function submit(event: FormEvent) {
    event.preventDefault();
    const values = { subject, description, category_id: categoryId };
    const invalid = fieldErrors(newTicketSchema, values);
    setErrors(invalid ?? {});
    if (invalid || checkFiles(files).length > 0) return;
    create.mutate(
      { subject: subject.trim(), description: description.trim(), category_id: categoryId, files },
      { onSuccess: onCreated },
    );
  }

  const busy = create.isPending;
  return (
    <section className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">New ticket</h1>
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate aria-busy={busy}>
        <div className="flex flex-col gap-2">
          <Label htmlFor={ids.subject}>Subject</Label>
          <Input
            id={ids.subject}
            value={subject}
            maxLength={200}
            disabled={busy}
            aria-invalid={!!message("subject")}
            aria-describedby={`${ids.subject}-error`}
            onChange={(event) => setSubject(event.target.value)}
          />
          <FieldMessage id={`${ids.subject}-error`} message={message("subject")} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={ids.description}>Description</Label>
          <p className="text-xs text-muted-foreground" id={`${ids.description}-hint`}>
            What happened, what you expected, and any order numbers or error messages.
          </p>
          <Textarea
            id={ids.description}
            value={description}
            rows={6}
            maxLength={MAX_BODY}
            disabled={busy}
            aria-invalid={!!message("description")}
            aria-describedby={`${ids.description}-hint ${ids.description}-error`}
            onChange={(event) => setDescription(event.target.value)}
          />
          <FieldMessage id={`${ids.description}-error`} message={message("description")} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={ids.category}>
            Category <span className="font-normal text-muted-foreground">(optional)</span>
          </Label>
          <NativeSelect
            id={ids.category}
            value={categoryId}
            disabled={busy || categories.isPending}
            aria-invalid={!!message("category_id")}
            onChange={(event) => setCategoryId(event.target.value)}
          >
            <option value="">Not sure</option>
            {categories.data?.map((category) => (
              <option key={category.id} value={category.id}>
                {category.name}
              </option>
            ))}
          </NativeSelect>
          {categories.isError && (
            <p className="text-xs text-muted-foreground">
              Categories could not be loaded; you can still submit without one.
            </p>
          )}
          <FieldMessage id={`${ids.category}-error`} message={message("category_id")} />
        </div>
        <FilePicker files={files} onChange={setFiles} disabled={busy} />
        <FormError error={create.error} fallback="The ticket could not be created." />
        <div>
          <Button type="submit" disabled={busy || checkFiles(files).length > 0}>
            {busy ? "Submitting…" : "Submit ticket"}
          </Button>
        </div>
      </form>
    </section>
  );
}
