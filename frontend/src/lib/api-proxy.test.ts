import { describe, expect, it } from "vitest";

import { API_PROXY_SOURCE, DEFAULT_API_URL, apiProxyRewrite, resolveApiUrl } from "./api-proxy";

describe("resolveApiUrl", () => {
  it("defaults to the local backend when unset or blank", () => {
    expect(resolveApiUrl(undefined)).toBe(DEFAULT_API_URL);
    expect(resolveApiUrl("   ")).toBe(DEFAULT_API_URL);
  });

  it("normalises a trailing slash and keeps the port", () => {
    expect(resolveApiUrl("http://localhost:8001/")).toBe("http://localhost:8001");
    expect(resolveApiUrl(" https://api.example.com ")).toBe("https://api.example.com");
  });

  it.each([
    ["not a url", "not a valid URL"],
    ["ftp://example.com", "http or https"],
    ["javascript:alert(1)", "http or https"],
    ["http://user:pass@example.com", "credentials"],
    ["http://example.com/api", "origin only"],
    ["http://example.com?x=1", "origin only"],
    ["http://example.com#x", "origin only"],
  ])("rejects %s", (value, message) => {
    expect(() => resolveApiUrl(value)).toThrow(message);
  });

  it("never echoes credentials in its error message", () => {
    expect(() => resolveApiUrl("http://user:s3cret@example.com")).toThrow(
      expect.objectContaining({ message: expect.not.stringContaining("s3cret") as unknown }),
    );
  });
});

describe("apiProxyRewrite", () => {
  it("forwards /api/* to the backend with the path unchanged", () => {
    expect(apiProxyRewrite("http://127.0.0.1:8000")).toEqual({
      source: API_PROXY_SOURCE,
      destination: "http://127.0.0.1:8000/api/:path*",
    });
    expect(API_PROXY_SOURCE).toBe("/api/:path*");
  });
});
