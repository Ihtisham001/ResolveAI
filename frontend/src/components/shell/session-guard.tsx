"use client";

/**
 * Mounts the session for a signed-in area and guards it (P2-T7.6). Children render only for a
 * session allowed in `area` (see `decideRoute`); everyone else is redirected. The decision is
 * re-made whenever the session changes, so a logout in another tab, a refused token or a
 * different identity signing in elsewhere moves this tab on at once.
 */

import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect, useMemo } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { MeResponse } from "@/lib/api/types";
import { getSessionManager } from "@/lib/auth/browser-session";
import { describeAuthError } from "@/lib/auth/forms";
import { decideRoute, type GuardArea } from "@/lib/auth/route-guard";
import type { SessionManager } from "@/lib/auth/session-manager";
import { SessionProvider, useSession, useSessionManager } from "@/lib/auth/session-provider";

const MeContext = createContext<MeResponse | null>(null);

/** The signed-in user of a guarded page. Only valid inside `<SessionGuard>`. */
export function useMe(): MeResponse {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe must be used inside <SessionGuard>");
  return me;
}

export function SessionGuard({
  area,
  children,
  manager,
}: {
  area: GuardArea;
  children: ReactNode;
  /** For tests. */
  manager?: SessionManager;
}) {
  const session = useMemo(() => manager ?? getSessionManager(), [manager]);
  return (
    <SessionProvider manager={session}>
      <Guard area={area}>{children}</Guard>
    </SessionProvider>
  );
}

function Guard({ area, children }: { area: GuardArea; children: ReactNode }) {
  const state = useSession();
  const manager = useSessionManager();
  const router = useRouter();
  const pathname = usePathname();
  const decision = decideRoute(state, area, pathname);
  const target = decision.kind === "redirect" ? decision.to : null;
  // Primitives, so a parent passing a new `area` object each render does not redirect twice.
  const portalSlug = area.kind === "portal" ? area.slug : null;

  useEffect(() => {
    if (target === null) return;
    // Re-decide with the full current URL (path and query) so `next` keeps the query.
    const current = `${window.location.pathname}${window.location.search}`;
    const currentArea: GuardArea =
      portalSlug === null ? { kind: "staff" } : { kind: "portal", slug: portalSlug };
    const latest = decideRoute(manager.getState(), currentArea, current);
    if (latest.kind === "redirect") router.replace(latest.to);
  }, [target, manager, portalSlug, router]);

  if (decision.kind === "render") {
    return <MeContext.Provider value={decision.me}>{children}</MeContext.Provider>;
  }
  if (decision.kind === "error") {
    return (
      <main className="flex flex-1 items-center justify-center px-4 py-12">
        <Alert variant="destructive" className="max-w-sm">
          <AlertDescription>
            {describeAuthError(state.error, "login").message ?? "The session could not be checked."}{" "}
            <Button variant="outline" size="sm" onClick={() => void manager.retry()}>
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      </main>
    );
  }
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-12">
      <p className="text-sm text-muted-foreground" role="status">
        {decision.kind === "redirect" ? "Redirecting…" : "Loading…"}
      </p>
    </main>
  );
}
