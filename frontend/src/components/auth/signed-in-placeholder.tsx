"use client";

/**
 * Minimal signed-in pages for `/app` and `/portal/[orgSlug]` (P2-T7.5). They are the first routes
 * that mount the SessionProvider (restoring the session costs one `/auth/refresh`). P2-T7.6
 * replaces them with route guards and the real app and portal shells.
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { describeAuthError } from "@/lib/auth/forms";
import { getSessionManager } from "@/lib/auth/browser-session";
import { SessionProvider, useSession, useSessionManager } from "@/lib/auth/session-provider";
import type { SessionManager } from "@/lib/auth/session-manager";

export function SignedInPlaceholder({
  loginHref,
  manager,
}: {
  /** Where a signed-out visitor is sent to log in. */
  loginHref: string;
  /** For tests. */
  manager?: SessionManager;
}) {
  const session = useMemo(() => manager ?? getSessionManager(), [manager]);
  return (
    <SessionProvider manager={session}>
      <main className="flex flex-1 items-center justify-center px-4 py-12">
        <Status loginHref={loginHref} />
      </main>
    </SessionProvider>
  );
}

/** `/portal/[orgSlug]`: the customer's placeholder home. */
export function PortalHome() {
  const { orgSlug } = useParams<{ orgSlug: string }>();
  return <SignedInPlaceholder loginHref={`/portal/${orgSlug}/login`} />;
}

function Status({ loginHref }: { loginHref: string }) {
  const { status, me, error } = useSession();
  const manager = useSessionManager();
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);

  if (status === "unknown") return <p className="text-sm text-muted-foreground">Loading…</p>;

  if (status === "error" && !me) {
    return (
      <Alert variant="destructive" role="alert" className="max-w-sm">
        <AlertDescription>
          {describeAuthError(error, "login").message ?? "The session could not be checked."}{" "}
          <Button variant="outline" size="sm" onClick={() => void manager.retry()}>
            Retry
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  if (status === "signedOut" || !me) {
    return (
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>
            <h1 className="text-lg font-semibold">You are signed out</h1>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Link className="underline" href={loginHref}>
            Log in
          </Link>
        </CardContent>
      </Card>
    );
  }

  const logout = async () => {
    setLoggingOut(true);
    setLogoutError(null);
    try {
      await manager.logout();
    } catch (failure) {
      // The session is still alive: say so instead of pretending the user is signed out.
      setLogoutError(
        `Logout failed: ${describeAuthError(failure, "login").message ?? "please try again."}`,
      );
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <Card className="w-full max-w-sm">
      <CardHeader>
        <CardTitle>
          <h1 className="text-lg font-semibold">Signed in</h1>
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <p data-testid="signed-in-as">
          {me.user.full_name} · {me.organization.name}
        </p>
        <p className="text-sm text-muted-foreground">
          {me.user.email} · {me.user.role}
        </p>
        {logoutError ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{logoutError}</AlertDescription>
          </Alert>
        ) : null}
        <Button variant="outline" onClick={() => void logout()} disabled={loggingOut}>
          {loggingOut ? "Logging out…" : "Log out"}
        </Button>
      </CardContent>
    </Card>
  );
}
