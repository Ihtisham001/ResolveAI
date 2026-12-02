/**
 * Auth form logic (P2-T7.5): input schemas, sign-in submission, error messages and where a user
 * lands afterwards. Kept free of React so it can be tested on its own.
 *
 * Client checks mirror the server's limits (OpenAPI schemas) so obvious mistakes are caught
 * early; the server stays authoritative (e.g. the password policy is only checked there).
 * Field names match the API's, so the server's field errors map onto the form directly.
 */

import { z } from "zod";

import { ApiError, createApiClient } from "@/lib/api/client";
import type { MeResponse, TokenResponse } from "@/lib/api/types";

import { safeNextPath } from "./next-param";
import type { SessionManager } from "./session-manager";

const SLUG = /^[a-z0-9-]{3,40}$/;
const EMAIL = /^[^@\s]+@[^@\s]+$/;

const slug = z
  .string()
  .trim()
  .regex(SLUG, "3–40 characters: lowercase letters, digits and hyphens.");
const email = z.string().trim().min(3).max(254).regex(EMAIL, "Enter a valid email address.");
const password = z.string().min(1, "Enter your password.").max(4096);
const name = (label: string) =>
  z.string().trim().min(1, `Enter ${label}.`).max(200, "At most 200 characters.");

export const loginSchema = z.object({
  org_slug: slug,
  email: z.string().trim().min(1, "Enter your email address.").max(320),
  password,
});

export const signupSchema = z.object({
  organization_name: name("the organisation's name"),
  organization_slug: slug,
  full_name: name("your name"),
  email,
  password: z.string().min(1, "Choose a password.").max(4096),
});

export const registerSchema = z.object({
  full_name: name("your name"),
  email,
  password: z.string().min(1, "Choose a password.").max(4096),
});

export const acceptInvitationSchema = z.object({
  full_name: name("your name"),
  password: z.string().min(1, "Choose a password.").max(4096),
});

export type LoginValues = z.infer<typeof loginSchema>;
export type SignupValues = z.infer<typeof signupSchema>;
export type RegisterValues = z.infer<typeof registerSchema>;
export type AcceptInvitationValues = z.infer<typeof acceptInvitationSchema>;

export type AuthAction = "login" | "signup" | "register" | "accept-invitation";

const ENDPOINTS: Record<AuthAction, string> = {
  login: "/auth/login",
  signup: "/auth/organizations",
  register: "/auth/register",
  "accept-invitation": "/auth/invitations/accept",
};

/**
 * Send the sign-in request under the session lock (SessionManager.signInWith), with the plain API
 * client (never the session client, see SessionLockReentryError). Returns who is signed in now,
 * or null if the tokens were issued but `/me` could not be loaded yet.
 */
export async function submitAuth(
  manager: SessionManager,
  action: AuthAction,
  body: object,
  options: { fetch?: typeof fetch; origin?: string } = {},
): Promise<MeResponse | null> {
  const api = createApiClient(options);
  await manager.signInWith(() => api<TokenResponse>(ENDPOINTS[action], { method: "POST", body }));
  const state = manager.getState();
  return state.status === "signedIn" ? state.me : null;
}

export interface AuthErrorView {
  /** Shown above the form. Null when every problem is attached to a field. */
  message: string | null;
  /** Server field errors by form field name. */
  fields: Record<string, string>;
  /** Shown with unexpected errors so support can find the request. */
  requestId: string | null;
}

function fieldErrors(error: ApiError): Record<string, string> {
  const fields: Record<string, string> = {};
  for (const entry of error.fieldErrors) {
    const field = entry.loc[0] === "body" ? entry.loc[1] : undefined;
    if (typeof field === "string" && !(field in fields)) fields[field] = entry.msg;
  }
  return fields;
}

/** What to tell the user about a failed sign-in request. Never reveals which credential was wrong. */
export function describeAuthError(error: unknown, action: AuthAction): AuthErrorView {
  const none = { fields: {}, requestId: null };
  if (!(error instanceof ApiError)) {
    return { ...none, message: "Something went wrong. Please try again." };
  }
  if (error.status === 429) {
    const wait = error.retryAfterSeconds;
    return {
      ...none,
      message:
        wait && wait > 0
          ? `Too many attempts. Try again in ${wait} second${wait === 1 ? "" : "s"}.`
          : "Too many attempts. Please wait a moment and try again.",
    };
  }
  if (error.kind === "network") {
    return { ...none, message: "Could not reach ResolveAI. Check your connection and try again." };
  }
  if (error.status === 503 || error.status === 502 || error.status === 504) {
    return { ...none, message: "ResolveAI is temporarily unavailable. Please try again shortly." };
  }
  if (action === "login" && error.status === 401) {
    return { ...none, message: "The organisation, email or password is incorrect." };
  }
  if (action === "accept-invitation" && error.is("invalid-invitation")) {
    return {
      ...none,
      message: "This invitation link is invalid, has expired or has already been used.",
    };
  }
  if (action === "signup" && error.status === 404) {
    return { ...none, message: "Creating new organisations is currently disabled." };
  }
  if (action === "register" && error.status === 404) {
    return { ...none, message: "This organisation's portal was not found." };
  }
  if (error.status === 409) {
    return {
      ...none,
      message:
        action === "signup"
          ? "That organisation address or email is already taken."
          : "An account with this email already exists. Log in instead.",
    };
  }
  if (error.status === 422) {
    const fields = fieldErrors(error);
    return {
      fields,
      requestId: null,
      message: Object.keys(fields).length > 0 ? null : "Please check the form and try again.",
    };
  }
  return {
    fields: {},
    requestId: error.requestId,
    message: "Something went wrong. Please try again.",
  };
}

/**
 * Where to go after signing in. Customers always go to their organisation's portal; staff go to
 * a safe `next` page under `/app`, else `/app`. If `/me` is not known yet, `fallback`.
 */
export function landingPath(me: MeResponse | null, next: string | null, fallback: string): string {
  if (!me) return fallback;
  if (me.user.role === "customer") {
    const portal = `/portal/${me.organization.slug}`;
    return safeNextPath(next, [portal], portal);
  }
  return safeNextPath(next, ["/app"], "/app");
}

/** The invitation token from a link's fragment (`#token=...`), or null. */
export function invitationTokenFromHash(hash: string): string | null {
  const params = new URLSearchParams(hash.startsWith("#") ? hash.slice(1) : hash);
  const token = params.get("token");
  return token && token.length <= 128 && /^[A-Za-z0-9_-]+$/.test(token) ? token : null;
}
