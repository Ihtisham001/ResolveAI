"use client";

/**
 * Workload (P9-T3; FR-8.4, FR-8.5): open tickets, SLA risk and capacity per active staff member,
 * the auto-assignment switch (settings.manage) and each person's capacity, availability and skills
 * (users.manage). Auto-assignment picks among available staff under capacity: a skilled person
 * for the ticket's category first, then the least loaded, then whoever waited longest.
 */

import { Pencil } from "lucide-react";
import { type FormEvent, useId, useState } from "react";

import { EmptyState, ErrorState, FieldMessage, FormError } from "@/components/portal/shared";
import {
  useCategories,
  useUpdateAssignmentSettings,
  useAssignmentSettings,
  useUpdateProfile,
  useWorkload,
} from "@/components/settings/hooks";
import { RowsSkeleton } from "@/components/settings/team-page";
import { useMe } from "@/components/shell/session-guard";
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
import type { CategoryOut, WorkloadRow } from "@/lib/api/types";
import { hasPermissions } from "@/lib/auth/route-guard";
import { capacityProblem } from "@/lib/settings/workload";

export function WorkloadPage() {
  const me = useMe();
  const canSettings = hasPermissions(me, ["settings.manage"]);
  const canProfiles = hasPermissions(me, ["users.manage"]);
  const workload = useWorkload();
  const categories = useCategories();
  const [notice, setNotice] = useState("");
  const names = new Map((categories.data ?? []).map((c) => [c.id, c.name]));

  return (
    <section aria-labelledby="workload-heading" className="flex flex-col gap-4">
      <div>
        <h1 id="workload-heading" className="text-xl font-semibold">
          Workload
        </h1>
        <p className="max-w-prose text-sm text-muted-foreground">
          Open tickets per person against their capacity, with tickets at risk of missing or past
          their SLA.
        </p>
      </div>
      {canSettings && <AutoAssignSwitch onSaved={setNotice} />}
      <p role="status" className="sr-only">
        {notice}
      </p>
      {workload.isPending ? (
        <RowsSkeleton label="Loading workload" />
      ) : workload.isError ? (
        <ErrorState
          error={workload.error}
          title="Could not load the workload"
          onRetry={() => void workload.refetch()}
        />
      ) : workload.data.length === 0 ? (
        <EmptyState title="No active staff" />
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table aria-label="Workload">
            <TableHeader>
              <TableRow>
                <TableHead>Person</TableHead>
                <TableHead>Auto-assign</TableHead>
                <TableHead className="text-right">Open / capacity</TableHead>
                <TableHead className="text-right">At risk</TableHead>
                <TableHead className="text-right">Breaching</TableHead>
                <TableHead className="hidden md:table-cell">Skills</TableHead>
                {canProfiles && (
                  <TableHead className="text-right">
                    <span className="sr-only">Actions</span>
                  </TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody>
              {workload.data.map((row) => (
                <TableRow key={row.user_id} data-testid="workload-row">
                  <TableCell>
                    <span className="font-medium">{row.full_name}</span>
                    <span className="block text-xs text-muted-foreground capitalize">
                      {row.role}
                    </span>
                  </TableCell>
                  <TableCell>
                    <Badge variant={row.is_available ? "success" : "secondary"}>
                      {row.is_available ? "Available" : "Not available"}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    <span
                      className={
                        row.open_tickets >= row.max_open_tickets ? "font-semibold" : undefined
                      }
                    >
                      {row.open_tickets} / {row.max_open_tickets}
                    </span>
                    {row.open_tickets >= row.max_open_tickets && (
                      <span className="block text-xs text-muted-foreground">full</span>
                    )}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{row.at_risk}</TableCell>
                  <TableCell className="text-right tabular-nums">{row.breached}</TableCell>
                  <TableCell className="hidden max-w-64 text-sm md:table-cell">
                    {row.skills.length === 0 ? (
                      <span className="text-muted-foreground">Any category</span>
                    ) : (
                      row.skills.map((s) => names.get(s.category_id) ?? "Unknown").join(", ")
                    )}
                  </TableCell>
                  {canProfiles && (
                    <TableCell className="text-right">
                      <ProfileDialog
                        row={row}
                        categories={categories.data ?? []}
                        onSaved={setNotice}
                      />
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <p className="text-xs text-muted-foreground">
        Without settings of their own, agents are available with a capacity of 10 and admins are not
        available.
      </p>
    </section>
  );
}

function AutoAssignSwitch({ onSaved }: { onSaved: (notice: string) => void }) {
  const settings = useAssignmentSettings(true);
  const update = useUpdateAssignmentSettings();
  const id = useId();
  if (settings.isPending)
    return <div className="h-12 animate-pulse rounded bg-muted" aria-hidden />;
  if (settings.isError)
    return <FormError error={settings.error} fallback="Could not load the setting." />;
  return (
    <div className="flex items-start gap-2 rounded-lg border p-3">
      <input
        id={id}
        type="checkbox"
        className="mt-1 size-4"
        checked={update.isPending ? update.variables : settings.data.auto_assign_enabled}
        disabled={update.isPending}
        onChange={(event) =>
          update.mutate(event.target.checked, {
            onSuccess: (saved) =>
              onSaved(`Auto-assignment is ${saved.auto_assign_enabled ? "on" : "off"}.`),
          })
        }
      />
      <div className="flex flex-col gap-0.5">
        <label htmlFor={id} className="text-sm font-medium">
          Assign new tickets automatically
        </label>
        <p className="text-xs text-muted-foreground">
          Each new ticket goes to an available person with room: someone skilled in its category
          first, then whoever has the fewest open tickets. If nobody has room it stays unassigned.
          Anyone can still reassign it.
        </p>
        {update.isError && (
          <FormError error={update.error} fallback="The setting could not be saved." />
        )}
      </div>
    </div>
  );
}

function ProfileDialog({
  row,
  categories,
  onSaved,
}: {
  row: WorkloadRow;
  categories: CategoryOut[];
  onSaved: (notice: string) => void;
}) {
  const save = useUpdateProfile();
  const [open, setOpen] = useState(false);
  const [capacity, setCapacity] = useState("");
  const [available, setAvailable] = useState(true);
  const [skills, setSkills] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const ids = { capacity: useId(), capacityError: useId(), available: useId() };
  const shown = categories.filter((c) => c.is_active || c.id in skills);

  function openChange(next: boolean) {
    if (save.isPending) return;
    setOpen(next);
    if (next) {
      setCapacity(String(row.max_open_tickets));
      setAvailable(row.is_available);
      setSkills(Object.fromEntries(row.skills.map((s) => [s.category_id, s.proficiency])));
      setError(null);
      save.reset();
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const problem = capacityProblem(capacity);
    setError(problem);
    if (problem) return;
    save.mutate(
      {
        userId: row.user_id,
        profile: {
          max_open_tickets: Number(capacity),
          is_available: available,
          skills: Object.entries(skills).map(([category_id, proficiency]) => ({
            category_id,
            proficiency,
          })),
        },
      },
      {
        onSuccess: (saved) => {
          setOpen(false);
          onSaved(`${saved.full_name} saved.`);
        },
      },
    );
  }

  return (
    <Dialog open={open} onOpenChange={openChange}>
      <DialogTrigger
        render={<Button size="sm" variant="outline" aria-label={`Edit ${row.full_name}`} />}
      >
        <Pencil aria-hidden="true" /> Edit
      </DialogTrigger>
      <DialogContent className="sm:max-w-md" showCloseButton={!save.isPending}>
        <form
          noValidate
          aria-label={`Assignment settings for ${row.full_name}`}
          onSubmit={submit}
          className="contents"
        >
          <DialogHeader>
            <DialogTitle>{row.full_name}</DialogTitle>
            <DialogDescription>
              Used by auto-assignment and shown in the workload.
            </DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2">
            <input
              id={ids.available}
              type="checkbox"
              className="size-4"
              checked={available}
              onChange={(event) => setAvailable(event.target.checked)}
            />
            <label htmlFor={ids.available} className="text-sm font-medium">
              Available for new tickets
            </label>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.capacity} className="text-sm font-medium">
              Capacity (open tickets)
            </label>
            <Input
              id={ids.capacity}
              inputMode="numeric"
              value={capacity}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? ids.capacityError : undefined}
              onChange={(event) => {
                setCapacity(event.target.value);
                setError(null);
              }}
            />
            <FieldMessage id={ids.capacityError} message={error ?? undefined} />
          </div>
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1 text-sm font-medium">Skills</legend>
            <p className="text-xs text-muted-foreground">
              Tickets in these categories prefer this person. None: no preference.
            </p>
            {shown.map((category) => {
              const checked = category.id in skills;
              return (
                <div key={category.id} className="flex items-center justify-between gap-2">
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={checked}
                      onChange={(event) =>
                        setSkills((current) => {
                          const next = { ...current };
                          if (event.target.checked) next[category.id] = 3;
                          else delete next[category.id];
                          return next;
                        })
                      }
                    />
                    {category.name}
                  </label>
                  {checked && (
                    <NativeSelect
                      aria-label={`${category.name} proficiency`}
                      className="w-28"
                      value={String(skills[category.id])}
                      onChange={(event) =>
                        setSkills((current) => ({
                          ...current,
                          [category.id]: Number(event.target.value),
                        }))
                      }
                    >
                      {[1, 2, 3, 4, 5].map((level) => (
                        <option key={level} value={level}>
                          Level {level}
                        </option>
                      ))}
                    </NativeSelect>
                  )}
                </div>
              );
            })}
          </fieldset>
          {save.isError && (
            <FormError error={save.error} fallback="The settings could not be saved." />
          )}
          <DialogFooter>
            <DialogClose
              render={<Button type="button" variant="outline" disabled={save.isPending} />}
            >
              Cancel
            </DialogClose>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
