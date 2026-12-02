/**
 * Browser client for the backend API (P2-T7.3).
 *
 * Every request goes to the same-origin `/api/v1` proxy (src/lib/api-proxy.ts); nothing here can
 * send a request, or a token, anywhere else. Response and request types come from the generated
 * OpenAPI types (./types.ts); errors are ApiError (./problem.ts).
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
  /** Sent as JSON. */
  body?: unknown;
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
    const headers = new Headers({ Accept: "application/json, application/problem+json" });
    for (const [key, value] of Object.entries(request.headers ?? {})) {
      if (RESERVED_HEADERS.has(key.toLowerCase())) {
        throw new TypeError(`header ${key} cannot be set here`);
      }
      headers.set(key, value);
    }
    if (request.csrf) headers.set("X-Requested-With", "XMLHttpRequest");
    const token = options.getAccessToken?.();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    let body: string | undefined;
    if (request.body !== undefined) {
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
