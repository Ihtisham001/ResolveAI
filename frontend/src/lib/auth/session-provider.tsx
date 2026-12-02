"use client";

/**
 * React binding for the browser session (P2-T7.4). Not mounted anywhere yet: P2-T7.5/P2-T7.6
 * mount it only on routes that need a session (each start costs one `/auth/refresh`, which counts
 * against the per-IP auth rate limit).
 *
 *   const manager = useMemo(() => new SessionManager(), []);
 *   <SessionProvider manager={manager}>...</SessionProvider>
 *   const { status, me } = useSession();
 */

import { createContext, type ReactNode, useContext, useEffect, useSyncExternalStore } from "react";

import type { SessionManager, SessionState } from "./session-manager";

const SessionContext = createContext<SessionManager | null>(null);

/** What server rendering and the first client render see: nothing is known yet. */
export const UNKNOWN_SESSION: SessionState = Object.freeze({
  status: "unknown",
  mode: "coordinated",
  me: null,
  error: null,
});

export function SessionProvider({
  manager,
  children,
}: {
  manager: SessionManager;
  children: ReactNode;
}) {
  // connect() is reference counted and restores only once, so the development double-mount
  // (connect, disconnect, connect) neither refreshes twice nor drops the channel.
  useEffect(() => manager.connect(), [manager]);
  return <SessionContext.Provider value={manager}>{children}</SessionContext.Provider>;
}

export function useSessionManager(): SessionManager {
  const manager = useContext(SessionContext);
  if (!manager) throw new Error("useSession must be used inside <SessionProvider>");
  return manager;
}

export function useSession(): SessionState {
  const manager = useSessionManager();
  return useSyncExternalStore(manager.subscribe, manager.getState, () => UNKNOWN_SESSION);
}
