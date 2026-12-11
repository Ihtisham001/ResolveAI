"use client";

/**
 * Imports (P11-T4; FR-10): upload a CSV of past tickets and see the organisation's recent imports.
 * An upload opens the import's own page, where the columns are mapped, the rows checked and the
 * import started. Admins only (`imports.manage`).
 */

import { Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useRef, useState } from "react";

import { useImports, useUpload } from "@/components/imports/hooks";
import { EmptyState, ErrorState, FieldMessage, FormError } from "@/components/portal/shared";
import { RowsSkeleton } from "@/components/settings/team-page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  fileProblem,
  IMPORT_ACCEPT,
  IMPORT_RULES,
  STATUS_LABELS,
  statusTone,
  summary,
} from "@/lib/imports/format";
import { formatBytes } from "@/lib/portal/files";
import { formatDateTime } from "@/lib/portal/format";

export function ImportsPage() {
  return (
    <section aria-labelledby="imports-heading" className="flex flex-col gap-6">
      <div>
        <h1 id="imports-heading" className="text-xl font-semibold">
          Imports
        </h1>
        <p className="max-w-prose text-sm text-muted-foreground">
          Bring past tickets in from another help desk or a spreadsheet. Nothing is imported until
          you have mapped the columns, checked the rows and confirmed.
        </p>
      </div>
      <UploadForm />
      <History />
    </section>
  );
}

function UploadForm() {
  const router = useRouter();
  const upload = useUpload();
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const hintId = useId();
  const problemId = useId();

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!file) {
      setProblem("Choose a file first.");
      return;
    }
    const found = fileProblem(file);
    setProblem(found);
    if (found) return;
    upload.mutate(file, { onSuccess: (job) => router.push(`/app/imports/${job.id}`) });
  }

  return (
    <form
      aria-labelledby={`${inputId}-title`}
      className="flex flex-col gap-3 rounded-lg border p-4"
      onSubmit={submit}
      noValidate
    >
      <h2 id={`${inputId}-title`} className="font-medium">
        New import
      </h2>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={inputId} className="text-sm font-medium">
          CSV file
        </label>
        <input
          ref={input}
          id={inputId}
          type="file"
          accept={IMPORT_ACCEPT}
          aria-describedby={`${hintId} ${problemId}`}
          aria-invalid={problem ? true : undefined}
          className="max-w-full text-sm file:mr-3 file:rounded-md file:border file:bg-transparent file:px-2 file:py-1 file:text-sm"
          disabled={upload.isPending}
          onChange={(event) => {
            const picked = event.target.files?.[0] ?? null;
            setFile(picked);
            setProblem(picked ? fileProblem(picked) : null);
            upload.reset();
          }}
        />
      </div>
      <p id={hintId} className="text-xs text-muted-foreground">
        {IMPORT_RULES}
        {file && !problem && ` Selected: ${file.name} (${formatBytes(file.size)}).`}
      </p>
      <FieldMessage id={problemId} message={problem ?? undefined} />
      {upload.isError && (
        <FormError error={upload.error} fallback="The file could not be uploaded." />
      )}
      <Button type="submit" className="self-start" disabled={upload.isPending}>
        <Upload aria-hidden />
        {upload.isPending ? "Uploading…" : "Upload and map columns"}
      </Button>
    </form>
  );
}

function History() {
  const imports = useImports();
  return (
    <section aria-labelledby="import-history" className="flex flex-col gap-3">
      <h2 id="import-history" className="font-medium">
        Recent imports
      </h2>
      {imports.isPending ? (
        <RowsSkeleton label="Loading imports" />
      ) : imports.isError ? (
        <ErrorState
          error={imports.error}
          title="Could not load the imports"
          onRetry={() => void imports.refetch()}
        />
      ) : imports.data.length === 0 ? (
        <EmptyState title="No imports yet" />
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table aria-label="Recent imports">
            <TableHeader>
              <TableRow>
                <TableHead>File</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Result</TableHead>
                <TableHead>Uploaded</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {imports.data.map((job) => (
                <TableRow key={job.id}>
                  <TableCell className="max-w-64 truncate">
                    <Link
                      href={`/app/imports/${job.id}`}
                      className="font-medium underline-offset-4 hover:underline"
                    >
                      {job.original_filename}
                    </Link>
                  </TableCell>
                  <TableCell>
                    <Badge variant={statusTone(job.status)}>{STATUS_LABELS[job.status]}</Badge>
                  </TableCell>
                  <TableCell className="tabular-nums">{summary(job)}</TableCell>
                  <TableCell className="whitespace-nowrap">
                    {formatDateTime(job.created_at)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}
