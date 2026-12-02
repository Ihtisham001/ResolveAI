/**
 * Authenticated API calls (P2-T7.4): the P2-T7.3 client plus the session's access token, with one
 * refresh-and-retry when the server answers `401 not-authenticated`.
 *
 * - At most one retry per call; a second 401 means the session is gone (e.g. the user was
 *   deactivated or their role changed) and this tab signs out. No loops.
 * - Concurrent 401s share one token acquisition (SessionManager is single-flight per tab and
 *   serialised across tabs).
 * - Other errors (403, 404, 429, network, ...) are returned to the caller unchanged.
 * - A call made while the session is still being restored (status "unknown") waits for it.
 * - After a transient failure left the session without a token (status "error"), a call first
 *   tries to obtain one. A signed-out session makes no attempt (no refresh for anonymous calls).
 * - Do not use this client inside `SessionManager.signInWith` (that work holds the session lock;
 *   see SessionLockReentryError). Sign-in requests use the plain `createApiClient`.
 */

import { ApiError, type ApiFetch, type ApiRequestOptions, createApiClient } from "@/lib/api/client";

import type { SessionManager } from "./session-manager";

export interface SessionClientOptions {
  fetch?: typeof fetch;
  origin?: string;
}

function isNotAuthenticated(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 401 && error.code === "not-authenticated";
}

export function createSessionClient(
  session: Pick<
    SessionManager,
    "getAccessToken" | "getState" | "ready" | "acquireToken" | "signOutAfterRejection"
  >,
  options: SessionClientOptions = {},
): ApiFetch {
  const call = <T>(token: string | null, path: string, request?: ApiRequestOptions) =>
    createApiClient({ ...options, getAccessToken: () => token })<T>(path, request);

  return async function sessionFetch<T = unknown>(
    path: string,
    request?: ApiRequestOptions,
  ): Promise<T> {
    if (session.getState().status === "unknown") await session.ready();
    let token = session.getAccessToken();
    if (token === null && session.getState().status === "error") {
      token = await session.acquireToken(); // throws again if still unavailable
    }
    try {
      return await call<T>(token, path, request);
    } catch (error) {
      if (!isNotAuthenticated(error) || token === null) throw error;
      const fresh = await session.acquireToken(token); // throws on transient failures
      if (fresh === null) throw error; // signed out
      try {
        return await call<T>(fresh, path, request);
      } catch (retryError) {
        if (isNotAuthenticated(retryError)) session.signOutAfterRejection(fresh);
        throw retryError;
      }
    }
  };
}
