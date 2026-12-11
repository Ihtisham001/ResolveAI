import { describe, expect, it, vi } from "vitest";

import { ApiError, createApiClient, resolveApiPath } from "./client";

const ORIGIN = "https://app.test";
const BASE = "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#";

type FetchCall = { url: string; init: RequestInit };

function fakeFetch(respond: () => Response | Promise<Response>) {
  const calls: FetchCall[] = [];
  const fetchFn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init: init ?? {} });
    return respond();
  });
  return { fetchFn: fetchFn as unknown as typeof fetch, calls };
}

function json(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function header(call: FetchCall, name: string): string | null {
  return new Headers(call.init.headers).get(name);
}

describe("resolveApiPath", () => {
  it.each([
    ["/auth/me", "/api/v1/auth/me"],
    ["/users?limit=20&cursor=abc", "/api/v1/users?limit=20&cursor=abc"],
    [
      "/users/0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
      "/api/v1/users/0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b",
    ],
  ])("resolves %s under /api/v1", (path, expected) => {
    expect(resolveApiPath(path, ORIGIN)).toBe(expected);
  });

  it.each<Record<string, string>>([
    { q: "a/b" },
    { next: "/app/inbox" },
    { q: "v1.2 ../x" },
    { q: "back\\slash" },
    { q: "%2e%2e" },
  ])("keeps encoded query values built with URLSearchParams: %j", (params) => {
    const query = new URLSearchParams(params).toString();
    expect(resolveApiPath(`/tickets?${query}`, ORIGIN)).toBe(`/api/v1/tickets?${query}`);
  });

  it.each(["/users%2F..?x=1", "/%2e%2e/health?q=1", "/users/%5C..?a=b"])(
    "still rejects encoded traversal in the path part even with a query: %j",
    (path) => {
      expect(() => resolveApiPath(path, ORIGIN)).toThrow(TypeError);
    },
  );

  it.each([
    "auth/me",
    "",
    "//evil.example/x",
    "https://evil.example/api/v1/auth/me",
    "/\\evil.example",
    "/../health",
    "/users/../../health",
    "/%2e%2e/health",
    "/users/%2E%2E/%2e%2e/x",
    "/users/%2F..%2Fx",
    "/users%5c..",
    "/auth/me#frag",
    "/auth/me\nX-Injected: 1",
    "/auth/\u0000me",
  ])("rejects %j", (path) => {
    expect(() => resolveApiPath(path, ORIGIN)).toThrow(TypeError);
  });
});

describe("requests", () => {
  it("sends a same-origin, uncached, no-redirect JSON request", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({ id: 1 }, 201));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    const result = await api<{ id: number }>("/invitations", {
      method: "POST",
      body: { email: "a@example.test", role: "agent" },
    });
    expect(result).toEqual({ id: 1 });
    expect(calls).toHaveLength(1);
    const [call] = calls;
    expect(call.url).toBe("/api/v1/invitations");
    expect(call.init).toMatchObject({
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      body: JSON.stringify({ email: "a@example.test", role: "agent" }),
    });
    expect(header(call, "Content-Type")).toBe("application/json");
    expect(header(call, "Accept")).toContain("application/problem+json");
  });

  it("defaults to GET without a body or Content-Type", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    await createApiClient({ fetch: fetchFn, origin: ORIGIN })("/auth/me");
    expect(calls[0].init.method).toBe("GET");
    expect(calls[0].init.body).toBeUndefined();
    expect(header(calls[0], "Content-Type")).toBeNull();
  });

  it("adds the CSRF header only when asked", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    await api("/auth/refresh", { method: "POST", csrf: true });
    await api("/auth/me");
    expect(header(calls[0], "X-Requested-With")).toBe("XMLHttpRequest");
    expect(header(calls[1], "X-Requested-With")).toBeNull();
  });

  it("sends the access token from the hook, and none without it", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    let token: string | null = "access-1";
    const withHook = createApiClient({
      fetch: fetchFn,
      origin: ORIGIN,
      getAccessToken: () => token,
    });
    await withHook("/auth/me");
    token = null;
    await withHook("/auth/me");
    await createApiClient({ fetch: fetchFn, origin: ORIGIN })("/auth/me");
    expect(calls.map((call) => header(call, "Authorization"))).toEqual([
      "Bearer access-1",
      null,
      null,
    ]);
    expect(calls.every((call) => !call.url.includes("access-1"))).toBe(true);
  });

  it.each(["Authorization", "cookie", "Host"])("refuses a caller-set %s header", async (name) => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    await expect(api("/auth/me", { headers: { [name]: "x" } })).rejects.toThrow(TypeError);
    expect(calls).toHaveLength(0);
  });

  it("never sends a request for a rejected path", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN, getAccessToken: () => "t" });
    await expect(api("//evil.example/steal")).rejects.toThrow(TypeError);
    expect(calls).toHaveLength(0);
  });

  it("is browser-only: without an origin and a window it refuses to run", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    await expect(createApiClient({ fetch: fetchFn })("/auth/me")).rejects.toThrow(/browser only/);
    expect(calls).toHaveLength(0);
  });
});

describe("responses", () => {
  it("returns undefined for 204 and empty bodies", async () => {
    const api204 = createApiClient({
      fetch: fakeFetch(() => new Response(null, { status: 204 })).fetchFn,
      origin: ORIGIN,
    });
    expect(await api204("/invitations/x", { method: "DELETE" })).toBeUndefined();
    const apiEmpty = createApiClient({
      fetch: fakeFetch(() => new Response("", { status: 200 })).fetchFn,
      origin: ORIGIN,
    });
    expect(await apiEmpty("/auth/me")).toBeUndefined();
  });

  it("throws the problem as an ApiError", async () => {
    const api = createApiClient({
      fetch: fakeFetch(
        () =>
          new Response(
            JSON.stringify({
              type: `${BASE}not-authenticated`,
              title: "Not authenticated",
              status: 401,
            }),
            { status: 401, headers: { "Content-Type": "application/problem+json" } },
          ),
      ).fetchFn,
      origin: ORIGIN,
    });
    const error = await api("/auth/me").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).is("not-authenticated")).toBe(true);
  });

  it("reports a non-JSON success body as invalid-response", async () => {
    const api = createApiClient({
      fetch: fakeFetch(
        () =>
          new Response("<html></html>", { status: 200, headers: { "Content-Type": "text/html" } }),
      ).fetchFn,
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toMatchObject({ kind: "invalid-response", status: 200 });
  });

  it("reports malformed JSON as invalid-response", async () => {
    const api = createApiClient({
      fetch: fakeFetch(
        () =>
          new Response("{oops", { status: 200, headers: { "Content-Type": "application/json" } }),
      ).fetchFn,
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toMatchObject({ kind: "invalid-response" });
  });

  it("wraps a failed fetch (offline, refused redirect) as a network error", async () => {
    const api = createApiClient({
      fetch: fakeFetch(() => Promise.reject(new TypeError("Failed to fetch"))).fetchFn,
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toMatchObject({ kind: "network", status: null });
  });

  it("passes an abort through unchanged (the caller decides what it means)", async () => {
    const abort = new DOMException("The operation was aborted.", "AbortError");
    const api = createApiClient({
      fetch: fakeFetch(() => Promise.reject(abort)).fetchFn,
      origin: ORIGIN,
    });
    await expect(api("/auth/me")).rejects.toBe(abort);
  });
});

describe("multipart bodies and binary responses (P3-T6)", () => {
  it("sends FormData unchanged and leaves the multipart Content-Type to the browser", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({ id: "t1" }, 201));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN, getAccessToken: () => "tok" });
    const form = new FormData();
    form.append("subject", "Broken");
    form.append("files", new Blob(["hello"], { type: "text/plain" }), "a.txt");

    await api("/portal/tickets", { method: "POST", body: form });

    expect(calls[0].init.body).toBe(form);
    expect(header(calls[0], "Content-Type")).toBeNull();
    expect(header(calls[0], "Authorization")).toBe("Bearer tok");
  });

  it("drops a caller's Content-Type for FormData (it would lack the boundary)", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}, 201));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    await api("/portal/tickets", {
      method: "POST",
      body: new FormData(),
      headers: { "Content-Type": "multipart/form-data" },
    });
    expect(header(calls[0], "Content-Type")).toBeNull();
  });

  it("still refuses credential headers and unsafe paths with FormData", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    await expect(
      api("/portal/tickets", { method: "POST", body: new FormData(), headers: { Cookie: "x" } }),
    ).rejects.toThrow(TypeError);
    await expect(
      api("//evil.test/upload", { method: "POST", body: new FormData() }),
    ).rejects.toThrow(TypeError);
    expect(calls).toHaveLength(0);
  });

  it("sends a Blob as raw bytes with the caller's content type (P11-T4)", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({ id: "i1" }, 201));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    const file = new Blob(["a,b\n1,2\n"], { type: "application/vnd.ms-excel" });

    await api("/imports?filename=a.csv", { method: "POST", body: file, contentType: "text/csv" });

    expect(calls[0].init.body).toBe(file);
    expect(header(calls[0], "Content-Type")).toBe("text/csv");
  });

  it("refuses a Blob without a content type, before any request", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    await expect(api("/imports", { method: "POST", body: new Blob(["x"]) })).rejects.toThrow(
      "a Blob body needs a contentType",
    );
    expect(calls).toHaveLength(0);
  });

  it("keeps sending plain objects as JSON", async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}));
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    await api("/portal/tickets/x/reopen", { method: "POST", body: { message: "hi" } });
    expect(header(calls[0], "Content-Type")).toBe("application/json");
    expect(calls[0].init.body).toBe('{"message":"hi"}');
  });

  it("returns a binary response as a Blob with the exact bytes", async () => {
    const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x00, 0xff]);
    const { fetchFn, calls } = fakeFetch(
      () => new Response(bytes, { status: 200, headers: { "Content-Type": "image/png" } }),
    );
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN, getAccessToken: () => "tok" });
    const blob = await api<Blob>("/portal/attachments/a/download", { responseType: "blob" });
    expect(new Uint8Array(await blob.arrayBuffer())).toEqual(bytes);
    expect(header(calls[0], "Accept")).toBe("*/*");
    expect(header(calls[0], "Authorization")).toBe("Bearer tok");
    expect(calls[0].init.redirect).toBe("error");
    expect(calls[0].init.credentials).toBe("same-origin");
  });

  it("turns a failed download into an ApiError (no Blob of the error page)", async () => {
    const { fetchFn } = fakeFetch(() =>
      json({ type: `${BASE}not-found`, title: "Not found", status: 404 }, 404, {
        "Content-Type": "application/problem+json",
      }),
    );
    const api = createApiClient({ fetch: fetchFn, origin: ORIGIN });
    const error = await api("/portal/attachments/a/download", { responseType: "blob" }).catch(
      (e: unknown) => e,
    );
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(404);
  });
});
