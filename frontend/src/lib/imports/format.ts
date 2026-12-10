/**
 * Display rules of the import pages (P11-T4). Only presentation: whether a file can be imported,
 * which rows are refused and why are the backend's answers.
 */

import type { ImportCounts, ImportJob, ImportStatus } from "@/lib/api/types";
import { formatBytes } from "@/lib/portal/files";

/** The backend's limit (9.5 MiB, under the proxy's 10 MiB); checked here only to fail early. */
export const MAX_IMPORT_BYTES = 9.5 * 1024 * 1024;
export const IMPORT_ACCEPT = ".csv,.tsv,.txt,text/csv,text/tab-separated-values,text/plain";
export const IMPORT_RULES = `A .csv, .tsv or .txt file with a header row, up to ${formatBytes(
  MAX_IMPORT_BYTES,
)} and 100,000 rows.`;

/** Why a picked file cannot be sent, or null. The server checks everything again. */
export function fileProblem(file: File): string | null {
  if (!/\.(csv|tsv|txt)$/i.test(file.name)) return "Choose a .csv, .tsv or .txt file.";
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_IMPORT_BYTES) {
    return `The file is ${formatBytes(file.size)}; the limit is ${formatBytes(MAX_IMPORT_BYTES)}.`;
  }
  return null;
}

export const STATUS_LABELS: Record<ImportStatus, string> = {
  uploaded: "Mapping",
  validating: "Checking rows",
  ready: "Ready to import",
  importing: "Importing",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

/** The worker owns the job: the page polls and offers only Cancel. */
export function isWorking(status: ImportStatus): boolean {
  return status === "validating" || status === "importing";
}

export function isFinished(status: ImportStatus): boolean {
  return status === "completed" || status === "cancelled";
}

export function statusTone(
  status: ImportStatus,
): "success" | "attention" | "default" | "secondary" {
  if (status === "failed") return "attention";
  if (status === "completed") return "success";
  if (status === "ready") return "default";
  return "secondary";
}

/** Rows handled so far, 0..100 (an empty total counts as done). */
export function progressPercent(counts: ImportCounts): number {
  if (counts.total <= 0) return 100;
  return Math.min(100, Math.floor((counts.processed / counts.total) * 100));
}

const number = new Intl.NumberFormat("en");

export function count(value: number, one: string, many = `${one}s`): string {
  return `${number.format(value)} ${value === 1 ? one : many}`;
}

/** One line for the history table and the final summary. */
export function summary(job: Pick<ImportJob, "status" | "counts">): string {
  const c = job.counts;
  switch (job.status) {
    case "uploaded":
      return `${count(c.total, "row")} in the file`;
    case "validating":
    case "importing":
      return `${number.format(c.processed)} of ${count(c.total, "row")}`;
    case "ready":
      return `${count(c.valid, "row")} to import, ${count(c.duplicates, "duplicate")}, ${count(
        c.errors,
        "error",
      )}`;
    case "completed":
      return `${count(c.imported, "ticket")} imported, ${count(c.new_customers, "new customer")}`;
    case "failed":
    case "cancelled":
      return "Nothing was imported";
  }
}

/** Import field → CSV column, with unmapped fields left out (the API's shape). */
export function cleanMapping(mapping: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(mapping).filter(([, column]) => column !== ""));
}
