import { describe, expect, it, vi } from "vitest";

import {
  CHANNEL_NAME,
  detectCoordination,
  LOCK_NAME,
  MAX_GENERATION,
  looksLikeJwt,
  parseMessage,
} from "./coordination";

const JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln";
const UUID_A = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const UUID_B = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c";

describe("looksLikeJwt", () => {
  it("accepts a compact three-part token", () => {
    expect(looksLikeJwt(JWT)).toBe(true);
  });

  it.each([
    undefined,
    42,
    "",
    "a.b",
    "a.b.c.d",
    "a.b.c d",
    "a.b.<script>",
    `a.${"x".repeat(5000)}.c`,
  ])("rejects %j", (value) => {
    expect(looksLikeJwt(value)).toBe(false);
  });
});

describe("parseMessage", () => {
  it.each([
    { type: "token-request", nonce: "nonce-12345" },
    { type: "token-response", nonce: "nonce-12345", accessToken: JWT, generation: 2 },
    { type: "token-response", nonce: "nonce-12345", accessToken: null, generation: 0 },
    {
      type: "token-issued",
      accessToken: JWT,
      userId: UUID_A,
      organizationId: UUID_B,
      generation: 1,
    },
    { type: "signed-out", accessToken: JWT, generation: 3 },
    { type: "signed-out", accessToken: null, generation: 3 },
  ])("accepts %j", (message) => {
    expect(parseMessage(message)).toEqual(message);
  });

  it("drops unknown fields (nothing extra is passed on)", () => {
    expect(
      parseMessage({ type: "signed-out", accessToken: JWT, generation: 1, evil: "x" }),
    ).toEqual({ type: "signed-out", accessToken: JWT, generation: 1 });
  });

  it.each([
    null,
    "signed-out",
    { type: "unknown" },
    { type: "token-request", nonce: "short" },
    { type: "token-request", nonce: "has spaces in it" },
    { type: "token-response", nonce: "nonce-12345", accessToken: "nope", generation: 0 },
    { type: "token-response", nonce: "nonce-12345", accessToken: JWT }, // no generation
    { type: "token-issued", accessToken: JWT, userId: "not-a-uuid", organizationId: UUID_B },
    { type: "token-issued", accessToken: JWT, userId: UUID_A, organizationId: UUID_B },
    { type: "signed-out", accessToken: JWT }, // must say which generation
    { type: "signed-out", accessToken: "not-a-jwt", generation: 1 },
    { type: "signed-out", accessToken: null, generation: -1 },
    { type: "signed-out", accessToken: null, generation: 1.5 },
    { type: "signed-out", accessToken: null, generation: "1" },
    { type: "signed-out", accessToken: null, generation: MAX_GENERATION + 1 },
  ])("rejects %j", (message) => {
    expect(parseMessage(message)).toBeNull();
  });
});

describe("generations", () => {
  it("accept sign-in times in milliseconds, up to MAX_GENERATION", () => {
    for (const generation of [1_800_000_000_000, MAX_GENERATION]) {
      expect(parseMessage({ type: "signed-out", accessToken: null, generation })).toEqual({
        type: "signed-out",
        accessToken: null,
        generation,
      });
    }
  });
});

describe("detectCoordination", () => {
  class FakeChannel {
    constructor(public readonly name: string) {}
  }
  const locks = {
    request: vi.fn(async (_n: string, _o: object, callback: () => Promise<unknown>) => callback()),
  };
  const full = { isSecureContext: true, navigator: { locks }, BroadcastChannel: FakeChannel };

  it("uses Web Locks (exclusive) and the session channel when everything is available", async () => {
    const coordination = detectCoordination(full);
    expect(coordination).not.toBeNull();
    await expect(coordination!.locks.request(LOCK_NAME, async () => "done")).resolves.toBe("done");
    expect(locks.request).toHaveBeenCalledWith(
      LOCK_NAME,
      { mode: "exclusive" },
      expect.any(Function),
    );
    expect((coordination!.openChannel() as unknown as FakeChannel).name).toBe(CHANNEL_NAME);
  });

  it.each([
    ["an insecure context", { ...full, isSecureContext: false }],
    ["no Web Locks", { ...full, navigator: {} }],
    ["no BroadcastChannel", { ...full, BroadcastChannel: undefined }],
    ["neither", { isSecureContext: true }],
  ])("returns null (fallback mode) for %s", (_label, env) => {
    expect(detectCoordination(env)).toBeNull();
  });
});
