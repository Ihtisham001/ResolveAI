/**
 * The tab's session manager (P2-T7.5). One instance per browser tab, created on first use, so
 * every page of the tab shares the same in-memory token and cross-tab protocol. Server rendering
 * gets a throwaway instance that is never connected (no network, no shared state between requests).
 */

import { SessionManager } from "./session-manager";

let instance: SessionManager | null = null;

export function getSessionManager(): SessionManager {
  if (typeof window === "undefined") return new SessionManager({ coordination: null });
  instance ??= new SessionManager();
  return instance;
}
