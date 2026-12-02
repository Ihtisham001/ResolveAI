import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import type { MeResponse } from "@/lib/api/types";
import { Browser, ORIGIN } from "@/test-support/session-sim";

import {
  acceptInvitationSchema,
  describeAuthError,
  invitationTokenFromHash,
  landingPath,
  loginSchema,
  registerSchema,
  signupSchema,
  submitAuth,
} from "./forms";

function apiError(
  status: number | null,
  code: string | null,
  extra: Partial<ConstructorParameters<typeof ApiError>[0]> = {},
): ApiError {
  return new ApiError({
    kind: status === null ? "network" : "problem",
    status,
    code,
    title: code ?? "error",
    detail: null,
    requestId: null,
    retryAfterSeconds: null,
    fieldErrors: [],
    ...extra,
  });
}

function me(role: string, slug = "acme"): MeResponse {
  return {
    user: { id: "u", email: "a@example.test", full_name: "A", role },
    organization: { id: "o", name: "Acme", slug },
    permissions: [],
    session_id: "s",
  };
}

describe("schemas mirror the server's limits", () => {
  it("login: requires every field, checks the organisation address", () => {
    expect(loginSchema.safeParse({ org_slug: "acme", email: "a@b.c", password: "x" }).success).toBe(
      true,
    );
    for (const values of [
      { org_slug: "", email: "a@b.c", password: "x" },
      { org_slug: "Acme!", email: "a@b.c", password: "x" },
      { org_slug: "ab", email: "a@b.c", password: "x" },
      { org_slug: "acme", email: "", password: "x" },
      { org_slug: "acme", email: "a@b.c", password: "" },
    ]) {
      expect(loginSchema.safeParse(values).success, JSON.stringify(values)).toBe(false);
    }
  });

  it("signup: slug pattern, email shape and length limits", () => {
    const valid = {
      organization_name: "Acme",
      organization_slug: "acme-support",
      full_name: "Ada",
      email: "ada@acme.test",
      password: "long enough password",
    };
    expect(signupSchema.safeParse(valid).success).toBe(true);
    for (const patch of [
      { organization_slug: "a".repeat(41) },
      { organization_slug: "has space" },
      { email: "no-at-sign" },
      { email: "two@@signs" },
      { organization_name: " " },
      { full_name: "x".repeat(201) },
      { password: "" },
    ]) {
      expect(signupSchema.safeParse({ ...valid, ...patch }).success, JSON.stringify(patch)).toBe(
        false,
      );
    }
  });

  it("register and invitation acceptance require a name and a password", () => {
    expect(
      registerSchema.safeParse({ full_name: "A", email: "a@b.c", password: "p" }).success,
    ).toBe(true);
    expect(registerSchema.safeParse({ full_name: "", email: "a@b.c", password: "p" }).success).toBe(
      false,
    );
    expect(acceptInvitationSchema.safeParse({ full_name: "A", password: "p" }).success).toBe(true);
    expect(acceptInvitationSchema.safeParse({ full_name: "A", password: "" }).success).toBe(false);
  });
});

describe("describeAuthError", () => {
  it("login failures get one generic message that does not say which field was wrong", () => {
    const view = describeAuthError(apiError(401, "invalid-credentials"), "login");
    expect(view.message).toBe("The organisation, email or password is incorrect.");
    expect(view.fields).toEqual({});
  });

  it("429 shows the Retry-After wait", () => {
    expect(
      describeAuthError(apiError(429, "too-many-requests", { retryAfterSeconds: 42 }), "login")
        .message,
    ).toBe("Too many attempts. Try again in 42 seconds.");
    expect(
      describeAuthError(apiError(429, "too-many-requests", { retryAfterSeconds: 1 }), "signup")
        .message,
    ).toBe("Too many attempts. Try again in 1 second.");
    expect(describeAuthError(apiError(429, "too-many-requests"), "login").message).toMatch(
      /wait a moment/,
    );
  });

  it("unavailable and network errors", () => {
    for (const status of [502, 503, 504]) {
      expect(describeAuthError(apiError(status, null), "login").message).toMatch(
        /temporarily unavailable/,
      );
    }
    expect(describeAuthError(apiError(null, null), "login").message).toMatch(/Could not reach/);
  });

  it("flow-specific answers: disabled signup, unknown portal, conflicts, invalid invitation", () => {
    expect(describeAuthError(apiError(404, "not-found"), "signup").message).toMatch(/disabled/);
    expect(describeAuthError(apiError(404, "not-found"), "register").message).toMatch(
      /portal was not found/,
    );
    expect(describeAuthError(apiError(409, "conflict"), "signup").message).toMatch(/already taken/);
    expect(describeAuthError(apiError(409, "conflict"), "register").message).toMatch(/Log in/);
    expect(
      describeAuthError(apiError(400, "invalid-invitation"), "accept-invitation").message,
    ).toMatch(/invalid, has expired or has already been used/);
  });

  it("422 field errors are attached to their fields", () => {
    const error = apiError(422, "validation-error", {
      fieldErrors: [
        { loc: ["body", "password"], msg: "Too common.", type: "password_policy" },
        { loc: ["body", "password"], msg: "Second message ignored.", type: "x" },
        { loc: ["query", "x"], msg: "Not a body field.", type: "x" },
      ],
    });
    expect(describeAuthError(error, "register")).toEqual({
      message: null,
      fields: { password: "Too common." },
      requestId: null,
    });
    expect(describeAuthError(apiError(422, "validation-error"), "register").message).toMatch(
      /check the form/,
    );
  });

  it("unexpected errors show the request id; non-API errors a generic message", () => {
    const view = describeAuthError(
      apiError(500, "internal-error", { requestId: "req-1" }),
      "login",
    );
    expect(view).toMatchObject({
      message: "Something went wrong. Please try again.",
      requestId: "req-1",
    });
    expect(describeAuthError(new Error("boom"), "login")).toMatchObject({
      message: "Something went wrong. Please try again.",
      requestId: null,
    });
  });
});

describe("landingPath", () => {
  it("staff go to a safe next page under /app, else /app", () => {
    expect(landingPath(me("admin"), null, "/app")).toBe("/app");
    expect(landingPath(me("agent"), "/app/inbox?view=mine", "/app")).toBe("/app/inbox?view=mine");
    for (const hostile of [
      "//evil.example",
      "https://evil.example/app",
      "/portal/acme",
      "/\\evil",
    ]) {
      expect(landingPath(me("admin"), hostile, "/app"), hostile).toBe("/app");
    }
  });

  it("customers always go to their own portal", () => {
    expect(landingPath(me("customer", "acme"), null, "/app")).toBe("/portal/acme");
    expect(landingPath(me("customer", "acme"), "/app", "/app")).toBe("/portal/acme");
    expect(landingPath(me("customer", "acme"), "/portal/other", "/app")).toBe("/portal/acme");
    expect(landingPath(me("customer", "acme"), "/portal/acme/tickets", "/app")).toBe(
      "/portal/acme/tickets",
    );
  });

  it("without /me (not loaded yet) the page's default", () => {
    expect(landingPath(null, "/app/x", "/portal/acme")).toBe("/portal/acme");
  });
});

describe("invitationTokenFromHash", () => {
  it("reads a URL-safe token from the fragment", () => {
    expect(invitationTokenFromHash("#token=abc_DEF-123")).toBe("abc_DEF-123");
    expect(invitationTokenFromHash("token=abc")).toBe("abc");
  });

  it("rejects missing, oversized and malformed tokens", () => {
    for (const hash of [
      "",
      "#",
      "#other=1",
      "#token=",
      "#token=a%20b",
      "#token=<x>",
      `#token=${"a".repeat(129)}`,
    ]) {
      expect(invitationTokenFromHash(hash), hash).toBeNull();
    }
  });
});

describe("submitAuth", () => {
  it("signs in under the session lock with the plain client and returns /me", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    const tab = browser.openTab();
    const signInWith = vi.spyOn(tab.manager, "signInWith");
    const result = submitAuth(
      tab.manager,
      "login",
      { org_slug: "acme", email: user.email, password: "secret" },
      { fetch: browser.backend.fetchFor(tab.id), origin: ORIGIN },
    );
    await browser.sim.run();
    expect((await result)?.user.email).toBe(user.email);
    expect(signInWith).toHaveBeenCalledTimes(1);
    expect(browser.backend.calls.login).toBe(1);
    expect(browser.backend.calls.refresh).toBe(0);
    expect(tab.manager.getState().status).toBe("signedIn");
  });

  it("passes the request's error through and leaves the session unchanged", async () => {
    const browser = new Browser();
    const tab = browser.openTab();
    const result = submitAuth(
      tab.manager,
      "login",
      { org_slug: "acme", email: "nobody@example.test", password: "x" },
      { fetch: browser.backend.fetchFor(tab.id), origin: ORIGIN },
    ).catch((error: unknown) => error);
    await browser.sim.run();
    const error = await result;
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect(tab.manager.getState().status).not.toBe("signedIn");
  });
});
