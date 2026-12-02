import { describe, expect, it } from "vitest";

import {
  ApiError,
  errorFromResponse,
  invalidResponseError,
  networkError,
  parseRetryAfter,
  problemCode,
} from "./problem";

const BASE = "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#";

function problemResponse(status: number, body: object, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/problem+json", ...headers },
  });
}

describe("problemCode", () => {
  it.each([
    [`${BASE}not-authenticated`, "not-authenticated"],
    [`${BASE}too-many-requests`, "too-many-requests"],
    ["https://errors.example/catalogue/conflict", "conflict"],
    ["validation-error", "validation-error"],
  ])("extracts the code from %s", (type, code) => {
    expect(problemCode(type)).toBe(code);
  });

  it.each([undefined, null, 42, "", `${BASE}`, `${BASE}Not Valid`, `${BASE}<script>`])(
    "returns null for %s",
    (type) => {
      expect(problemCode(type)).toBeNull();
    },
  );
});

describe("parseRetryAfter", () => {
  const now = Date.parse("2026-12-02T10:00:00Z");

  it("reads delta-seconds", () => {
    expect(parseRetryAfter("30", now)).toBe(30);
    expect(parseRetryAfter(" 0 ", now)).toBe(0);
  });

  it("reads an HTTP date relative to now, never negative", () => {
    expect(parseRetryAfter("Wed, 02 Dec 2026 10:01:00 GMT", now)).toBe(60);
    expect(parseRetryAfter("Wed, 02 Dec 2026 09:00:00 GMT", now)).toBe(0);
  });

  it("ignores missing or malformed values", () => {
    expect(parseRetryAfter(null, now)).toBeNull();
    expect(parseRetryAfter("soon", now)).toBeNull();
    expect(parseRetryAfter("-5", now)).toBeNull();
    expect(parseRetryAfter("2026-12-02", now)).toBeNull(); // not an HTTP date
    expect(parseRetryAfter("1.5", now)).toBeNull();
  });
});

describe("errorFromResponse", () => {
  it.each([
    [401, "not-authenticated"],
    [401, "invalid-credentials"],
    [401, "invalid-session"],
    [403, "forbidden"],
    [404, "not-found"],
    [409, "conflict"],
    [400, "invalid-invitation"],
    [400, "bad-request"],
    [503, "service-unavailable"],
    [500, "internal-error"],
  ])("maps a %i %s problem", async (status, code) => {
    const error = await errorFromResponse(
      problemResponse(status, {
        type: `${BASE}${code}`,
        title: "Some title",
        status,
        detail: "Some detail",
        request_id: "req-1",
      }),
    );
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ kind: "problem", status, code, requestId: "req-1" });
    expect(error.detail).toBe("Some detail");
    expect(error.is(code as Parameters<ApiError["is"]>[0])).toBe(true);
  });

  it("keeps 422 field errors without echoing values", async () => {
    const error = await errorFromResponse(
      problemResponse(422, {
        type: `${BASE}validation-error`,
        title: "Validation error",
        status: 422,
        request_id: "r",
        errors: [
          {
            loc: ["body", "email"],
            msg: "value is not a valid email address",
            type: "value_error",
          },
          { loc: "bad", msg: 1, type: null },
        ],
      }),
    );
    expect(error.fieldErrors).toEqual([
      { loc: ["body", "email"], msg: "value is not a valid email address", type: "value_error" },
    ]);
  });

  it("reads Retry-After on 429", async () => {
    const error = await errorFromResponse(
      problemResponse(
        429,
        { type: `${BASE}too-many-requests`, title: "Too many requests", status: 429 },
        { "Retry-After": "42" },
      ),
    );
    expect(error.is("too-many-requests")).toBe(true);
    expect(error.retryAfterSeconds).toBe(42);
  });

  it("falls back to the X-Request-ID header", async () => {
    const error = await errorFromResponse(
      problemResponse(
        404,
        { type: `${BASE}not-found`, title: "Not found", status: 404 },
        {
          "X-Request-ID": "from-header",
        },
      ),
    );
    expect(error.requestId).toBe("from-header");
  });

  it("treats a non-problem error page (e.g. the proxy's 502) as an http error", async () => {
    const response = new Response("<html>Bad Gateway</html>", {
      status: 502,
      statusText: "Bad Gateway",
      headers: { "Content-Type": "text/html" },
    });
    const error = await errorFromResponse(response);
    expect(error).toMatchObject({ kind: "http", status: 502, code: null, title: "Bad Gateway" });
    expect(error.is("internal-error")).toBe(false);
  });

  it("treats a problem content type with a broken body as an http error", async () => {
    const response = new Response("{not json", {
      status: 500,
      headers: { "Content-Type": "application/problem+json" },
    });
    expect(await errorFromResponse(response)).toMatchObject({ kind: "http", status: 500 });
  });
});

describe("error messages", () => {
  it("never include details, bodies or request ids", async () => {
    const error = await errorFromResponse(
      problemResponse(401, {
        type: `${BASE}invalid-credentials`,
        title: "Invalid credentials",
        status: 401,
        detail: "secret-detail",
        request_id: "secret-request-id",
      }),
    );
    expect(error.message).toBe("API error 401: invalid-credentials");
    expect(error.message).not.toMatch(/secret/);
  });

  it("describe network and invalid-response errors without the cause's text", () => {
    const network = networkError(new TypeError("token=abc failed"));
    expect(network).toMatchObject({ kind: "network", status: null });
    expect(network.message).toBe("API error network: The server could not be reached");
    const invalid = invalidResponseError(new Response("x", { status: 200 }));
    expect(invalid).toMatchObject({ kind: "invalid-response", status: 200 });
  });
});
