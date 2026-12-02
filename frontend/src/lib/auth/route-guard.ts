/**
 * Route guards (P2-T7.6): which signed-in area a session may see, and where to send it otherwise.
 *
 * Guards run in the browser because the access token exists only in the tab's memory. They decide
 * what the page shows; they are not a security boundary. Every API call is still authorised by
 * the backend (`require(...)`, row-level security), so a bypassed guard only shows an empty shell.
 */

import type { MeResponse } from "@/lib/api/types";

import type { SessionState } from "./session-manager";

/** The staff app (`/app`) or one organisation's customer portal (`/portal/[orgSlug]`). */
export type GuardArea = { kind: "staff" } | { kind: "portal"; slug: string };

export type RouteDecision =
  | { kind: "loading" }
  | { kind: "error" }
  | { kind: "render"; me: MeResponse }
  | { kind: "redirect"; to: string };

export function isCustomer(me: MeResponse): boolean {
  return me.user.role === "customer";
}

/** True if `me` holds every one of `permissions`. */
export function hasPermissions(me: MeResponse, permissions: readonly string[]): boolean {
  return permissions.every((permission) => me.permissions.includes(permission));
}

/** The login page of `area`, returning to `currentPath` afterwards. */
export function loginPathFor(area: GuardArea, currentPath: string): string {
  const login = area.kind === "staff" ? "/login" : `/portal/${area.slug}/login`;
  return `${login}?next=${encodeURIComponent(currentPath)}`;
}

/**
 * What to show on a page of `area` for `state`. `currentPath` (path and query) is where the
 * visitor returns after logging in; the login page re-validates it with `safeNextPath`.
 *
 * - not known yet: loading
 * - check failed and nobody is known: error (with retry)
 * - signed out: the area's login page
 * - a customer in the staff app, or staff in a portal: their own area
 * - a customer in another organisation's portal: their own portal
 * - otherwise: render. A transient error while signed in keeps the page.
 */
export function decideRoute(
  state: SessionState,
  area: GuardArea,
  currentPath: string,
): RouteDecision {
  if (state.status === "unknown") return { kind: "loading" };
  const me = state.me;
  if (!me) {
    if (state.status === "error") return { kind: "error" };
    return { kind: "redirect", to: loginPathFor(area, currentPath) };
  }
  if (state.status === "signedOut")
    return { kind: "redirect", to: loginPathFor(area, currentPath) };
  const ownPortal = `/portal/${me.organization.slug}`;
  if (area.kind === "staff") {
    return isCustomer(me) ? { kind: "redirect", to: ownPortal } : { kind: "render", me };
  }
  if (!isCustomer(me)) return { kind: "redirect", to: "/app" };
  if (area.slug !== me.organization.slug) return { kind: "redirect", to: ownPortal };
  return { kind: "render", me };
}
