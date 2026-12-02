import { describe, expect, it } from "vitest";

import { proxyPath } from "./api";
import { newOrganisation, newUser } from "./credentials";

// Unit tests for the E2E helpers (run by Vitest's "unit" project, not by Playwright).

describe("newOrganisation / newUser", () => {
  it("produce values the backend accepts", () => {
    const org = newOrganisation("Acme Support!");
    expect(org.slug).toMatch(/^[a-z0-9-]{3,40}$/);
    const user = newUser("agent");
    expect(user.email).toMatch(/^agent-[0-9a-f]{10}@example\.test$/);
    expect(user.password.length).toBeGreaterThanOrEqual(12);
    expect(user.password).not.toBe(user.email);
    expect(user.password).not.toContain(user.email.split("@")[0]);
    expect(user.password).not.toContain(org.slug);
  });

  it("are unique on every call", () => {
    const slugs = new Set(Array.from({ length: 50 }, () => newOrganisation().slug));
    const users = Array.from({ length: 50 }, () => newUser());
    expect(slugs.size).toBe(50);
    expect(new Set(users.map((user) => user.email)).size).toBe(50);
    expect(new Set(users.map((user) => user.password)).size).toBe(50);
  });

  it("fall back to a safe label", () => {
    expect(newOrganisation("!!!").slug).toMatch(/^e2e-[0-9a-f]{10}$/);
  });
});

describe("proxyPath", () => {
  it("prefixes plain API paths with the proxied /api/v1", () => {
    expect(proxyPath("/auth/me")).toBe("/api/v1/auth/me");
    expect(proxyPath("/users?limit=5")).toBe("/api/v1/users?limit=5");
  });

  it.each([
    "auth/me",
    "//evil.example/x",
    "http://127.0.0.1:8000/api/v1/auth/me",
    "/\\evil",
    "/../health",
    "/users/../../health",
  ])("rejects %s", (path) => {
    expect(() => proxyPath(path)).toThrow("not a backend API path");
  });
});
