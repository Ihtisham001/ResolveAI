"use client";

import { LogOut } from "lucide-react";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { describeAuthError } from "@/lib/auth/forms";
import { useSessionManager } from "@/lib/auth/session-provider";

import { useMe } from "./session-guard";

/**
 * Who is signed in, and logout. A failed logout is reported and the user stays signed in (the
 * session is still alive on the server). A successful one signs every tab out; the guard then
 * sends this tab to the login page.
 */
export function UserMenu() {
  const me = useMe();
  const manager = useSessionManager();
  const [loggingOut, setLoggingOut] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const logout = async () => {
    setLoggingOut(true);
    setError(null);
    try {
      await manager.logout();
    } catch (failure) {
      setError(
        `Logout failed: ${describeAuthError(failure, "login").message ?? "please try again."}`,
      );
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <div className="flex items-center gap-2 sm:min-w-0">
      {/* One line each, truncated, so a long name or address never wraps the header. */}
      <div
        className="hidden max-w-xs min-w-0 text-right leading-tight sm:block"
        title={`${me.user.full_name} · ${me.organization.name}\n${me.user.email} · ${me.user.role}`}
      >
        <p className="truncate text-sm font-medium" data-testid="signed-in-as">
          {me.user.full_name} · {me.organization.name}
        </p>
        <p className="truncate text-xs text-muted-foreground">
          {me.user.email} · <span data-testid="signed-in-role">{me.user.role}</span>
        </p>
      </div>
      <Button
        variant="outline"
        size="sm"
        className="shrink-0"
        onClick={() => void logout()}
        disabled={loggingOut}
        aria-label={loggingOut ? "Logging out…" : "Log out"}
      >
        <LogOut aria-hidden="true" />
        <span className="hidden sm:inline">{loggingOut ? "Logging out…" : "Log out"}</span>
      </Button>
      {error ? (
        <Alert
          variant="destructive"
          className="fixed top-16 right-4 z-50 w-auto max-w-sm shadow-md"
        >
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}
