"use client";

/**
 * Settings → SLA policies (P9-T1, FR-8.1): first-response and resolution targets per priority,
 * optionally per category. A category-specific policy wins over the priority's general one.
 * Changes apply to tickets created or re-prioritised afterwards; existing due times keep.
 * Policies are never deleted: deactivate one to stop it applying to new tickets.
 */

import { Pencil, Plus } from "lucide-react";
import { type FormEvent, useId, useState } from "react";

import { EmptyState, ErrorState, FieldMessage, FormError } from "@/components/portal/shared";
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
  DialogTrigger,
} from "@/components/ui/dialog";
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
import type { CategoryOut, SlaPolicy, TicketPriority } from "@/lib/api/types";
import { PRIORITIES, PRIORITY_LABELS } from "@/lib/inbox/query";
import { formatMinutes, slaPolicyProblems } from "@/lib/settings/sla";

import { useCategories, useCreateSlaPolicy, useSlaPolicies, useUpdateSlaPolicy } from "./hooks";
import { RowsSkeleton } from "./team-page";

export function SlaPage() {
  const policies = useSlaPolicies();
  const categories = useCategories();
  const toggle = useUpdateSlaPolicy();
  const [notice, setNotice] = useState("");
  const categoryName = (id: string | null) =>
    id === null
      ? "Any category"
      : (categories.data?.find((category) => category.id === id)?.name ?? "Unknown category");

  function setActive(policy: SlaPolicy, isActive: boolean) {
    toggle.mutate(
      { policyId: policy.id, changes: { is_active: isActive } },
      {
        onSuccess: (saved) =>
          setNotice(`${saved.name} is ${saved.is_active ? "active again" : "inactive"}.`),
      },
    );
  }

  return (
    <section aria-labelledby="sla-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="sla-heading" className="text-lg font-semibold">
            SLA policies
          </h2>
          <p className="max-w-prose text-sm text-muted-foreground">
            Response and resolution targets by priority, counted in calendar time from when a ticket
            is created. A policy for a category wins over the priority&apos;s general one. Changes
            apply to new and re-prioritised tickets; existing due times stay as they are.
          </p>
        </div>
        <SlaPolicyDialog categories={categories.data ?? []} onSaved={setNotice} />
      </div>
      <p role="status" className="sr-only">
        {notice}
      </p>
      {toggle.isError && (
        <FormError error={toggle.error} fallback="The policy could not be changed." />
      )}
      {policies.isPending ? (
        <RowsSkeleton label="Loading SLA policies" />
      ) : policies.isError ? (
        <ErrorState
          error={policies.error}
          title="Could not load SLA policies"
          onRetry={() => void policies.refetch()}
        />
      ) : policies.data.length === 0 ? (
        <EmptyState title="No SLA policies yet">
          Add one per priority so tickets get due times and at-risk alerts.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table aria-label="SLA policies">
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Applies to</TableHead>
                <TableHead className="text-right">First response</TableHead>
                <TableHead className="text-right">Resolution</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {policies.data.map((policy) => {
                const busy = toggle.isPending && toggle.variables?.policyId === policy.id;
                return (
                  <TableRow key={policy.id} data-testid="sla-row">
                    <TableCell className="max-w-56 truncate font-medium">{policy.name}</TableCell>
                    <TableCell className="whitespace-nowrap">
                      {PRIORITY_LABELS[policy.priority]} · {categoryName(policy.category_id)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatMinutes(policy.first_response_minutes)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatMinutes(policy.resolution_minutes)}
                    </TableCell>
                    <TableCell>
                      <Badge variant={policy.is_active ? "success" : "secondary"}>
                        {policy.is_active ? "Active" : "Inactive"}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap justify-end gap-2">
                        <SlaPolicyDialog
                          policy={policy}
                          categories={categories.data ?? []}
                          onSaved={setNotice}
                        />
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy}
                          aria-label={`${policy.is_active ? "Deactivate" : "Reactivate"} ${policy.name}`}
                          onClick={() => setActive(policy, !policy.is_active)}
                        >
                          {busy ? "Saving…" : policy.is_active ? "Deactivate" : "Reactivate"}
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}

/** Without `policy`: create one. With it: rename or retime it (its target never changes). */
function SlaPolicyDialog({
  policy,
  categories,
  onSaved,
}: {
  policy?: SlaPolicy;
  categories: CategoryOut[];
  onSaved: (notice: string) => void;
}) {
  const create = useCreateSlaPolicy();
  const update = useUpdateSlaPolicy();
  const save = policy ? update : create;
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [priority, setPriority] = useState<TicketPriority>("medium");
  const [categoryId, setCategoryId] = useState("");
  const [firstResponse, setFirstResponse] = useState("");
  const [resolution, setResolution] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const ids = {
    name: useId(),
    nameError: useId(),
    priority: useId(),
    category: useId(),
    first: useId(),
    firstHint: useId(),
    resolution: useId(),
    resolutionHint: useId(),
  };

  function openChange(next: boolean) {
    if (save.isPending) return;
    setOpen(next);
    if (next) {
      setName(policy?.name ?? "");
      setPriority(policy?.priority ?? "medium");
      setCategoryId(policy?.category_id ?? "");
      setFirstResponse(policy ? String(policy.first_response_minutes) : "");
      setResolution(policy ? String(policy.resolution_minutes) : "");
      setErrors({});
      save.reset();
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = slaPolicyProblems({ name, firstResponse, resolution });
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const values = {
      name: name.trim(),
      first_response_minutes: Number(firstResponse),
      resolution_minutes: Number(resolution),
    };
    const done = (saved: SlaPolicy) => {
      setOpen(false);
      onSaved(policy ? `${saved.name} saved.` : `${saved.name} added.`);
    };
    if (policy) {
      update.mutate({ policyId: policy.id, changes: values }, { onSuccess: done });
    } else {
      create.mutate({ ...values, priority, category_id: categoryId || null }, { onSuccess: done });
    }
  }

  const clear = (field: string) =>
    setErrors((current) =>
      Object.fromEntries(Object.entries(current).filter(([k]) => k !== field)),
    );

  const minutesField = (
    id: string,
    hintId: string,
    label: string,
    value: string,
    set: (value: string) => void,
    field: "firstResponse" | "resolution",
  ) => {
    const error = errors[field];
    return (
      <div className="flex flex-col gap-1">
        <label htmlFor={id} className="text-sm font-medium">
          {label} (minutes)
        </label>
        <Input
          id={id}
          inputMode="numeric"
          value={value}
          aria-invalid={error ? true : undefined}
          aria-describedby={hintId}
          onChange={(event) => {
            set(event.target.value);
            clear(field);
          }}
        />
        {error ? (
          <FieldMessage id={hintId} message={error} />
        ) : (
          <p id={hintId} className="text-xs text-muted-foreground">
            {/^\d+$/.test(value) && Number(value) > 0 ? `= ${formatMinutes(Number(value))}` : " "}
          </p>
        )}
      </div>
    );
  };

  return (
    <Dialog open={open} onOpenChange={openChange}>
      {policy ? (
        <DialogTrigger
          render={<Button size="sm" variant="outline" aria-label={`Edit ${policy.name}`} />}
        >
          <Pencil aria-hidden="true" /> Edit
        </DialogTrigger>
      ) : (
        <DialogTrigger render={<Button size="sm" />}>
          <Plus aria-hidden="true" /> New policy
        </DialogTrigger>
      )}
      <DialogContent className="sm:max-w-md" showCloseButton={!save.isPending}>
        <form
          noValidate
          aria-label={policy ? "Edit SLA policy" : "New SLA policy"}
          onSubmit={submit}
          className="contents"
        >
          <DialogHeader>
            <DialogTitle>{policy ? `Edit ${policy.name}` : "New SLA policy"}</DialogTitle>
            <DialogDescription>
              {policy
                ? "New targets apply to tickets created or re-prioritised from now on."
                : "Tickets of this priority (and category, if chosen) get these due times."}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.name} className="text-sm font-medium">
              Name
            </label>
            <Input
              id={ids.name}
              value={name}
              maxLength={120}
              aria-invalid={errors.name ? true : undefined}
              aria-describedby={errors.name ? ids.nameError : undefined}
              onChange={(event) => {
                setName(event.target.value);
                clear("name");
              }}
            />
            <FieldMessage id={ids.nameError} message={errors.name} />
          </div>
          {policy ? (
            <p className="text-sm text-muted-foreground">
              Applies to {PRIORITY_LABELS[policy.priority]} priority (cannot be changed).
            </p>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <div className="flex flex-col gap-1">
                <label htmlFor={ids.priority} className="text-sm font-medium">
                  Priority
                </label>
                <NativeSelect
                  id={ids.priority}
                  value={priority}
                  onChange={(event) => setPriority(event.target.value as TicketPriority)}
                >
                  {PRIORITIES.map((value) => (
                    <option key={value} value={value}>
                      {PRIORITY_LABELS[value]}
                    </option>
                  ))}
                </NativeSelect>
              </div>
              <div className="flex flex-col gap-1">
                <label htmlFor={ids.category} className="text-sm font-medium">
                  Category
                </label>
                <NativeSelect
                  id={ids.category}
                  value={categoryId}
                  onChange={(event) => setCategoryId(event.target.value)}
                >
                  <option value="">Any category</option>
                  {categories
                    .filter((category) => category.is_active)
                    .map((category) => (
                      <option key={category.id} value={category.id}>
                        {category.name}
                      </option>
                    ))}
                </NativeSelect>
              </div>
            </div>
          )}
          <div className="grid grid-cols-2 gap-3">
            {minutesField(
              ids.first,
              ids.firstHint,
              "First response",
              firstResponse,
              setFirstResponse,
              "firstResponse",
            )}
            {minutesField(
              ids.resolution,
              ids.resolutionHint,
              "Resolution",
              resolution,
              setResolution,
              "resolution",
            )}
          </div>
          {save.isError && (
            <FormError
              error={save.error}
              fallback={
                policy ? "The policy could not be saved." : "The policy could not be added."
              }
            />
          )}
          <DialogFooter>
            <DialogClose
              render={<Button type="button" variant="outline" disabled={save.isPending} />}
            >
              Cancel
            </DialogClose>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : policy ? "Save" : "Add policy"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
