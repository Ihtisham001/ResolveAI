/**
 * Admin settings rules and wording (P4-T6). Form rules mirror the API's limits (OpenAPI
 * schemas); field names match the API's, so server field errors land on the same fields. The
 * server stays authoritative, e.g. for "keep one active admin" and "never change yourself".
 */

import { z } from "zod";

import type { InvitationStatus, StaffRole, UserOut, UserStatus } from "@/lib/api/types";

export const STAFF_ROLES: readonly StaffRole[] = ["agent", "admin"];

export const ROLE_LABELS: Record<StaffRole, string> = { agent: "Agent", admin: "Admin" };

export const USER_STATUS_LABELS: Record<UserStatus, string> = {
  active: "Active",
  disabled: "Disabled",
};

export const INVITATION_STATUS_LABELS: Record<InvitationStatus, string> = {
  pending: "Pending",
  expired: "Expired",
  accepted: "Accepted",
};

/** A role key from the API as words; unknown keys are shown as they are. */
export function roleLabel(role: string): string {
  return role in ROLE_LABELS ? ROLE_LABELS[role as StaffRole] : role;
}

export function isStaffRole(value: string): value is StaffRole {
  return (STAFF_ROLES as readonly string[]).includes(value);
}

/** Accepted invitations are history: only pending and expired ones can be revoked. */
export function mayRevoke(status: InvitationStatus): boolean {
  return status !== "accepted";
}

/** Active admins first, then agents, then disabled staff; by name within each group. */
export function staffOrder(a: UserOut, b: UserOut): number {
  const rank = (user: UserOut) =>
    (user.status === "active" ? 0 : 2) + (user.role === "admin" ? 0 : 1);
  return rank(a) - rank(b) || a.full_name.localeCompare(b.full_name);
}

export const CATEGORY_KEY = /^[a-z][a-z0-9_]{1,49}$/;
export const CATEGORY_NAME_MAX = 100;

const categoryName = z
  .string()
  .trim()
  .min(1, "Enter a name.")
  .max(CATEGORY_NAME_MAX, `At most ${CATEGORY_NAME_MAX} characters.`);

export const inviteSchema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "Enter an email address.")
    .max(254, "At most 254 characters.")
    .regex(/^[^@\s]+@[^@\s]+$/, "Enter a valid email address."),
  role: z.enum(["agent", "admin"], { message: "Choose a role." }),
});

export const newCategorySchema = z.object({
  name: categoryName,
  key: z
    .string()
    .trim()
    .regex(
      CATEGORY_KEY,
      "2–50 characters: lowercase letters, digits and underscores, starting with a letter.",
    ),
});

export const renameCategorySchema = z.object({ name: categoryName });

/**
 * A suggested key for a new category name: "Billing & Payments" → "billing_payments". Empty when
 * nothing usable is left (the admin then types one); the key never changes after creation.
 */
export function categoryKeyFor(name: string): string {
  const key = name
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+/, "")
    .replace(/_+$/, "")
    .slice(0, 50)
    .replace(/_+$/, "");
  return CATEGORY_KEY.test(key) ? key : "";
}
