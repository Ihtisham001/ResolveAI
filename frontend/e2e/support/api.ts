import type { APIRequestContext, APIResponse } from "@playwright/test";

/**
 * Backend API calls for E2E tests, always through the same-origin `/api` proxy
 * (src/lib/api-proxy.ts), never directly to the backend. Requests use Playwright's `request`
 * fixture, whose base URL is the Next.js server, so they take exactly the path a browser takes.
 */
export const API = "/api/v1";

/** Header the backend requires on cookie-authenticated auth endpoints (refresh, logout). */
export const CSRF_HEADER = { "X-Requested-With": "XMLHttpRequest" } as const;

export interface ApiRequestOptions {
  /** JSON body. */
  data?: unknown;
  /** Access token; sent as `Authorization: Bearer <token>`. */
  token?: string;
  /** Add `X-Requested-With` (needed by /auth/refresh and /auth/logout). */
  csrf?: boolean;
  headers?: Record<string, string>;
}

/**
 * The proxied URL path for an API path such as `/auth/me`. Only a plain absolute path is
 * accepted: anything that could leave the Next.js origin (`//host`, `http:`, backslashes) or
 * climb out of `/api/v1` (`..`) is rejected, so a test can never bypass the proxy by accident.
 */
export function proxyPath(path: string): string {
  if (!path.startsWith("/") || path.startsWith("//") || /[\\]|:\/\/|(^|\/)\.\.(\/|$)/.test(path)) {
    throw new Error(`not a backend API path: ${JSON.stringify(path)}`);
  }
  return `${API}${path}`;
}

export function apiRequest(
  request: APIRequestContext,
  method: "GET" | "POST" | "PATCH" | "PUT" | "DELETE",
  path: string,
  options: ApiRequestOptions = {},
): Promise<APIResponse> {
  const headers: Record<string, string> = { ...options.headers };
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  if (options.csrf) Object.assign(headers, CSRF_HEADER);
  return request.fetch(proxyPath(path), {
    method,
    headers,
    data: options.data,
    failOnStatusCode: false,
  });
}
