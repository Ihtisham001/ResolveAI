import { describe, expect, it } from "vitest";

import { Browser, seededRandom, type Tab } from "@/test-support/session-sim";

import { MAX_GENERATION } from "./coordination";
import {
  type IdentityChange,
  MAX_REJECTED_TOKENS,
  SessionLockReentryError,
} from "./session-manager";

// Deterministic multi-tab simulations of the session protocol (P2-T7.4,
// docs/SECURITY_DESIGN.md §2.4). Every scenario also checks the safety invariants: the backend
// never detected refresh-token reuse and never had two refreshes in flight at once. The
// "detectors" block proves both checks fire when serialisation is deliberately broken.

function invariants(browser: Browser) {
  expect(browser.backend.reuseDetections, "refresh-token reuse detected").toBe(0);
  expect(browser.backend.overlappingRefreshes, "refreshes overlapped").toBe(0);
}

async function startTabs(browser: Browser, count: number): Promise<Tab[]> {
  const tabs = Array.from({ length: count }, () => browser.openTab());
  for (const tab of tabs) tab.manager.connect();
  await browser.sim.run();
  return tabs;
}

function signedInBrowser() {
  const browser = new Browser();
  const user = browser.backend.addUser(1);
  browser.backend.login(user);
  return { browser, user };
}

/** Run `work` inside the simulation and return its outcome (value or error). */
async function settle<T>(
  browser: Browser,
  work: () => Promise<T>,
): Promise<{ ok: true; value: T } | { ok: false; error: unknown }> {
  const outcome = work().then(
    (value) => ({ ok: true as const, value }),
    (error: unknown) => ({ ok: false as const, error }),
  );
  await browser.sim.run();
  return outcome;
}

describe("detectors (negative control)", () => {
  it("overlap and reuse are detected when the lock does not exclude", async () => {
    const { browser } = signedInBrowser();
    browser.locks.broken = true;
    await startTabs(browser, 3);
    expect(browser.backend.overlappingRefreshes).toBeGreaterThan(0);
    expect(browser.backend.reuseDetections).toBeGreaterThan(0);
  });

  it("the same start-up with a working lock: neither fires", async () => {
    const { browser } = signedInBrowser();
    await startTabs(browser, 3);
    invariants(browser);
  });
});

describe("restore at start-up", () => {
  it("restores the session from the refresh cookie", async () => {
    const { browser } = signedInBrowser();
    const [tab] = await startTabs(browser, 1);
    expect(tab.manager.getState()).toMatchObject({ status: "signedIn", mode: "coordinated" });
    expect(tab.manager.getState().me?.user.email).toBe("user1@example.test");
    expect(browser.backend.accepts(tab.manager.getAccessToken())).toBe(true);
    expect(browser.backend.calls.refresh).toBe(1);
    invariants(browser);
  });

  it("is signed out without a refresh cookie", async () => {
    const browser = new Browser();
    const [tab] = await startTabs(browser, 1);
    expect(tab.manager.getState().status).toBe("signedOut");
    expect(tab.manager.getAccessToken()).toBeNull();
    invariants(browser);
  });

  it.each([2, 5])("%i tabs starting together rotate exactly once", async (count) => {
    const { browser } = signedInBrowser();
    const tabs = await startTabs(browser, count);
    expect(browser.backend.calls.refresh).toBe(1);
    expect(new Set(tabs.map((tab) => tab.manager.getAccessToken())).size).toBe(1);
    for (const tab of tabs) {
      expect(tab.manager.getState().status).toBe("signedIn");
      expect(browser.backend.accepts(tab.manager.getAccessToken())).toBe(true);
    }
    invariants(browser);
  });

  it("hands over the lock without the token-issued message (asks instead)", async () => {
    const { browser } = signedInBrowser();
    browser.hub.drop = (_from, _to, message) => message.type === "token-issued";
    const tabs = await startTabs(browser, 2);
    expect(browser.backend.calls.refresh).toBe(1);
    for (const tab of tabs)
      expect(browser.backend.accepts(tab.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("a late tab adopts the current token after several rotations, without refreshing", async () => {
    const { browser } = signedInBrowser();
    const [first] = await startTabs(browser, 1);
    for (let i = 0; i < 3; i++) {
      await settle(browser, () => first.manager.acquireToken(first.manager.getAccessToken()));
    }
    expect(browser.backend.calls.refresh).toBe(4);
    const late = browser.openTab();
    late.manager.connect();
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(4); // no new rotation
    expect(late.manager.getAccessToken()).toBe(first.manager.getAccessToken());
    expect(late.manager.getState().status).toBe("signedIn");
    invariants(browser);
  });
});

describe("choosing among other tabs' tokens", () => {
  /** A has the valid token; B kept a stale one (it missed A's rotation). */
  async function staleAndFresh() {
    const { browser, user } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    browser.hub.drop = (_from, to, message) => to === b.id && message.type === "token-issued";
    await settle(browser, () => a.manager.acquireToken(a.manager.getAccessToken()));
    browser.hub.drop = () => false;
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(true);
    expect(browser.backend.accepts(b.manager.getAccessToken())).toBe(false);
    return { browser, user, a, b };
  }

  it("validates candidates with /me and picks the valid one (no refresh)", async () => {
    const { browser, a, b } = await staleAndFresh();
    browser.hub.delay = (from) => (from === b.id ? 1 : 20); // the stale token arrives first
    const refreshes = browser.backend.calls.refresh;
    const c = browser.openTab();
    c.manager.connect();
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(refreshes);
    expect(c.manager.getAccessToken()).toBe(a.manager.getAccessToken());
    invariants(browser);
  });

  it("refreshes exactly once when every candidate is invalid", async () => {
    const { browser, a, b } = await staleAndFresh();
    a.close(); // only the stale token is left
    const stale = b.manager.getAccessToken();
    const refreshes = browser.backend.calls.refresh;
    const c = browser.openTab();
    c.manager.connect();
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(refreshes + 1);
    expect(browser.backend.accepts(c.manager.getAccessToken())).toBe(true);
    expect(c.manager.getAccessToken()).not.toBe(stale);
    expect(b.manager.getAccessToken()).toBe(c.manager.getAccessToken()); // via token-issued
    invariants(browser);
  });

  it("never re-checks or adopts a token the server refused", async () => {
    const { browser, a, b } = await staleAndFresh();
    a.close();
    const stale = b.manager.getAccessToken()!;
    const c = browser.openTab();
    c.manager.connect();
    await browser.sim.run();
    const checks = browser.backend.meTokens.filter((token) => token === stale).length;
    await settle(browser, () => c.manager.acquireToken(c.manager.getAccessToken()));
    expect(browser.backend.meTokens.filter((token) => token === stale).length).toBe(checks);
    expect(c.manager.getAccessToken()).not.toBe(stale);
    invariants(browser);
  });

  it("a /me failure during the check reports an error and does not refresh", async () => {
    const { browser } = signedInBrowser();
    await startTabs(browser, 1);
    browser.backend.forceMeStatus = 503;
    const c = browser.openTab();
    c.manager.connect();
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(1);
    expect(c.manager.getState().status).toBe("error");
    expect(c.manager.getState().error?.status).toBe(503);
    invariants(browser);
  });

  it("recovers from token-issued messages arriving out of order", async () => {
    const { browser } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    let issued = 0;
    browser.hub.delay = (from, to, message) => {
      if (from !== a.id || to !== b.id || message.type !== "token-issued") return 1;
      issued += 1;
      return issued === 1 ? 1000 : 1; // the first rotation's message arrives last
    };
    void a.manager.acquireToken(a.manager.getAccessToken());
    browser.sim.schedule(600, () => void a.manager.acquireToken(a.manager.getAccessToken()));
    await browser.sim.run();
    expect(issued).toBe(2);
    expect(browser.backend.accepts(b.manager.getAccessToken())).toBe(false); // older token adopted
    const refreshes = browser.backend.calls.refresh;
    await settle(browser, () => b.manager.acquireToken(b.manager.getAccessToken()));
    expect(browser.backend.calls.refresh).toBe(refreshes); // took A's token, no rotation
    expect(b.manager.getAccessToken()).toBe(a.manager.getAccessToken());
    invariants(browser);
  });

  it("works with simultaneous rotations (no latency) and never reads token contents", async () => {
    const { browser } = signedInBrowser();
    browser.backend.latency = () => 0;
    browser.hub.delay = () => 0;
    const tabs = await startTabs(browser, 3);
    expect(browser.backend.calls.refresh).toBe(1);
    for (const tab of tabs)
      expect(browser.backend.accepts(tab.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("remembers at most MAX_REJECTED_TOKENS refused tokens", async () => {
    const { browser } = signedInBrowser();
    const [tab] = await startTabs(browser, 1);
    for (let i = 0; i < MAX_REJECTED_TOKENS + 10; i++) {
      await settle(browser, () => tab.manager.acquireToken(tab.manager.getAccessToken()));
    }
    expect(tab.manager.rejectedTokenCount).toBe(MAX_REJECTED_TOKENS);
    expect(browser.backend.accepts(tab.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });
});

describe("tabs closing, slow tabs, late answers", () => {
  it("a lock holder closing during the collection window: the next tab refreshes", async () => {
    const { browser } = signedInBrowser();
    const a = browser.openTab();
    const b = browser.openTab();
    a.manager.connect();
    b.manager.connect();
    browser.sim.schedule(50, () => a.close()); // A holds the lock and is collecting
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(1);
    expect(b.manager.getState().status).toBe("signedIn");
    expect(browser.backend.accepts(b.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("replies arriving after the window cost at most one extra rotation, never reuse", async () => {
    const { browser } = signedInBrowser();
    const [a] = await startTabs(browser, 1);
    browser.hub.delay = (_from, _to, message) => (message.type === "token-response" ? 500 : 1);
    const c = browser.openTab();
    c.manager.connect();
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(2);
    expect(a.manager.getAccessToken()).toBe(c.manager.getAccessToken()); // via token-issued
    expect(browser.backend.accepts(c.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("a late /me answer does not overwrite a newer token (finding 6)", async () => {
    const { browser, user: first } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b, c] = await startTabs(browser, 3);
    browser.backend.tabLatency.set(a.id, 400); // A's /me checks take 800 ms
    // B signs in as user 2: A starts a slow /me check of that token. While it is pending, C signs
    // in as user 1 again; A adopts C's token. Then A's late answer for B's token arrives.
    void b.signIn(second);
    browser.sim.schedule(100, () => void c.signIn(first));
    await browser.sim.run();
    expect(browser.backend.calls.login).toBe(2);
    // The browser's newest session is C's: A must hold it, not the token its late /me was for.
    expect(a.manager.getAccessToken()).toBe(c.manager.getAccessToken());
    expect(a.manager.getState().me?.user.id).toBe(first.id);
    invariants(browser);
  });

  it("reconnecting re-checks the session after missed messages (finding 4)", async () => {
    const { browser } = signedInBrowser();
    const a = browser.openTab();
    const b = browser.openTab();
    const disconnectA = a.manager.connect();
    b.manager.connect();
    await browser.sim.run();
    disconnectA(); // e.g. the provider unmounted: A stops listening
    await settle(browser, () => b.manager.logout());
    expect(a.manager.getState().status).toBe("signedIn"); // missed the signed-out message
    a.manager.connect(); // remounted
    await browser.sim.run();
    expect(a.manager.getState().status).toBe("signedOut");
    invariants(browser);
  });
});

describe("refresh failures", () => {
  it.each([
    [429, "too-many-requests", 30],
    [503, "service-unavailable", null],
  ])(
    "a %i keeps the session and reports the error, without looping",
    async (status, code, retry) => {
      const { browser } = signedInBrowser();
      browser.backend.forceRefreshStatus = status;
      const [tab] = await startTabs(browser, 1);
      expect(tab.manager.getState().status).toBe("error");
      expect(tab.manager.getState().error).toMatchObject({
        status,
        code,
        retryAfterSeconds: retry,
      });
      expect(browser.backend.calls.refresh).toBe(1);
      browser.backend.forceRefreshStatus = null; // the cookie is untouched: a retry restores it
      await settle(browser, () => tab.manager.retry());
      expect(tab.manager.getState().status).toBe("signedIn");
      invariants(browser);
    },
  );

  it("a network failure is reported as such", async () => {
    const { browser } = signedInBrowser();
    browser.backend.failNetwork = true;
    const [tab] = await startTabs(browser, 1);
    expect(tab.manager.getState().status).toBe("error");
    expect(tab.manager.getState().error?.kind).toBe("network");
    invariants(browser);
  });

  it("a deactivated user is signed out in every tab", async () => {
    const { browser, user } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    browser.backend.deactivate(user);
    await settle(browser, () => a.manager.acquireToken(a.manager.getAccessToken()));
    expect(a.manager.getState().status).toBe("signedOut");
    expect(b.manager.getState().status).toBe("signedOut"); // signed-out was broadcast
    invariants(browser);
  });
});

describe("logout (finding 1)", () => {
  it("revokes the session and signs out every tab", async () => {
    const { browser } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    const token = b.manager.getAccessToken();
    const outcome = await settle(browser, () => a.manager.logout());
    expect(outcome.ok).toBe(true);
    expect(browser.backend.calls.logout).toBe(1);
    expect(browser.backend.cookie).toBeNull();
    expect(a.manager.getState().status).toBe("signedOut");
    expect(b.manager.getState().status).toBe("signedOut");
    expect(browser.backend.accepts(token)).toBe(false);
    invariants(browser);
  });

  it.each([
    ["429 (rate limited)", "status", 429],
    ["503", "status", 503],
    ["network failure", "network", 0],
  ])("a %s is reported, and no tab claims to be signed out", async (_label, kind, status) => {
    const { browser } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    if (kind === "network") browser.backend.failNetwork = true;
    else browser.backend.forceLogoutStatus = status;
    const outcome = await settle(browser, () => a.manager.logout());
    expect(outcome.ok).toBe(false);
    for (const tab of [a, b]) expect(tab.manager.getState().status).toBe("signedIn");
    expect(a.manager.getState().error).not.toBeNull();
    expect(browser.backend.cookieIsLive()).toBe(true); // the session really is still alive
    // Once the server confirms, logout succeeds as usual.
    browser.backend.failNetwork = false;
    browser.backend.forceLogoutStatus = null;
    expect((await settle(browser, () => a.manager.logout())).ok).toBe(true);
    expect(b.manager.getState().status).toBe("signedOut");
    expect(browser.backend.cookieIsLive()).toBe(false);
    invariants(browser);
  });
});

describe("signing in (finding 2)", () => {
  it("signInWith sends the login under the lock and shares the session", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    const [a, b] = await startTabs(browser, 2);
    await settle(browser, () => a.signIn(user));
    expect(a.manager.getState().status).toBe("signedIn");
    expect(b.manager.getState().status).toBe("signedIn"); // a signed-out tab follows the login
    expect(b.manager.getAccessToken()).toBe(a.manager.getAccessToken());
    invariants(browser);
  });

  it("a login error is returned unchanged and leaves the session alone", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    user.active = false;
    const [a] = await startTabs(browser, 1);
    const outcome = await settle(browser, () => a.signIn(user));
    expect(outcome.ok).toBe(false);
    expect(a.manager.getState().status).toBe("signedOut");
  });

  it("a refresh that fails while another tab logs in cannot undo the login", async () => {
    // A's refresh cookie died server-side. The moment A sends its (doomed) refresh, B starts a
    // login. Without the lock the login's new cookie would arrive first and A's 401 response
    // would then delete it; with the lock B's login waits until A's refresh is complete.
    const { browser, user } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    browser.backend.revokeAll(user);
    browser.backend.tabLatency.set(a.id, 50); // A's refresh is slow on the wire
    browser.backend.onRequest = (path, tab) => {
      if (tab === a.id && path === "/api/v1/auth/refresh") {
        browser.backend.onRequest = null;
        void b.signIn(second);
      }
    };
    void a.manager.acquireToken(a.manager.getAccessToken());
    await browser.sim.run();
    expect(browser.backend.calls.login).toBe(1);
    expect(b.manager.getState().status).toBe("signedIn");
    expect(b.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.cookieIsLive()).toBe(true); // the login's cookie survived
    expect(browser.backend.accepts(b.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("a signed-out message about an older session does not sign out a newer login", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    browser.hub.delay = (_f, _t, message) => (message.type === "signed-out" ? 500 : 1);
    void a.manager.logout(); // its signed-out message is slow
    browser.sim.schedule(100, () => void b.signIn(second)); // B logs in meanwhile
    await browser.sim.run();
    expect(b.manager.getState().status).toBe("signedIn");
    expect(b.manager.getState().me?.user.id).toBe(second.id);
    invariants(browser);
  });

  it("another tab signing in as someone else switches this tab and reports it (D-7.4-2)", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    const changes: IdentityChange[] = [];
    a.manager.onIdentityChange((change) => changes.push(change));
    await settle(browser, () => b.signIn(second));
    expect(a.manager.getState().me?.user.id).toBe(second.id);
    expect(changes).toHaveLength(1);
    expect(changes[0].previous.user.email).toBe("user1@example.test");
    expect(changes[0].current.user.email).toBe("user2@example.test");
    invariants(browser);
  });
});

describe("messages", () => {
  it("ignores malformed and rogue messages", async () => {
    const { browser } = signedInBrowser();
    const [a] = await startTabs(browser, 1);
    const before = a.manager.getAccessToken()!;
    const rogue = browser.hub.open("rogue");
    const otherToken = "rogue.token.value";
    for (const data of [
      { type: "token-issued", accessToken: "not-a-jwt", userId: "x", organizationId: "y" },
      { type: "signed-out", accessToken: otherToken }, // no generation: malformed
      { type: "signed-out", accessToken: otherToken, generation: 0 }, // about another session
      {
        type: "token-response",
        nonce: "nonce-unrequested",
        accessToken: otherToken,
        generation: 9,
      },
      { type: "nonsense" },
      "signed-out",
    ]) {
      rogue.postMessage(data as never);
    }
    await browser.sim.run();
    expect(a.manager.getAccessToken()).toBe(before);
    expect(a.manager.getState().status).toBe("signedIn");
    invariants(browser);
  });

  it("a rejected token is announced, so tabs holding the same token sign out", async () => {
    const { browser, user } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    const token = a.manager.getAccessToken()!;
    browser.backend.deactivate(user);
    a.manager.signOutAfterRejection(token);
    await browser.sim.run();
    expect(b.manager.getState().status).toBe("signedOut");
    invariants(browser);
  });
});

describe("fallback mode (never refreshes)", () => {
  it("without coordination: no restore, sign-in works, a 401 signs out", async () => {
    const { browser, user } = signedInBrowser();
    const tab = browser.openTab({ coordination: null });
    tab.manager.connect();
    await browser.sim.run();
    expect(tab.manager.getState()).toMatchObject({ status: "signedOut", mode: "fallback" });
    await settle(browser, () => tab.signIn(user));
    expect(tab.manager.getState().status).toBe("signedIn");
    await settle(browser, () => tab.manager.acquireToken(tab.manager.getAccessToken()));
    expect(tab.manager.getState().status).toBe("signedOut");
    expect(browser.backend.calls.refresh).toBe(0);
  });

  it.each([
    ["the lock is not supported at runtime", "lock"],
    ["the channel cannot be opened", "open"],
    ["posting a message fails at runtime", "post"],
  ])("switches to fallback when %s", async (_label, failure) => {
    const { browser } = signedInBrowser();
    const tab = browser.openTab();
    if (failure === "lock") {
      browser.locks.failing.set(tab.id, new DOMException("no", "NotSupportedError"));
    }
    if (failure === "open") browser.hub.failOpen.add(tab.id);
    if (failure === "post") browser.hub.failPost.add(tab.id);
    tab.manager.connect();
    await browser.sim.run();
    expect(tab.manager.getState().mode).toBe("fallback");
    expect(tab.manager.getState().status).toBe("signedOut");
    expect(browser.backend.calls.refresh).toBe(0);
  });
});

describe("second review fixes", () => {
  it("M1: a logout reaches tabs whose token the logging-out tab never saw", async () => {
    const { browser } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    // B rotates; A misses the message and still holds the old (now revoked) token.
    browser.hub.drop = (_f, to, message) => to === a.id && message.type === "token-issued";
    await settle(browser, () => b.manager.acquireToken(b.manager.getAccessToken()));
    browser.hub.drop = () => false;
    expect(a.manager.getAccessToken()).not.toBe(b.manager.getAccessToken());
    expect((await settle(browser, () => a.manager.logout())).ok).toBe(true);
    expect(browser.backend.cookieIsLive()).toBe(false);
    expect(b.manager.getState().status).toBe("signedOut"); // re-checked its token: refused
    invariants(browser);
  });

  it("M1: logout announces the token current after the server confirmed it", async () => {
    const { browser } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    // B rotates while A waits for the lock to log out; A adopts B's new token meanwhile.
    void b.manager.acquireToken(b.manager.getAccessToken());
    browser.sim.schedule(1, () => void a.manager.logout());
    await browser.sim.run();
    expect(b.manager.getState().status).toBe("signedOut");
    // A named B's rotated token, so B signed out at once: the only /me call with that token is
    // B's own load after rotating, not a re-check (which a stale announced token would force).
    const rotated = browser.backend.meTokens.at(-1)!;
    expect(browser.backend.meTokens.filter((token) => token === rotated)).toHaveLength(1);
    invariants(browser);
  });

  it("M1: a logout from a tab without a token still signs the other tabs out", async () => {
    const { browser } = signedInBrowser();
    const [b] = await startTabs(browser, 1);
    // A starts while it cannot reach B and the refresh fails: status "error", no token.
    browser.hub.drop = (from, to) => from === b.id || to === b.id;
    browser.backend.forceRefreshStatus = 503;
    const a = browser.openTab();
    a.manager.connect();
    await browser.sim.run();
    browser.hub.drop = () => false;
    browser.backend.forceRefreshStatus = null;
    expect(a.manager.getState().status).toBe("error");
    expect(a.manager.getAccessToken()).toBeNull();
    expect((await settle(browser, () => a.manager.logout())).ok).toBe(true);
    expect(b.manager.getState().status).toBe("signedOut");
    invariants(browser);
  });

  it("M2: a late message about an older login cannot undo a newer sign-in", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    // B rotates (old login, user 1); its message to A is very late.
    browser.hub.delay = (from, to, message) =>
      from === b.id && to === a.id && message.type === "token-issued" ? 2000 : 1;
    void b.manager.acquireToken(b.manager.getAccessToken());
    browser.sim.schedule(50, () => void a.signIn(second)); // A signs in as user 2 meanwhile
    await browser.sim.run();
    expect(a.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(true);
    expect(b.manager.getState().me?.user.id).toBe(second.id); // B followed the newer login
    invariants(browser);
  });

  it("M2: an older message arriving while the sign-in is loading /me cannot undo it", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    browser.backend.tabLatency.set(a.id, 100); // A's sign-in is slow: its /me ends ~800 ms
    browser.hub.delay = (from, to, message) =>
      from === b.id && to === a.id && message.type === "token-issued" ? 500 : 1;
    void b.manager.acquireToken(b.manager.getAccessToken()); // message reaches A mid sign-in
    browser.sim.schedule(10, () => void a.signIn(second));
    await browser.sim.run();
    expect(a.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("generations: a new tab adopts the newest login, not an older one still alive", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [x, y] = await startTabs(browser, 2);
    // Y signs in as user 2; X misses it and keeps user 1's (still valid) older session.
    browser.hub.drop = (_f, to, message) => to === x.id && message.type === "token-issued";
    await settle(browser, () => y.signIn(second));
    browser.hub.drop = () => false;
    expect(x.manager.getState().me?.user.id).not.toBe(second.id);
    // A new tab hears from X first, but must pick Y's newer-generation token.
    browser.hub.delay = (from) => (from === x.id ? 1 : 50);
    const z = browser.openTab();
    z.manager.connect();
    await browser.sim.run();
    expect(z.manager.getState().me?.user.id).toBe(second.id);
    expect(z.manager.getAccessToken()).toBe(y.manager.getAccessToken());
    invariants(browser);
  });

  it("generations: an older login is never adopted, even when the newest token is stale", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [x, y, w] = await startTabs(browser, 3);
    // Y signs in as user 2 (generation 1); X misses it and keeps user 1's still-valid session.
    browser.hub.drop = (_f, to, message) => to === x.id && message.type === "token-issued";
    await settle(browser, () => y.signIn(second));
    // W rotates user 2's session; Y misses that, so Y's generation-1 token is now stale.
    browser.hub.drop = (_f, to, message) =>
      (to === x.id || to === y.id) && message.type === "token-issued";
    await settle(browser, () => w.manager.acquireToken(w.manager.getAccessToken()));
    browser.hub.drop = () => false;
    w.close();
    expect(browser.backend.accepts(x.manager.getAccessToken())).toBe(true); // older login, alive
    expect(browser.backend.accepts(y.manager.getAccessToken())).toBe(false); // newest, stale
    // A new tab must not fall back to X's older login: it refreshes the cookie's (newest) session.
    const z = browser.openTab();
    z.manager.connect();
    await browser.sim.run();
    expect(z.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.accepts(z.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("M3: calling back into the lock from a sign-in request fails at once, never hangs", async () => {
    const { browser, user } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    const held = a.manager.getAccessToken();
    const outcome = await settle(browser, () =>
      a.manager.signInWith(async () => {
        // What createSessionClient does after a 401: needs a token, so it needs the lock.
        await a.manager.acquireToken(held);
        throw new Error("unreachable");
      }),
    );
    expect(outcome.ok).toBe(false);
    expect((outcome as { error: unknown }).error).toBeInstanceOf(SessionLockReentryError);
    // The lock was released: other tabs still work.
    await settle(browser, () => b.manager.acquireToken(b.manager.getAccessToken()));
    expect(browser.backend.accepts(b.manager.getAccessToken())).toBe(true);
    void user;
    invariants(browser);
  });

  it("L1: a signed-out tab that reconnects picks up a login made meanwhile", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    const a = browser.openTab();
    const b = browser.openTab();
    const disconnectA = a.manager.connect();
    b.manager.connect();
    await browser.sim.run();
    disconnectA();
    await settle(browser, () => b.signIn(user));
    expect(a.manager.getState().status).toBe("signedOut"); // missed it
    const refreshes = browser.backend.calls.refresh;
    a.manager.connect();
    await browser.sim.run();
    expect(a.manager.getState().status).toBe("signedIn");
    expect(browser.backend.calls.refresh).toBe(refreshes); // adopted, no refresh
    invariants(browser);
  });

  it("L2: an error thrown by the sign-in request is not mistaken for a lock failure", async () => {
    const browser = new Browser();
    browser.backend.addUser(1);
    const [a] = await startTabs(browser, 1);
    let calls = 0;
    const outcome = await settle(browser, () =>
      a.manager.signInWith(async () => {
        calls += 1;
        throw new DOMException("blocked", "SecurityError");
      }),
    );
    expect(outcome.ok).toBe(false);
    expect(calls).toBe(1); // never re-run without the lock
    expect(a.manager.getState().mode).toBe("coordinated");
  });
});

describe("third review fixes", () => {
  it("H1: a 401 arriving while this tab is already refreshing shares that refresh", async () => {
    const { browser } = signedInBrowser();
    const [a] = await startTabs(browser, 1);
    const held = a.manager.getAccessToken()!;
    const refreshes = browser.backend.calls.refresh;
    const first = a.manager.acquireToken(held).then(
      (value) => ({ ok: true as const, value }),
      (error: unknown) => ({ ok: false as const, error }),
    );
    let second: Promise<unknown> | null = null;
    // 50 ms later the lock is held (collection window): a second caller's 401 arrives.
    browser.sim.schedule(50, () => {
      second = a.manager.acquireToken(held).then(
        (value) => ({ ok: true as const, value }),
        (error: unknown) => ({ ok: false as const, error }),
      );
    });
    await browser.sim.run();
    const [one, two] = await Promise.all([first, second]);
    expect(one).toMatchObject({ ok: true });
    expect(two).toEqual(one);
    expect(browser.backend.calls.refresh).toBe(refreshes + 1);
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("H1: logout requested while the start-up restore holds the lock waits, then logs out", async () => {
    const { browser } = signedInBrowser();
    const a = browser.openTab();
    a.manager.connect(); // restore takes the lock
    let outcome: Promise<unknown> | null = null;
    browser.sim.schedule(10, () => {
      outcome = a.manager.logout().then(
        () => "ok",
        (error: unknown) => error,
      );
    });
    await browser.sim.run();
    expect(await outcome).toBe("ok");
    expect(a.manager.getState().status).toBe("signedOut");
    expect(browser.backend.cookieIsLive()).toBe(false);
    invariants(browser);
  });

  it("H1: sign-in requested while a background refresh holds the lock waits, then signs in", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a] = await startTabs(browser, 1);
    void a.manager.acquireToken(a.manager.getAccessToken()); // background refresh
    let outcome: Promise<unknown> | null = null;
    browser.sim.schedule(10, () => {
      outcome = a.signIn(second).then(
        () => "ok",
        (error: unknown) => error,
      );
    });
    await browser.sim.run();
    expect(await outcome).toBe("ok");
    expect(a.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.accepts(a.manager.getAccessToken())).toBe(true);
    invariants(browser);
  });

  it("M-a: ready() starts the restore without connect(); connect() then reuses it", async () => {
    const { browser } = signedInBrowser();
    const a = browser.openTab();
    const outcome = await settle(browser, () => a.manager.ready());
    expect(outcome.ok).toBe(true);
    expect(a.manager.getState().status).toBe("signedIn");
    a.manager.connect();
    await browser.sim.run();
    expect(browser.backend.calls.refresh).toBe(1);
    invariants(browser);
  });
  it("M-b: a tab with a higher generation that did not answer still adopts a later login", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    const second = browser.backend.addUser(2);
    const a = browser.openTab();
    const disconnectA = a.manager.connect();
    await browser.sim.run();
    // A signs in three times (a high generation), logs out and stops listening.
    for (let i = 0; i < 3; i++) await settle(browser, () => a.signIn(user));
    await settle(browser, () => a.manager.logout());
    disconnectA();
    // A fresh tab gets no answer from A and signs in as someone else.
    const b = browser.openTab();
    b.manager.connect();
    await browser.sim.run();
    await settle(browser, () => b.signIn(second));
    // A comes back: it must take over B's login (without refreshing), and follow B's rotations.
    const refreshes = browser.backend.calls.refresh;
    a.manager.connect();
    await browser.sim.run();
    expect(a.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.calls.refresh).toBe(refreshes);
    await settle(browser, () => b.manager.acquireToken(b.manager.getAccessToken()));
    expect(a.manager.getAccessToken()).toBe(b.manager.getAccessToken());
    invariants(browser);
  });

  it("M-b: a slow tab holding a higher generation still follows another user's login", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    // A signs in repeatedly while B is not listening, so only A knows the high generation.
    browser.hub.drop = (_from, to) => to === b.id;
    for (let i = 0; i < 3; i++) await settle(browser, () => a.signIn(user));
    browser.hub.drop = () => false;
    // A answers too slowly for B's collection window; B signs in as user 2.
    browser.hub.delay = (from, _to, message) =>
      from === a.id && message.type === "token-response" ? 500 : 1;
    const changes: IdentityChange[] = [];
    a.manager.onIdentityChange((change) => changes.push(change));
    await settle(browser, () => b.signIn(second));
    expect(a.manager.getState().me?.user.id).toBe(second.id); // D-7.4-2
    expect(changes).toHaveLength(1);
    invariants(browser);
  });

  it("L-a: two logins whose tabs did not hear each other still get distinct generations", async () => {
    const browser = new Browser();
    const user = browser.backend.addUser(1);
    const second = browser.backend.addUser(2);
    const [x, y] = await startTabs(browser, 2); // both signed out
    // Y misses X's login; then X misses (and does not answer) Y's login.
    browser.hub.drop = (from, to) => from === x.id && to === y.id;
    await settle(browser, () => x.signIn(user));
    browser.hub.drop = (_from, to) => to === x.id;
    await settle(browser, () => y.signIn(second));
    browser.hub.drop = () => false;
    expect(x.manager.getState().me?.user.id).toBe(user.id);
    expect(browser.backend.accepts(x.manager.getAccessToken())).toBe(true); // older login, alive
    // A new tab hears X first; it must adopt the newer login (the cookie's), not X's.
    browser.hub.delay = (from, _to, message) =>
      message.type === "token-response" && from === y.id ? 50 : 1;
    const z = browser.openTab();
    z.manager.connect();
    await browser.sim.run();
    expect(z.manager.getState().me?.user.id).toBe(second.id);
    expect(z.manager.getAccessToken()).toBe(y.manager.getAccessToken());
    invariants(browser);
  });
  it("L-b: a refused token cannot raise the generation and silence newer logins", async () => {
    const { browser } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b] = await startTabs(browser, 2);
    // Only A receives the forged message, and A answers B too slowly to pass anything on.
    browser.hub.drop = (from, to) => from === "rogue" && to !== a.id;
    browser.hub.delay = (from, _to, message) =>
      from === a.id && message.type === "token-response" ? 500 : 1;
    const rogue = browser.hub.open("rogue");
    rogue.postMessage({
      type: "token-issued",
      accessToken: "rogue.token.value",
      userId: "00000000-0000-4000-8000-000000000099",
      organizationId: "00000000-0000-4000-8000-000000000098",
      generation: MAX_GENERATION,
    } as never);
    await browser.sim.run();
    expect(a.manager.getState().me?.user.email).toBe("user1@example.test");
    await settle(browser, () => b.signIn(second));
    expect(a.manager.getState().me?.user.id).toBe(second.id);
    invariants(browser);
  });
  it("L-c: a page resumed from the back/forward cache re-checks its session", async () => {
    const { browser } = signedInBrowser();
    const [a, b] = await startTabs(browser, 2);
    // While A is in the cache it misses B's logout; A's token died with the session.
    browser.hub.drop = (_from, to) => to === a.id;
    await settle(browser, () => b.manager.logout());
    browser.hub.drop = () => false;
    expect(a.manager.getState().status).toBe("signedIn");
    a.resume();
    await browser.sim.run();
    expect(a.manager.getState().status).toBe("signedOut");
    invariants(browser);
  });

  it("L-c: a disconnected tab stops listening for resume events", async () => {
    const { browser } = signedInBrowser();
    const a = browser.openTab();
    const disconnect = a.manager.connect();
    await browser.sim.run();
    disconnect();
    const calls = browser.backend.calls.me;
    a.resume();
    await browser.sim.run();
    expect(browser.backend.calls.me).toBe(calls);
    // Connecting again subscribes again.
    a.manager.connect();
    await browser.sim.run();
    const afterReconnect = browser.backend.calls.me;
    a.resume();
    await browser.sim.run();
    expect(browser.backend.calls.me).toBe(afterReconnect + 1);
  });
});

describe("fourth review fix", () => {
  it("a tab that missed a login offers its older token with its own generation", async () => {
    const { browser, user } = signedInBrowser();
    const second = browser.backend.addUser(2);
    const [a, b, c] = await startTabs(browser, 3);
    // C misses A's login as user 2 and keeps user 1's (still valid) token.
    browser.hub.drop = (_from, to, message) => to === c.id && message.type === "token-issued";
    await settle(browser, () => a.signIn(second));
    browser.hub.drop = () => false;
    expect(c.manager.getState().me?.user.id).toBe(user.id);
    // A failed sign-in in C teaches C the newest generation, but C's token stays user 1's.
    await settle(browser, () =>
      c.manager.signInWith(async () => {
        throw new Error("wrong password");
      }),
    );
    // C answers first. B (recovering from a 401) and a new tab must not adopt user 1.
    browser.hub.delay = (from, _to, message) =>
      message.type === "token-response" && from !== c.id ? 50 : 1;
    await settle(browser, () => b.manager.acquireToken(b.manager.getAccessToken()));
    expect(b.manager.getState().me?.user.id).toBe(second.id);
    const d = browser.openTab();
    d.manager.connect();
    await browser.sim.run();
    expect(d.manager.getState().me?.user.id).toBe(second.id);
    expect(browser.backend.familyOf(d.manager.getAccessToken())).toBe(
      browser.backend.cookieFamily(),
    );
    invariants(browser);
  });
});

describe("seeded interleavings", () => {
  it("200 random schedules: never reuse, never overlap, every tab ends with a valid token", async () => {
    let seedsWithStaleTabs = 0;
    let seedsWithExtraRotations = 0;
    for (let seed = 1; seed <= 200; seed++) {
      const random = seededRandom(seed);
      const { browser } = signedInBrowser();
      browser.backend.latency = () => Math.floor(random() * 40);
      browser.hub.delay = () => Math.floor(random() * 300);
      browser.hub.drop = (_f, _t, message) => message.type !== "token-request" && random() < 0.15;
      const tabs = Array.from({ length: 2 + (seed % 4) }, () => browser.openTab());
      for (const tab of tabs) {
        browser.sim.schedule(Math.floor(random() * 400), () => void tab.manager.connect());
      }
      // Tabs hit 401s later and recover, as API calls would.
      for (const tab of tabs) {
        browser.sim.schedule(500 + Math.floor(random() * 800), () => {
          void tab.manager.acquireToken(tab.manager.getAccessToken()).catch(() => undefined);
        });
      }
      await browser.sim.run();
      expect(browser.backend.reuseDetections, `seed ${seed}`).toBe(0);
      expect(browser.backend.overlappingRefreshes, `seed ${seed}`).toBe(0);
      // Liveness: once messages flow again, a tab holding a revoked token recovers on its next
      // 401. Every tab converges within a few rounds.
      browser.hub.drop = () => false;
      if (tabs.some((tab) => !browser.backend.accepts(tab.manager.getAccessToken()))) {
        seedsWithStaleTabs += 1;
      }
      if (browser.backend.calls.refresh > 1) seedsWithExtraRotations += 1;
      for (let round = 0; round < tabs.length + 1; round++) {
        const stale = tabs.filter((tab) => !browser.backend.accepts(tab.manager.getAccessToken()));
        if (stale.length === 0) break;
        for (const tab of stale) {
          void tab.manager.acquireToken(tab.manager.getAccessToken()).catch(() => undefined);
        }
        await browser.sim.run();
      }
      expect(browser.backend.reuseDetections, `seed ${seed}`).toBe(0);
      expect(browser.backend.overlappingRefreshes, `seed ${seed}`).toBe(0);
      for (const tab of tabs) {
        expect(
          browser.backend.accepts(tab.manager.getAccessToken()),
          `seed ${seed} ${tab.id}`,
        ).toBe(true);
      }
    }
    // The schedules are adversarial, not trivially easy.
    expect(seedsWithStaleTabs).toBeGreaterThan(20);
    expect(seedsWithExtraRotations).toBeGreaterThan(20);
  }, 60_000);

  it("100 random schedules with logins: every tab follows the newest login (generations)", async () => {
    let seedsWithReorderedLogins = 0;
    for (let seed = 1; seed <= 100; seed++) {
      const random = seededRandom(1000 + seed);
      const { browser } = signedInBrowser();
      const people = [browser.backend.addUser(2), browser.backend.addUser(3)];
      browser.backend.latency = () => Math.floor(random() * 40);
      // Messages are delayed and reordered (some arrive after the collection window), never lost.
      browser.hub.delay = () => Math.floor(random() * 300);
      const tabs = Array.from({ length: 2 + (seed % 3) }, () => browser.openTab());
      for (const tab of tabs) {
        browser.sim.schedule(Math.floor(random() * 300), () => void tab.manager.connect());
      }
      const logins = 2 + (seed % 2);
      const issuedAt: number[] = [];
      for (let i = 0; i < logins; i++) {
        const tab = tabs[Math.floor(random() * tabs.length)];
        const person = people[Math.floor(random() * people.length)];
        browser.sim.schedule(200 + Math.floor(random() * 1500), () => {
          issuedAt.push(browser.sim.now);
          void tab.signIn(person).catch(() => undefined);
        });
      }
      for (const tab of tabs) {
        browser.sim.schedule(Math.floor(random() * 2000), () => {
          void tab.manager.acquireToken(tab.manager.getAccessToken()).catch(() => undefined);
        });
      }
      await browser.sim.run();
      if (issuedAt.some((at, i) => i > 0 && at - issuedAt[i - 1] < 300)) {
        seedsWithReorderedLogins += 1;
      }
      // Recover tabs whose token was rotated away (their next 401), as API calls would.
      for (let round = 0; round < tabs.length + 1; round++) {
        const stale = tabs.filter((tab) => !browser.backend.accepts(tab.manager.getAccessToken()));
        if (stale.length === 0) break;
        for (const tab of stale) {
          void tab.manager.acquireToken(tab.manager.getAccessToken()).catch(() => undefined);
        }
        await browser.sim.run();
      }
      expect(browser.backend.reuseDetections, `seed ${seed}`).toBe(0);
      expect(browser.backend.overlappingRefreshes, `seed ${seed}`).toBe(0);
      const family = browser.backend.cookieFamily();
      for (const tab of tabs) {
        const token = tab.manager.getAccessToken();
        expect(browser.backend.accepts(token), `seed ${seed} ${tab.id}`).toBe(true);
        expect(browser.backend.familyOf(token), `seed ${seed} ${tab.id} family`).toBe(family);
      }
    }
    expect(seedsWithReorderedLogins).toBeGreaterThan(10);
  }, 60_000);
});
