"use client";

import { AlertCircle, Paperclip, RotateCw, X } from "lucide-react";
import { type ReactNode, useId, useRef } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { CustomerStatus } from "@/lib/api/types";
import { ACCEPT, checkFiles, FILE_RULES, formatBytes, MAX_FILES } from "@/lib/portal/files";
import { describeError, STATUS_LABELS, statusTone } from "@/lib/portal/format";

export function StatusBadge({ status }: { status: CustomerStatus }) {
  const tone = statusTone(status);
  const variant = tone === "attention" ? "attention" : tone === "done" ? "success" : "secondary";
  return (
    <Badge variant={variant} data-status={status}>
      {STATUS_LABELS[status]}
    </Badge>
  );
}

/** What failed, a retry, and the request ID for support (UI spec §1 "States"). */
export function ErrorState({
  error,
  title = "Could not load this page",
  onRetry,
}: {
  error: unknown;
  title?: string;
  onRetry?: () => void;
}) {
  const view = describeError(error);
  return (
    <Alert variant="destructive" data-testid="error-state">
      <AlertCircle aria-hidden />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>
        <p>{view.message}</p>
        {view.requestId && <p className="font-mono text-xs">Request ID: {view.requestId}</p>}
        {onRetry && (
          <Button variant="outline" size="sm" className="mt-2" onClick={onRetry}>
            <RotateCw aria-hidden /> Try again
          </Button>
        )}
      </AlertDescription>
    </Alert>
  );
}

/** A failed submission: the server's message, with the request ID when there is one. */
export function FormError({ error, fallback }: { error: unknown; fallback?: string }) {
  if (!error) return null;
  const view = describeError(error, fallback);
  return (
    <Alert variant="destructive">
      <AlertCircle aria-hidden />
      <AlertDescription>
        <p>{view.message}</p>
        {Object.entries(view.fields).map(([field, message]) => (
          <p key={field}>
            {field === "files" ? "Files" : field}: {message}
          </p>
        ))}
        {view.requestId && <p className="font-mono text-xs">Request ID: {view.requestId}</p>}
      </AlertDescription>
    </Alert>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div
      className="flex flex-col items-center gap-2 rounded-xl border border-dashed px-4 py-10 text-center"
      data-testid="empty-state"
    >
      <p className="font-medium">{title}</p>
      {children && <div className="text-sm text-muted-foreground">{children}</div>}
    </div>
  );
}

export function FieldMessage({ id, message }: { id: string; message?: string }) {
  if (!message) return null;
  return (
    <p id={id} className="text-sm text-destructive">
      {message}
    </p>
  );
}

/** File selection with client-side checks; the server checks again. */
export function FilePicker({
  files,
  onChange,
  disabled,
  label = "Attachments",
}: {
  files: File[];
  onChange: (files: File[]) => void;
  disabled?: boolean;
  label?: string;
}) {
  const inputId = useId();
  const hintId = useId();
  const input = useRef<HTMLInputElement>(null);
  const problems = checkFiles(files);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={inputId} className="text-sm font-medium">
          {label} <span className="font-normal text-muted-foreground">(optional)</span>
        </label>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={disabled || files.length >= MAX_FILES}
          onClick={() => input.current?.click()}
        >
          <Paperclip aria-hidden /> Add files
        </Button>
        <input
          ref={input}
          id={inputId}
          type="file"
          multiple
          accept={ACCEPT}
          aria-describedby={hintId}
          className="sr-only"
          disabled={disabled}
          onChange={(event) => {
            const picked = Array.from(event.target.files ?? []);
            onChange([...files, ...picked]);
            event.target.value = ""; // the same file can be picked again after removing it
          }}
        />
      </div>
      <p id={hintId} className="text-xs text-muted-foreground">
        {FILE_RULES}
      </p>
      {files.length > 0 && (
        <ul className="flex flex-col gap-1" aria-label="Selected files">
          {files.map((file, index) => (
            <li
              key={`${file.name}-${index}`}
              className="flex items-center justify-between gap-2 rounded-md border px-2 py-1 text-sm"
            >
              <span className="min-w-0 truncate">
                {file.name}{" "}
                <span className="text-muted-foreground">({formatBytes(file.size)})</span>
              </span>
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                aria-label={`Remove ${file.name}`}
                disabled={disabled}
                onClick={() => onChange(files.filter((_, i) => i !== index))}
              >
                <X aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {problems.length > 0 && (
        <ul className="text-sm text-destructive" data-testid="file-problems">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
