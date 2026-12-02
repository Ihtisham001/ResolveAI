import { describe, expect, it } from "vitest";

import { safeNextPath } from "./next-param";

const STAFF = ["/app"];
const PORTAL = ["/portal/acme"];

describe("safeNextPath", () => {
  it.each([
    ["/app", STAFF, "/app"],
    ["/app/inbox?view=mine", STAFF, "/app/inbox?view=mine"],
    ["/app/tickets/ACME-1#top", STAFF, "/app/tickets/ACME-1"],
    ["/portal/acme", PORTAL, "/portal/acme"],
    ["/portal/acme/tickets/new", PORTAL, "/portal/acme/tickets/new"],
    ["/app/search?q=a%2Fb", STAFF, "/app/search?q=a%2Fb"],
  ])("keeps %j", (value, prefixes, expected) => {
    expect(safeNextPath(value, prefixes, "/fallback")).toBe(expected);
  });

  it.each([
    null,
    undefined,
    "",
    "app",
    "//evil.example/app",
    "https://evil.example/app",
    "javascript:alert(1)",
    "/\\evil.example",
    "/app\\..\\admin",
    "/apps", // prefix must be a whole segment
    "/application",
    "/portal/acme-evil",
    "/portal/other/tickets",
    "/app/../login",
    "/app/%2e%2e/login",
    "/app/%2F%2Fevil.example",
    "/app/%00",
    "/app/\ninjected",
    `/app/${"x".repeat(3000)}`,
  ])("rejects %j", (value) => {
    const prefixes = typeof value === "string" && value.startsWith("/portal") ? PORTAL : STAFF;
    expect(safeNextPath(value, prefixes, "/fallback")).toBe("/fallback");
  });
});
