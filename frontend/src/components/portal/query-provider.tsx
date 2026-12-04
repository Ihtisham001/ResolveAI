"use client";

/**
 * Data layer of the customer portal (P3-T6): one TanStack Query client per signed-in identity,
 * and the session's API client. Mounted inside `<SessionGuard>`, so it exists only for a customer
 * who may see the portal; it is keyed by user and organisation, so cached tickets never survive a
 * change of identity (the whole cache is dropped with the provider).
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createContext, type ReactNode, useContext, useMemo, useState } from "react";

import { ApiError, type ApiFetch } from "@/lib/api/client";
import { createSessionClient } from "@/lib/auth/session-client";
import { useSessionManager } from "@/lib/auth/session-provider";

import { useMe } from "@/components/shell/session-guard";

const ApiContext = createContext<ApiFetch | null>(null);

/** The session's API client (in-memory token, one refresh on 401). */
export function usePortalApi(): ApiFetch {
  const api = useContext(ApiContext);
  if (!api) throw new Error("usePortalApi must be used inside <PortalDataProvider>");
  return api;
}

/** Client errors (4xx) are answers, not glitches: never retried. Others get one retry. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status !== null && error.status < 500) return false;
  return failureCount < 1;
}

export function createPortalQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetry, staleTime: 15_000, refetchOnWindowFocus: true },
      mutations: { retry: false },
    },
  });
}

export function PortalDataProvider({ children, api }: { children: ReactNode; api?: ApiFetch }) {
  const me = useMe();
  return (
    <IdentityScopedProvider key={`${me.organization.id}:${me.user.id}`} api={api}>
      {children}
    </IdentityScopedProvider>
  );
}

function IdentityScopedProvider({ children, api }: { children: ReactNode; api?: ApiFetch }) {
  const manager = useSessionManager();
  const [client] = useState(createPortalQueryClient);
  const sessionApi = useMemo(() => api ?? createSessionClient(manager), [api, manager]);
  return (
    <ApiContext.Provider value={sessionApi}>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </ApiContext.Provider>
  );
}
