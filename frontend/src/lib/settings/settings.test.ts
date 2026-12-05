import { describe, expect, it, vi } from "vitest";

import type { ApiFetch } from "@/lib/api/client";
import type { UserOut } from "@/lib/api/types";
import { fieldErrors } from "@/lib/portal/forms";

import { settingsApi } from "./api";
import {
  categoryKeyFor,
  inviteSchema,
  mayRevoke,
  newCategorySchema,
  renameCategorySchema,
  roleLabel,
  staffOrder,
} from "./format";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";

function user(full_name: string, role: string, status: "active" | "disabled"): UserOut {
  return {
    id: full_name,
    email: `${full_name}@example.test`,
    full_name,
    role,
    status,
    last_login_at: null,
    created_at: "2026-12-01T00:00:00Z",
  };
}

describe("settings format (P4-T6)", () => {
  it("suggests a valid category key from a name, or none", () => {
    expect(categoryKeyFor("Billing & Payments")).toBe("billing_payments");
    expect(categoryKeyFor("  Réseau / Wi-Fi ")).toBe("reseau_wi_fi");
    expect(categoryKeyFor("2FA problems")).toBe("fa_problems");
    expect(categoryKeyFor("x".repeat(80))).toBe("x".repeat(50));
    expect(categoryKeyFor("")).toBe("");
    expect(categoryKeyFor("!!!")).toBe("");
    expect(categoryKeyFor("A")).toBe(""); // too short for the API's pattern
  });

  it("checks the forms like the API does", () => {
    expect(fieldErrors(inviteSchema, { email: " sam@example.test ", role: "agent" })).toBeNull();
    expect(fieldErrors(inviteSchema, { email: "", role: "agent" })).toEqual({
      email: "Enter an email address.",
    });
    expect(fieldErrors(inviteSchema, { email: "not an email", role: "owner" })).toEqual({
      email: "Enter a valid email address.",
      role: "Choose a role.",
    });
    expect(fieldErrors(newCategorySchema, { name: "Returns", key: "returns" })).toBeNull();
    expect(fieldErrors(newCategorySchema, { name: " ", key: "Returns" })).toEqual({
      name: "Enter a name.",
      key: "2–50 characters: lowercase letters, digits and underscores, starting with a letter.",
    });
    expect(fieldErrors(renameCategorySchema, { name: "x".repeat(101) })).toEqual({
      name: "At most 100 characters.",
    });
  });

  it("orders staff: active admins, active agents, then disabled, by name", () => {
    const sorted = [
      user("Zed", "agent", "disabled"),
      user("Bea", "agent", "active"),
      user("Cal", "admin", "active"),
      user("Abe", "agent", "active"),
      user("Ann", "admin", "disabled"),
    ].sort(staffOrder);
    expect(sorted.map((u) => u.full_name)).toEqual(["Cal", "Abe", "Bea", "Ann", "Zed"]);
  });

  it("labels roles and allows revoking only unaccepted invitations", () => {
    expect(roleLabel("admin")).toBe("Admin");
    expect(roleLabel("auditor")).toBe("auditor");
    expect(mayRevoke("pending")).toBe(true);
    expect(mayRevoke("expired")).toBe(true);
    expect(mayRevoke("accepted")).toBe(false);
  });
});

describe("settingsApi (P4-T6)", () => {
  it("follows the cursor through every page of staff and sorts by name", async () => {
    const api = vi.fn(async (path: string) =>
      path.includes("cursor=")
        ? { items: [user("Amy", "agent", "active")], next_cursor: null }
        : { items: [user("Ken", "admin", "active")], next_cursor: "c1" },
    );
    const staff = await settingsApi.staff(api as unknown as ApiFetch);
    expect(staff.map((u) => u.full_name)).toEqual(["Amy", "Ken"]);
    expect(api.mock.calls.map((call) => call[0])).toEqual([
      "/users?limit=100",
      "/users?limit=100&cursor=c1",
    ]);
  });

  it("sends changes to the right paths and refuses anything but an id", async () => {
    const api = vi.fn(async () => ({}));
    const fetch = api as unknown as ApiFetch;
    await settingsApi.updateUser(fetch, ID, { status: "disabled" });
    await settingsApi.revokeInvitation(fetch, ID);
    await settingsApi.invite(fetch, "sam@example.test", "admin");
    await settingsApi.createCategory(fetch, { key: "returns", name: "Returns" });
    await settingsApi.updateCategory(fetch, ID, { is_active: false });
    expect(api.mock.calls).toEqual([
      [`/users/${ID}`, { method: "PATCH", body: { status: "disabled" } }],
      [`/invitations/${ID}`, { method: "DELETE" }],
      ["/invitations", { method: "POST", body: { email: "sam@example.test", role: "admin" } }],
      ["/ticket-categories", { method: "POST", body: { key: "returns", name: "Returns" } }],
      [`/ticket-categories/${ID}`, { method: "PATCH", body: { is_active: false } }],
    ]);
    expect(() => settingsApi.updateUser(fetch, "../roles", { role: "admin" })).toThrow(TypeError);
    expect(() => settingsApi.revokeInvitation(fetch, "x/../y")).toThrow(TypeError);
  });
});
