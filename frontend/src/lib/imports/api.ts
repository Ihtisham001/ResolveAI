/**
 * Historical import API calls (P11-T4). The backend sniffs, validates, de-duplicates and imports;
 * this module only calls it, through the caller's `ApiFetch`. Every route needs `imports.manage`.
 */

import type { ApiFetch } from "@/lib/api/client";
import type {
  ImportField,
  ImportIssueKind,
  ImportJob,
  ImportJobDetail,
  ImportMappingIn,
  ImportRowIssue,
} from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

function importPath(id: string): string {
  if (!isUuid(id)) throw new TypeError("not an id");
  return `/imports/${id}`;
}

export const importsApi = {
  fields: (api: ApiFetch) => api<ImportField[]>("/imports/fields"),
  /** The newest 50 imports of the organisation. */
  list: (api: ApiFetch) => api<ImportJob[]>("/imports"),
  get: (api: ApiFetch, id: string) => api<ImportJobDetail>(importPath(id)),
  /** The file itself is the body, always as `text/csv` (whatever type the browser gave it). */
  upload: (api: ApiFetch, file: File) =>
    api<ImportJobDetail>(`/imports?${new URLSearchParams({ filename: file.name })}`, {
      method: "POST",
      body: file,
      contentType: "text/csv",
    }),
  setMapping: (api: ApiFetch, id: string, body: ImportMappingIn) =>
    api<ImportJobDetail>(`${importPath(id)}/mapping`, { method: "PUT", body }),
  validate: (api: ApiFetch, id: string) =>
    api<ImportJobDetail>(`${importPath(id)}/validate`, { method: "POST" }),
  start: (api: ApiFetch, id: string) =>
    api<ImportJobDetail>(`${importPath(id)}/start`, { method: "POST" }),
  cancel: (api: ApiFetch, id: string) =>
    api<ImportJobDetail>(`${importPath(id)}/cancel`, { method: "POST" }),
  /** The first 200 refused or duplicate rows, by row number. */
  issues: (api: ApiFetch, id: string, kind: ImportIssueKind) =>
    api<ImportRowIssue[]>(`${importPath(id)}/issues?${new URLSearchParams({ kind })}`),
  /** Every stored issue as CSV (audit-logged on the server). */
  errorReport: (api: ApiFetch, id: string) =>
    api<Blob>(`${importPath(id)}/errors.csv`, { responseType: "blob" }),
};
