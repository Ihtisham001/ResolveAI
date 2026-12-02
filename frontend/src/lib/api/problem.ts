/**
 * Errors from the backend API (P2-T7.3).
 *
 * The backend answers errors with RFC 9457 Problem Details (`application/problem+json`, see
 * docs/API_DESIGN.md §4). The OpenAPI document does not describe these responses, so they are
 * modelled here by hand: keep this file in line with the catalogue in API_DESIGN.md §4.
 *
 * An ApiError never contains request bodies, tokens or header values in its message, so it is
 * safe to show or log.
 */

/** Error codes of the API_DESIGN.md §4 catalogue. Other HTTP errors get a code from their title. */
export type KnownProblemCode =
  | "bad-request"
  | "validation-error"
  | "invalid-credentials"
  | "invalid-session"
  | "not-authenticated"
  | "forbidden"
  | "invalid-invitation"
  | "too-many-requests"
  | "service-unavailable"
  | "not-found"
  | "conflict"
  | "internal-error";

/**
 * - `problem`: the backend's Problem Details response.
 * - `http`: an error status without Problem Details (e.g. the proxy's 502/504 page when the
 *   backend is down).
 * - `network`: no response at all (offline, connection refused, CORS-like failures).
 * - `invalid-response`: a success status whose body is not the expected JSON.
 */
export type ApiErrorKind = "problem" | "http" | "network" | "invalid-response";

/** One entry of a 422 response's `errors[]` (rejected values are never echoed back). */
export interface FieldError {
  loc: (string | number)[];
  msg: string;
  type: string;
}

export interface ApiErrorDetails {
  kind: ApiErrorKind;
  status: number | null;
  code: string | null;
  title: string;
  detail: string | null;
  requestId: string | null;
  retryAfterSeconds: number | null;
  fieldErrors: FieldError[];
}

export class ApiError extends Error implements ApiErrorDetails {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  readonly code: string | null;
  readonly title: string;
  readonly detail: string | null;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;
  readonly fieldErrors: FieldError[];

  constructor(details: ApiErrorDetails, options?: { cause?: unknown }) {
    const label = details.status === null ? details.kind : `${details.status}`;
    super(`API error ${label}: ${details.code ?? details.title}`, options);
    this.name = "ApiError";
    this.kind = details.kind;
    this.status = details.status;
    this.code = details.code;
    this.title = details.title;
    this.detail = details.detail;
    this.requestId = details.requestId;
    this.retryAfterSeconds = details.retryAfterSeconds;
    this.fieldErrors = details.fieldErrors;
  }

  /** True for a Problem Details error with this catalogue code. */
  is(code: KnownProblemCode): boolean {
    return this.kind === "problem" && this.code === code;
  }
}

export const REQUEST_ID_HEADER = "X-Request-ID";
const PROBLEM_CONTENT_TYPE = "application/problem+json";

/**
 * The code at the end of a problem `type` URI. The backend builds it as
 * `<problem_type_base_url><code>`, where the base is configurable and ends with `#` by default.
 */
export function problemCode(type: unknown): string | null {
  if (typeof type !== "string" || type.length === 0) return null;
  const code = type.split(/[#/]/).pop() ?? "";
  return /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(code) ? code : null;
}

/** `Retry-After` in seconds: either delta-seconds or an HTTP date (RFC 9110 §10.2.3). */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | null {
  if (value === null) return null;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) return Number(trimmed);
  // Only the IMF-fixdate form ("Wed, 02 Dec 2026 10:01:00 GMT"): Date.parse alone also accepts
  // strings such as "-5" or "2026", which must be ignored, not read as a date.
  if (!/^[A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT$/.test(trimmed))
    return null;
  const date = Date.parse(trimmed);
  if (Number.isNaN(date)) return null;
  return Math.max(0, Math.ceil((date - now) / 1000));
}

function stringOrNull(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function fieldErrors(value: unknown): FieldError[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item): FieldError[] => {
    if (typeof item !== "object" || item === null) return [];
    const { loc, msg, type } = item as Record<string, unknown>;
    if (!Array.isArray(loc) || typeof msg !== "string" || typeof type !== "string") return [];
    return [{ loc: loc.filter((p) => typeof p === "string" || typeof p === "number"), msg, type }];
  });
}

/** Turn a non-2xx response into an ApiError (reads the body once). */
export async function errorFromResponse(response: Response): Promise<ApiError> {
  const headerRequestId = stringOrNull(response.headers.get(REQUEST_ID_HEADER));
  const retryAfterSeconds = parseRetryAfter(response.headers.get("Retry-After"));
  const contentType = response.headers.get("Content-Type") ?? "";
  if (contentType.toLowerCase().startsWith(PROBLEM_CONTENT_TYPE)) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    if (typeof body === "object" && body !== null) {
      const problem = body as Record<string, unknown>;
      return new ApiError({
        kind: "problem",
        status: response.status,
        code: problemCode(problem.type),
        title: stringOrNull(problem.title) ?? (response.statusText || "Error"),
        detail: stringOrNull(problem.detail),
        requestId: stringOrNull(problem.request_id) ?? headerRequestId,
        retryAfterSeconds,
        fieldErrors: fieldErrors(problem.errors),
      });
    }
  }
  return new ApiError({
    kind: "http",
    status: response.status,
    code: null,
    title: response.statusText || "HTTP error",
    detail: null,
    requestId: headerRequestId,
    retryAfterSeconds,
    fieldErrors: [],
  });
}

export function networkError(cause: unknown): ApiError {
  return new ApiError(
    {
      kind: "network",
      status: null,
      code: null,
      title: "The server could not be reached",
      detail: null,
      requestId: null,
      retryAfterSeconds: null,
      fieldErrors: [],
    },
    { cause },
  );
}

export function invalidResponseError(response: Response, cause?: unknown): ApiError {
  return new ApiError(
    {
      kind: "invalid-response",
      status: response.status,
      code: null,
      title: "The server sent an unexpected response",
      detail: null,
      requestId: stringOrNull(response.headers.get(REQUEST_ID_HEADER)),
      retryAfterSeconds: null,
      fieldErrors: [],
    },
    { cause },
  );
}
