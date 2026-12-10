/**
 * Browser client for the backend API (P2-T7.3).
 *
 * Every request goes to the same-origin `/api/v1` proxy (src/lib/api-proxy.ts); nothing here can
 * send a request, or a token, anywhere else. Response and request types come from the generated
 * OpenAPI types (./types.ts); errors are ApiError (./problem.ts).
 *
 * Request bodies are JSON, or `FormData` for multipart uploads (P3-T6): the browser then writes
 * the `multipart/form-data` Content-Type with its boundary, so this module never sets it. A `Blob`
 * (a picked file) is sent as it is, with the caller's `contentType` (P11-T4: CSV imports).
 * `responseType: "blob"` returns a binary response (attachment downloads) as a Blob.
 *
 * Authentication is a hook: `getAccessToken` (supplied by the session layer, P2-T7.4) returns the
 * in-memory access token, which is sent as `Authorization: Bearer`. Refresh, retry on 401 and
 * cross-tab coordination are the session layer's job, not this module's.
 */

import { ApiError, errorFromResponse, invalidResponseError, networkError } from "./problem";

export const API_BASE = "/api/v1";

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface ApiRequestOptions {
  method?: HttpMethod;
  /**
   * Sent as JSON; a `FormData` is sent as `multipart/form-data` (boundary set by the browser); a
   * `Blob` is sent as raw bytes with `contentType`.
   */
  body?: unknown;
  /** Content-Type of a `Blob` body (required with one). */
  contentType?: string;
  /** `"blob"`: return the response body as a Blob instead of parsed JSON (downloads). */
  responseType?: "json" | "blob";
  headers?: Record<string, string>;
  /** Add `X-Requested-With: XMLHttpRequest` (required by /auth/refresh and /auth/logout). */
  csrf?: boolean;
  signal?: AbortSignal;
}

export interface ApiClientOptions {
  /** Current access token, or null when signed out. Never stored by this module. */
  getAccessToken?: () => string | null;
  /** For tests; defaults to the global fetch. */
  fetch?: typeof fetch;
  /** For tests; defaults to `window.location.origin` (the client is browser-only). */
  origin?: string;
}

export type ApiFetch = <T = unknown>(path: string, options?: ApiRequestOptions) => Promise<T>;

/** Headers a caller may not set: credentials only flow through `getAccessToken` and cookies. */
const RESERVED_HEADERS = new Set(["authorization", "cookie", "host"]);

/**
 * Resolve an API path such as `/auth/me` or `/users?limit=20` to a same-origin URL under
 * `/api/v1/`. Anything that could leave the origin or `/api/v1` is rejected: protocol-relative
 * and absolute URLs, backslashes, control characters, fragments, `..` segments, and in the path
 * part also their percent-encoded forms (`%2e`, `%2f`, `%5c`). The query string may contain
 * those encodings: `URLSearchParams` produces them for ordinary values (e.g. `/` → `%2F`), and a
 * query cannot change the path. The final check is done on the URL the browser would actually
 * request, after normalisation.
 */
export function resolveApiPath(path: string, origin: string): string {
  const pathPart = typeof path === "string" ? path.split("?", 1)[0] : "";
  const unsafe =
    typeof path !== "string" ||
    !path.startsWith("/") ||
    path.startsWith("//") ||
    /[\\#\u0000-\u001f\u007f]/.test(path) ||
    /%(2e|2f|5c)/i.test(pathPart);
  if (!unsafe) {
    const url = new URL(`${API_BASE}${path}`, origin);
    if (url.origin === new URL(origin).origin && url.pathname.startsWith(`${API_BASE}/`)) {
      return `${url.pathname}${url.search}`;
    }
  }
  throw new TypeError(`not an API path: ${JSON.stringify(path)}`);
}

function currentOrigin(options: ApiClientOptions): string {
  if (options.origin) return options.origin;
  if (typeof window === "undefined") {
    throw new Error("the API client runs in the browser only (no window during server rendering)");
  }
  return window.location.origin;
}

function isAbort(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

export function createApiClient(options: ApiClientOptions = {}): ApiFetch {
  return async function apiFetch<T = unknown>(
    path: string,
    request: ApiRequestOptions = {},
  ): Promise<T> {
    const target = resolveApiPath(path, currentOrigin(options));
    const blob = request.responseType === "blob";
    const headers = new Headers({
      Accept: blob ? "*/*" : "application/json, application/problem+json",
    });
    for (const [key, value] of Object.entries(request.headers ?? {})) {
      if (RESERVED_HEADERS.has(key.toLowerCase())) {
        throw new TypeError(`header ${key} cannot be set here`);
      }
      headers.set(key, value);
    }
    if (request.csrf) headers.set("X-Requested-With", "XMLHttpRequest");
    const token = options.getAccessToken?.();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    let body: string | FormData | Blob | undefined;
    if (request.body instanceof Blob) {
      // The caller names the type: a picked file's own `type` depends on the operating system
      // (a CSV can be `application/vnd.ms-excel` on Windows).
      if (!request.contentType) throw new TypeError("a Blob body needs a contentType");
      headers.set("Content-Type", request.contentType);
      body = request.body;
    } else if (request.body instanceof FormData) {
      // The browser sets `multipart/form-data; boundary=...`; a Content-Type set here would
      // lack the boundary and break the upload.
      headers.delete("Content-Type");
      body = request.body;
    } else if (request.body !== undefined) {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(request.body);
    }

    let response: Response;
    try {
      response = await (options.fetch ?? fetch)(target, {
        method: request.method ?? "GET",
        headers,
        body,
        credentials: "same-origin",
        cache: "no-store",
        // The API never redirects; following one would carry credentials somewhere unexpected.
        redirect: "error",
        signal: request.signal,
      });
    } catch (error) {
      if (isAbort(error)) throw error;
      throw networkError(error);
    }

    if (!response.ok) throw await errorFromResponse(response);
    if (response.status === 204 || response.status === 205) return undefined as T;
    if (blob) {
      try {
        return (await response.blob()) as T;
      } catch (error) {
        if (isAbort(error)) throw error;
        throw networkError(error);
      }
    }
    const text = await response.text();
    if (text === "") return undefined as T;
    const contentType = response.headers.get("Content-Type") ?? "";
    if (!/^application\/(?:[\w.+-]+\+)?json\b/i.test(contentType)) {
      throw invalidResponseError(response);
    }
    try {
      return JSON.parse(text) as T;
    } catch (error) {
      throw invalidResponseError(response, error);
    }
  };
}

export { ApiError };
