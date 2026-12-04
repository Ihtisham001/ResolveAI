/**
 * Client-side checks of attachments before upload (P3-T6). They mirror the server's rules
 * (backend/app/modules/tickets/attachments.py) so mistakes show before a slow upload; the server
 * stays authoritative (it also checks file signatures, names and the request size).
 */

export const MAX_FILES = 5;
export const MAX_FILE_BYTES = 5 * 1024 * 1024; // 5 MiB
export const MAX_TOTAL_BYTES = 9 * 1024 * 1024; // 9 MiB for all files of one request

const EXTENSIONS: Record<string, readonly string[]> = {
  "image/png": [".png"],
  "image/jpeg": [".jpg", ".jpeg"],
  "application/pdf": [".pdf"],
  "text/plain": [".txt"],
};

/** For the file input's `accept` attribute. */
export const ACCEPT = Object.entries(EXTENSIONS)
  .flatMap(([type, extensions]) => [type, ...extensions])
  .join(",");

export const FILE_RULES = "Up to 5 files: PNG, JPEG, PDF or TXT, 5 MB each, 9 MB in total.";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function hasAcceptedExtension(name: string): boolean {
  const lower = name.toLowerCase();
  return Object.values(EXTENSIONS).some((extensions) =>
    extensions.some((extension) => lower.endsWith(extension) && lower.length > extension.length),
  );
}

/** Problems with a selection of files, as messages for the user (empty: fine to upload). */
export function checkFiles(files: readonly Pick<File, "name" | "size">[]): string[] {
  const problems: string[] = [];
  if (files.length > MAX_FILES) problems.push(`Attach at most ${MAX_FILES} files.`);
  for (const file of files) {
    if (!hasAcceptedExtension(file.name)) {
      problems.push(`${file.name}: only PNG, JPEG, PDF and TXT files are accepted.`);
    } else if (file.size === 0) {
      problems.push(`${file.name}: the file is empty.`);
    } else if (file.size > MAX_FILE_BYTES) {
      problems.push(`${file.name}: larger than 5 MB (${formatBytes(file.size)}).`);
    }
  }
  const total = files.reduce((sum, file) => sum + file.size, 0);
  if (total > MAX_TOTAL_BYTES && files.length > 1) {
    problems.push(`The files together are larger than 9 MB (${formatBytes(total)}).`);
  }
  return problems;
}
