"use client";

/**
 * One import (P11-T4; FR-10.2 to FR-10.6), driven by the job's status on the server:
 *   uploaded   → map the columns (suggested by the server), then save and check the rows
 *   validating → the dry run's progress (polled)
 *   ready      → what the dry run found: rows to import, refused rows and duplicates with their
 *                reasons, the full report as CSV; confirm to import, or change the mapping
 *   importing  → progress (polled); cancelling rolls everything back
 *   completed, failed, cancelled → the outcome
 * Every rule (required fields, dates, duplicates) is the server's; this page shows its answers.
 */

import { ArrowLeft, CheckCircle2, Download, Play, X } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import {
  useErrorReport,
  useImport,
  useImportAction,
  useImportFields,
  useImportIssues,
  useSaveAndCheck,
} from "@/components/imports/hooks";
import { EmptyState, ErrorState, FormError } from "@/components/portal/shared";
import { ConfirmDialog } from "@/components/settings/confirm-dialog";
import { RowsSkeleton } from "@/components/settings/team-page";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { ImportField, ImportIssueKind, ImportJobDetail, ImportOptions } from "@/lib/api/types";
import {
  cleanMapping,
  count,
  isWorking,
  progressPercent,
  STATUS_LABELS,
  statusTone,
} from "@/lib/imports/format";
import { isUuid } from "@/lib/inbox/query";
import { formatBytes } from "@/lib/portal/files";

/** Issues the API returns per kind (the CSV report has them all, up to 5,000). */
const ISSUES_SHOWN = 200;

export function ImportPage({ importId }: { importId: string }) {
  if (!isUuid(importId)) {
    return (
      <section className="flex flex-col gap-4">
        <h1 className="text-xl font-semibold">Import not found</h1>
        <Link
          href="/app/imports"
          className={buttonVariants({ variant: "outline", className: "self-start" })}
        >
          All imports
        </Link>
      </section>
    );
  }
  return <KnownImport importId={importId} />;
}

function KnownImport({ importId }: { importId: string }) {
  const job = useImport(importId);
  const fields = useImportFields();

  return (
    <section aria-labelledby="import-heading" className="flex flex-col gap-4">
      <Link
        href="/app/imports"
        className={buttonVariants({ variant: "ghost", size: "sm", className: "self-start" })}
      >
        <ArrowLeft aria-hidden /> All imports
      </Link>
      {job.isPending || fields.isPending ? (
        <RowsSkeleton label="Loading the import" />
      ) : job.isError || fields.isError ? (
        <ErrorState
          error={job.error ?? fields.error}
          title="Could not load the import"
          onRetry={() => {
            void job.refetch();
            void fields.refetch();
          }}
        />
      ) : (
        <ImportView job={job.data} fields={fields.data} />
      )}
    </section>
  );
}

function ImportView({ job, fields }: { job: ImportJobDetail; fields: ImportField[] }) {
  // A finished dry run (or a failed run) can go back to the mapping without a request: the
  // server moves the job back to `uploaded` only when the changed mapping is saved.
  const [editing, setEditing] = useState(false);
  const [seenStatus, setSeenStatus] = useState(job.status);
  if (seenStatus !== job.status) {
    // Any move of the job (a saved mapping, a finished check) ends local editing.
    setSeenStatus(job.status);
    setEditing(false);
  }
  const mapping =
    job.status === "uploaded" || (editing && (job.status === "ready" || job.status === "failed"));

  return (
    <>
      <title>{`Import ${job.original_filename} · ResolveAI`}</title>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h1 id="import-heading" className="truncate text-xl font-semibold">
            {job.original_filename}
          </h1>
          <p className="text-xs text-muted-foreground">
            {formatBytes(job.file_size)} · {count(job.counts.total, "row")} · {job.encoding} ·
            delimiter {job.delimiter === "\t" ? "tab" : `“${job.delimiter}”`}
          </p>
        </div>
        <Badge variant={statusTone(job.status)} data-testid="import-status">
          {STATUS_LABELS[job.status]}
        </Badge>
      </div>
      <p role="status" className="sr-only">
        {`Import status: ${STATUS_LABELS[job.status]}.`}
      </p>
      {mapping ? (
        <MappingStep
          key={job.updated_at}
          job={job}
          fields={fields}
          onCancelEdit={job.status === "uploaded" ? undefined : () => setEditing(false)}
        />
      ) : isWorking(job.status) ? (
        <Progress job={job} />
      ) : job.status === "ready" ? (
        <DryRun job={job} fields={fields} onEdit={() => setEditing(true)} />
      ) : (
        <Outcome job={job} fields={fields} onEdit={() => setEditing(true)} />
      )}
    </>
  );
}

// --- Mapping ---------------------------------------------------------------------------------

function MappingStep({
  job,
  fields,
  onCancelEdit,
}: {
  job: ImportJobDetail;
  fields: ImportField[];
  onCancelEdit?: () => void;
}) {
  const [mapping, setMapping] = useState<Record<string, string>>(() => ({ ...job.mapping }));
  const [options, setOptions] = useState<ImportOptions>(() => ({ ...job.options }));
  const save = useSaveAndCheck(job.id);
  const problemsId = useId();
  const problems = save.data?.mapping_problems ?? job.mapping_problems;

  return (
    <form
      aria-label="Column mapping"
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate({ mapping: cleanMapping(mapping), options });
      }}
    >
      <div>
        <h2 className="font-medium">Map the columns</h2>
        <p className="max-w-prose text-sm text-muted-foreground">
          Choose the column of the file that holds each field. The suggestions come from the column
          names. Fields marked required must be mapped, and either the customer email or the
          customer ID.
        </p>
      </div>
      {problems.length > 0 && (
        <Alert variant="destructive" id={problemsId}>
          <AlertTitle>The mapping is not complete</AlertTitle>
          <AlertDescription>
            <ul className="list-disc pl-4" aria-label="Mapping problems">
              {problems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        {fields.map((field) => (
          <MappingField
            key={field.key}
            field={field}
            headers={job.headers}
            value={mapping[field.key] ?? ""}
            onChange={(column) => setMapping((current) => ({ ...current, [field.key]: column }))}
          />
        ))}
      </div>
      <fieldset className="flex flex-col gap-2 rounded-lg border p-3">
        <legend className="px-1 text-sm font-medium">Options</legend>
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={options.day_first ?? true}
            onChange={(event) => setOptions({ ...options, day_first: event.target.checked })}
          />
          <span>Dates are day first: 03/04/2025 is 3 April (untick for 4 March).</span>
        </label>
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={options.analyse ?? false}
            onChange={(event) => setOptions({ ...options, analyse: event.target.checked })}
          />
          <span>Classify the imported tickets and analyse their sentiment afterwards.</span>
        </label>
      </fieldset>
      <Preview job={job} />
      {save.isError && <FormError error={save.error} fallback="The mapping could not be saved." />}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? "Saving…" : "Save and check rows"}
        </Button>
        {onCancelEdit && (
          <Button type="button" variant="outline" disabled={save.isPending} onClick={onCancelEdit}>
            Keep the previous check
          </Button>
        )}
      </div>
    </form>
  );
}

function MappingField({
  field,
  headers,
  value,
  onChange,
}: {
  field: ImportField;
  headers: string[];
  value: string;
  onChange: (column: string) => void;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium">
        {field.label}
        {field.required && <span className="font-normal text-muted-foreground"> (required)</span>}
      </label>
      <NativeSelect
        id={id}
        value={value}
        aria-describedby={`${id}-hint`}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">Not imported</option>
        {headers.map((header) => (
          <option key={header} value={header}>
            {header}
          </option>
        ))}
      </NativeSelect>
      <p id={`${id}-hint`} className="text-xs text-muted-foreground">
        <code>{field.key}</code> · {field.description}
      </p>
    </div>
  );
}

function Preview({ job }: { job: ImportJobDetail }) {
  if (job.preview.length === 0) return null;
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-sm font-medium">First rows of the file</h3>
      <div className="max-h-72 overflow-auto rounded-lg border">
        <Table aria-label="File preview">
          <TableHeader>
            <TableRow>
              {job.headers.map((header) => (
                <TableHead key={header} className="whitespace-nowrap">
                  {header}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {job.preview.map((row, index) => (
              <TableRow key={index}>
                {job.headers.map((header, column) => (
                  <TableCell key={header} className="max-w-56 truncate" title={row[column]}>
                    {row[column] ?? ""}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

// --- Running ---------------------------------------------------------------------------------

function Progress({ job }: { job: ImportJobDetail }) {
  const percent = progressPercent(job.counts);
  const importing = job.status === "importing";
  const label = importing ? "Importing tickets" : "Checking rows";
  return (
    <div className="flex flex-col gap-3 rounded-lg border p-4">
      <h2 className="font-medium">{label}</h2>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-valuetext={`${percent}%: ${job.counts.processed} of ${job.counts.total} rows`}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full bg-primary transition-[width]" style={{ width: `${percent}%` }} />
      </div>
      <p className="text-sm tabular-nums text-muted-foreground">
        {job.counts.processed.toLocaleString("en")} of {count(job.counts.total, "row")}.{" "}
        {importing
          ? "Nothing is visible in the inbox until every row is in."
          : "You can leave this page; the check keeps running."}
      </p>
      <CancelButton job={job} />
    </div>
  );
}

function CancelButton({ job }: { job: ImportJobDetail }) {
  const cancel = useImportAction(job.id, "cancel");
  return (
    <ConfirmDialog
      trigger={
        <Button variant="outline" size="sm" className="self-start">
          <X aria-hidden /> Cancel import
        </Button>
      }
      title="Cancel this import?"
      description={
        job.status === "importing"
          ? "Every ticket imported so far is rolled back. The file is discarded; upload it again to start over."
          : "The file is discarded; upload it again to start over."
      }
      confirmLabel="Cancel import"
      busyLabel="Cancelling…"
      destructive
      fallback="The import could not be cancelled."
      onConfirm={() => cancel.mutateAsync()}
    />
  );
}

// --- Dry run results -------------------------------------------------------------------------

function Counts({ job }: { job: ImportJobDetail }) {
  const c = job.counts;
  const items: [string, number][] =
    job.status === "completed"
      ? [
          ["Imported", c.imported],
          ["New customers", c.new_customers],
          ["Duplicates skipped", c.duplicates],
          ["Rows with errors skipped", c.errors],
        ]
      : [
          ["Rows to import", c.valid],
          ["Duplicates", c.duplicates],
          ["Rows with errors", c.errors],
          ["Rows in the file", c.total],
        ];
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4" aria-label="Counts">
      {items.map(([label, value]) => (
        <div key={label} className="rounded-lg border p-3">
          <dt className="text-xs text-muted-foreground">{label}</dt>
          <dd className="text-lg font-semibold tabular-nums">{value.toLocaleString("en")}</dd>
        </div>
      ))}
    </dl>
  );
}

function DryRun({
  job,
  fields,
  onEdit,
}: {
  job: ImportJobDetail;
  fields: ImportField[];
  onEdit: () => void;
}) {
  const start = useImportAction(job.id, "start");
  const valid = job.counts.valid;
  return (
    <div className="flex flex-col gap-4">
      <h2 className="font-medium">Check results</h2>
      <Counts job={job} />
      {valid === 0 ? (
        <Alert variant="destructive">
          <AlertTitle>No rows can be imported</AlertTitle>
          <AlertDescription>
            Every row is a duplicate or has errors. Fix the file and upload it again, or change the
            mapping.
          </AlertDescription>
        </Alert>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {valid > 0 && (
          <ConfirmDialog
            trigger={
              <Button>
                <Play aria-hidden /> Import {count(valid, "ticket")}
              </Button>
            }
            title={`Import ${count(valid, "ticket")}?`}
            description={`The tickets are added with their original dates; ${count(
              job.counts.duplicates + job.counts.errors,
              "row",
            )} with duplicates or errors ${
              job.counts.duplicates + job.counts.errors === 1 ? "is" : "are"
            } skipped. Imported tickets cannot be removed in bulk.`}
            confirmLabel="Import"
            busyLabel="Starting…"
            fallback="The import could not be started."
            onConfirm={() => start.mutateAsync()}
          />
        )}
        <Button variant="outline" onClick={onEdit}>
          Change the mapping
        </Button>
        <CancelButton job={job} />
      </div>
      <Issues job={job} fields={fields} />
    </div>
  );
}

function Issues({ job, fields }: { job: ImportJobDetail; fields: ImportField[] }) {
  const tabs: { kind: ImportIssueKind; label: string; total: number }[] = [
    { kind: "error", label: "Rows with errors", total: job.counts.errors },
    { kind: "duplicate", label: "Duplicates", total: job.counts.duplicates },
  ];
  const first = tabs.find((tab) => tab.total > 0)?.kind ?? "error";
  const [kind, setKind] = useState<ImportIssueKind>(first);
  const report = useErrorReport(job.id);
  if (tabs.every((tab) => tab.total === 0)) return null;
  const current = tabs.find((tab) => tab.kind === kind) ?? tabs[0];

  return (
    <section aria-labelledby={`issues-${job.id}`} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={`issues-${job.id}`} className="font-medium">
          Rows that will not be imported
        </h3>
        <Button
          variant="outline"
          size="sm"
          disabled={report.isPending}
          onClick={() => report.mutate()}
        >
          <Download aria-hidden /> {report.isPending ? "Preparing…" : "Download the report (CSV)"}
        </Button>
      </div>
      {report.isError && (
        <FormError error={report.error} fallback="The report could not be downloaded." />
      )}
      <div role="group" aria-label="Show rows" className="flex flex-wrap gap-2">
        {tabs.map((tab) => (
          <Button
            key={tab.kind}
            size="sm"
            variant={tab.kind === kind ? "default" : "outline"}
            aria-pressed={tab.kind === kind}
            onClick={() => setKind(tab.kind)}
          >
            {tab.label} ({tab.total.toLocaleString("en")})
          </Button>
        ))}
      </div>
      <IssueTable id={job.id} kind={kind} total={current.total} fields={fields} />
    </section>
  );
}

function IssueTable({
  id,
  kind,
  total,
  fields,
}: {
  id: string;
  kind: ImportIssueKind;
  total: number;
  fields: ImportField[];
}) {
  const issues = useImportIssues(id, kind, total > 0);
  const labels = new Map(fields.map((field) => [field.key, field.label]));
  const noun = kind === "error" ? "rows with errors" : "duplicates";
  if (total === 0) return <EmptyState title={`No ${noun}`} />;
  if (issues.isPending) return <RowsSkeleton label={`Loading ${noun}`} />;
  if (issues.isError)
    return (
      <ErrorState
        error={issues.error}
        title={`Could not load the ${noun}`}
        onRetry={() => void issues.refetch()}
      />
    );
  return (
    <>
      <div className="max-h-96 overflow-auto rounded-lg border">
        <Table aria-label={kind === "error" ? "Rows with errors" : "Duplicate rows"}>
          <TableHeader>
            <TableRow>
              <TableHead className="w-20">Row</TableHead>
              <TableHead>{kind === "error" ? "Problems" : "Why it is skipped"}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {issues.data.map((issue) => (
              <TableRow key={issue.row_number}>
                <TableCell className="align-top tabular-nums">{issue.row_number}</TableCell>
                <TableCell className="whitespace-normal">
                  <ul className="flex flex-col gap-0.5">
                    {issue.errors.map((problem, index) => (
                      <li key={index}>
                        <span className="font-medium">
                          {problem.field === "row"
                            ? "Row"
                            : (labels.get(problem.field) ?? problem.field)}
                        </span>
                        : {problem.message}
                      </li>
                    ))}
                  </ul>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {total > issues.data.length && (
        <p className="text-xs text-muted-foreground">
          Showing the first {Math.min(issues.data.length, ISSUES_SHOWN).toLocaleString("en")} of{" "}
          {total.toLocaleString("en")}; the report has them all (up to 5,000).
        </p>
      )}
    </>
  );
}

// --- Outcome ---------------------------------------------------------------------------------

function Outcome({
  job,
  fields,
  onEdit,
}: {
  job: ImportJobDetail;
  fields: ImportField[];
  onEdit: () => void;
}) {
  const check = useImportAction(job.id, "validate");
  if (job.status === "completed") {
    return (
      <div className="flex flex-col gap-4">
        <Alert>
          <CheckCircle2 aria-hidden />
          <AlertTitle>Import complete</AlertTitle>
          <AlertDescription>
            {count(job.counts.imported, "ticket")} imported with their original dates. They are not
            assigned and have no SLA targets.
          </AlertDescription>
        </Alert>
        <Counts job={job} />
        <Link
          href="/app/inbox?view=all"
          className={buttonVariants({ variant: "outline", className: "self-start" })}
        >
          See them in the inbox
        </Link>
        <Issues job={job} fields={fields} />
      </div>
    );
  }
  if (job.status === "cancelled") {
    return (
      <Alert>
        <AlertTitle>Import cancelled</AlertTitle>
        <AlertDescription>
          Nothing was imported. Upload the file again to start over.
        </AlertDescription>
      </Alert>
    );
  }
  // failed: the file is kept, so the check can run again or the mapping change.
  return (
    <div className="flex flex-col gap-4">
      <Alert variant="destructive">
        <AlertTitle>The import failed</AlertTitle>
        <AlertDescription>
          <p>{job.failure_reason ?? "Something went wrong."}</p>
          <p>Nothing was imported.</p>
        </AlertDescription>
      </Alert>
      {check.isError && (
        <FormError error={check.error} fallback="The check could not be started." />
      )}
      <div className="flex flex-wrap gap-2">
        <Button disabled={check.isPending} onClick={() => check.mutate()}>
          Check the rows again
        </Button>
        <Button variant="outline" onClick={onEdit}>
          Change the mapping
        </Button>
        <CancelButton job={job} />
      </div>
    </div>
  );
}
