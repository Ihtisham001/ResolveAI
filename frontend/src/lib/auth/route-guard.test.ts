import { describe, expect, it } from "vitest";

import type { MeResponse } from "@/lib/api/types";

import { decideRoute, type GuardArea, hasPermissions, loginPathFor } from "./route-guard";
import type { SessionState } from "./session-manager";

function me(role: string, slug = "acme", permissions: string[] = []): MeResponse {
  return {
    user: { id: "u1", email: "u@example.test", full_name: "U", role },
    organization: { id: "o1", slug, name: "Acme" },
    permissions,
    session_id: "s1",
  };
}

function state(status: SessionState["status"], who: MeResponse | null = null): SessionState {
  return { status, mode: "coordinated", me: who, error: null };
}

const STAFF: GuardArea = { kind: "staff" };
const ACME: GuardArea = { kind: "portal", slug: "acme" };

describe("decideRoute", () => {
  it("waits while the session is unknown", () => {
    expect(decideRoute(state("unknown"), STAFF, "/app")).toEqual({ kind: "loading" });
    expect(decideRoute(state("unknown"), ACME, "/portal/acme")).toEqual({ kind: "loading" });
  });

  it("shows the error state when the check failed and nobody is known", () => {
    expect(decideRoute(state("error"), STAFF, "/app")).toEqual({ kind: "error" });
    expect(decideRoute(state("error"), ACME, "/portal/acme")).toEqual({ kind: "error" });
  });

  it("keeps rendering on a transient error while signed in", () => {
    const admin = me("admin");
    expect(decideRoute(state("error", admin), STAFF, "/app")).toEqual({
      kind: "render",
      me: admin,
    });
  });

  it("sends signed-out visitors to the area's login page with next", () => {
    expect(decideRoute(state("signedOut"), STAFF, "/app/x?y=1")).toEqual({
      kind: "redirect",
      to: "/login?next=%2Fapp%2Fx%3Fy%3D1",
    });
    expect(decideRoute(state("signedOut"), ACME, "/portal/acme")).toEqual({
      kind: "redirect",
      to: "/portal/acme/login?next=%2Fportal%2Facme",
    });
  });

  it("treats signedOut as signed out even if a stale me is present", () => {
    expect(decideRoute(state("signedOut", me("admin")), STAFF, "/app")).toEqual({
      kind: "redirect",
      to: "/login?next=%2Fapp",
    });
  });

  it("renders the staff app for admins and agents", () => {
    for (const role of ["admin", "agent"]) {
      const who = me(role);
      expect(decideRoute(state("signedIn", who), STAFF, "/app")).toEqual({
        kind: "render",
        me: who,
      });
    }
  });

  it("sends customers from the staff app to their own portal", () => {
    expect(decideRoute(state("signedIn", me("customer", "beta")), STAFF, "/app")).toEqual({
      kind: "redirect",
      to: "/portal/beta",
    });
  });

  it("renders the portal for its own customers only", () => {
    const customer = me("customer");
    expect(decideRoute(state("signedIn", customer), ACME, "/portal/acme")).toEqual({
      kind: "render",
      me: customer,
    });
  });

  it("sends customers of another organisation to their own portal", () => {
    expect(decideRoute(state("signedIn", me("customer", "beta")), ACME, "/portal/acme")).toEqual({
      kind: "redirect",
      to: "/portal/beta",
    });
  });

  it("sends staff from a portal to the staff app", () => {
    for (const role of ["admin", "agent"]) {
      expect(decideRoute(state("signedIn", me(role)), ACME, "/portal/acme")).toEqual({
        kind: "redirect",
        to: "/app",
      });
    }
  });
});

describe("loginPathFor", () => {
  it("encodes the return path", () => {
    expect(loginPathFor(STAFF, "/app?a=1&b=2")).toBe("/login?next=%2Fapp%3Fa%3D1%26b%3D2");
  });
});

describe("hasPermissions", () => {
  it("needs every listed permission", () => {
    const who = me("admin", "acme", ["users.manage", "kb.read"]);
    expect(hasPermissions(who, [])).toBe(true);
    expect(hasPermissions(who, ["kb.read"])).toBe(true);
    expect(hasPermissions(who, ["kb.read", "users.manage"])).toBe(true);
    expect(hasPermissions(who, ["kb.read", "kb.manage"])).toBe(false);
  });
});
