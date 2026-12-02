import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";
import { Browser, ORIGIN, type Tab } from "@/test-support/session-sim";

import { createSessionClient } from "./session-client";
import type { SessionStatus } from "./session-manager";

const BASE = "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#";

function problem(status: number, code: string) {
  return new Response(JSON.stringify({ type: `${BASE}${code}`, title: code, status }), {
    status,
    headers: { "Content-Type": "application/problem+json" },
  });
}

describe("with the simulated browser", () => {
  /** A single tab whose token was revoked by another tab's rotation (that tab then closed). */
  async function staleTab() {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    browser.backend.login(user);
    const a = browser.openTab();
    a.manager.connect();
    await browser.sim.run();
    const b = browser.openTab();
    browser.hub.drop = (_f, to, message) => to === a.id && message.type === "token-issued";
    b.manager.connect();
    await browser.sim.run();
    void b.manager.acquireToken(b.manager.getAccessToken()); // B rotates; A misses it
    await browser.sim.run();
    b.close();
    browser.hub.drop = () => false;
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(false);
    return { browser, a, user };
  }

  function clientFor(browser: Browser, tab: Tab) {
    return createSessionClient(tab.manager, {
      fetch: browser.backend.fetchFor(tab.id),
      origin: ORIGIN,
    });
  }

  it("ten parallel 401s cause exactly one refresh, and every call succeeds on retry", async () => {
    const { browser, a } = await staleTab();
    const refreshes = browser.backend.calls.refresh;
    const api = clientFor(browser, a);
    const calls = Promise.all(Array.from({ length: 10 }, () => api("/auth/me")));
    await browser.sim.run();
    const results = await calls;
    expect(results).toHaveLength(10);
    expect(browser.backend.calls.refresh).toBe(refreshes + 1);
    expect(browser.backend.reuseDetections).toBe(0);
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(true);
  });

  it("a deactivated user: the retry is refused too, the tab signs out, the 401 is returned", async () => {
    const { browser, a, user } = await staleTab();
    browser.backend.deactivate(user);
    const api = clientFor(browser, a);
    const call = api("/auth/me").catch((error: unknown) => error);
    await browser.sim.run();
    const error = await call;
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect(a.manager.getState().status).toBe("signedOut");
  });
});

describe("retry rules (stubbed session)", () => {
  function stubSession(
    token: string | null,
    fresh: string | null = "fresh.token.value",
    status: SessionStatus = "signedIn",
  ) {
    return {
      getAccessToken: vi.fn(() => token),
      getState: vi.fn(() => ({ status, mode: "coordinated" as const, me: null, error: null })),
      ready: vi.fn(async () => undefined),
      acquireToken: vi.fn(async () => fresh),
      signOutAfterRejection: vi.fn(),
    };
  }

  function fetchSequence(...responses: Response[]) {
    const fetchFn = vi.fn(async () => responses.shift()!);
    return fetchFn as unknown as typeof fetch;
  }

  it("retries once with the new token after not-authenticated", async () => {
    const session = stubSession("old.token.value");
    const fetchFn = fetchSequence(
      problem(401, "not-authenticated"),
      new Response(JSON.stringify({ ok: true }), {
        headers: { "Content-Type": "application/json" },
      }),
    );
    const api = createSessionClient(session, { fetch: fetchFn, origin: ORIGIN });
    await expect(api("/auth/me")).resolves.toEqual({ ok: true });
    expect(session.acquireToken).toHaveBeenCalledWith("old.token.value");
    const calls = (fetchFn as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(new Headers(calls[1][1].headers).get("Authorization")).toBe("Bearer fresh.token.value");
  });

  it.each([
    [401, "invalid-credentials"],
    [403, "forbidden"],
    [404, "not-found"],
    [429, "too-many-requests"],
  ])("does not retry a %i %s", async (status, code) => {
    const session = stubSession("t.t.t");
    const api = createSessionClient(session, {
      fetch: fetchSequence(problem(status, code)),
      origin: ORIGIN,
    });
    await expect(api("/x")).rejects.toMatchObject({ status, code });
    expect(session.acquireToken).not.toHaveBeenCalled();
  });

  it("after a transient failure (status error, no token) a call first obtains a token", async () => {
    const session = stubSession(null, "fresh.token.value", "error");
    const fetchFn = fetchSequence(
      new Response(JSON.stringify({ ok: true }), {
        headers: { "Content-Type": "application/json" },
      }),
    );
    const api = createSessionClient(session, { fetch: fetchFn, origin: ORIGIN });
    await expect(api("/auth/me")).resolves.toEqual({ ok: true });
    expect(session.acquireToken).toHaveBeenCalledTimes(1);
    const calls = (fetchFn as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(new Headers(calls[0][1].headers).get("Authorization")).toBe("Bearer fresh.token.value");
  });

  it("a call during start-up waits for the restore and then uses its token (L3)", async () => {
    let status: SessionStatus = "unknown";
    let token: string | null = null;
    const session = {
      getAccessToken: vi.fn(() => token),
      getState: vi.fn(() => ({ status, mode: "coordinated" as const, me: null, error: null })),
      ready: vi.fn(async () => {
        status = "signedIn";
        token = "restored.token.value";
      }),
      acquireToken: vi.fn(async () => null),
      signOutAfterRejection: vi.fn(),
    };
    const fetchFn = fetchSequence(
      new Response(JSON.stringify({ ok: true }), {
        headers: { "Content-Type": "application/json" },
      }),
    );
    const api = createSessionClient(session, { fetch: fetchFn, origin: ORIGIN });
    await expect(api("/auth/me")).resolves.toEqual({ ok: true });
    expect(session.ready).toHaveBeenCalledTimes(1);
    const calls = (fetchFn as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    expect(new Headers(calls[0][1].headers).get("Authorization")).toBe(
      "Bearer restored.token.value",
    );
  });

  it("does not try to refresh when there was no token at all", async () => {
    const session = stubSession(null);
    const api = createSessionClient(session, {
      fetch: fetchSequence(problem(401, "not-authenticated")),
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toMatchObject({ status: 401 });
    expect(session.acquireToken).not.toHaveBeenCalled();
  });

  it("returns the original 401 when the session is gone", async () => {
    const session = stubSession("t.t.t", null);
    const api = createSessionClient(session, {
      fetch: fetchSequence(problem(401, "not-authenticated")),
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toMatchObject({ code: "not-authenticated" });
    expect(session.signOutAfterRejection).not.toHaveBeenCalled();
  });

  it("a second 401 signs out (no loop)", async () => {
    const session = stubSession("t.t.t");
    const fetchFn = fetchSequence(
      problem(401, "not-authenticated"),
      problem(401, "not-authenticated"),
    );
    const api = createSessionClient(session, { fetch: fetchFn, origin: ORIGIN });
    await expect(api("/auth/me")).rejects.toMatchObject({ status: 401 });
    expect(session.acquireToken).toHaveBeenCalledTimes(1);
    expect(session.signOutAfterRejection).toHaveBeenCalledWith("fresh.token.value");
  });

  it("passes a transient failure of the token acquisition to the caller", async () => {
    const transient = new ApiError({
      kind: "problem",
      status: 503,
      code: "service-unavailable",
      title: "x",
      detail: null,
      requestId: null,
      retryAfterSeconds: null,
      fieldErrors: [],
    });
    const session = {
      ...stubSession("t.t.t"),
      acquireToken: vi.fn(async () => Promise.reject(transient)),
    };
    const api = createSessionClient(session, {
      fetch: fetchSequence(problem(401, "not-authenticated")),
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toBe(transient);
  });
});
