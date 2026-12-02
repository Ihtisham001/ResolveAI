import { act, render, screen } from "@testing-library/react";
import { StrictMode, useEffect } from "react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MeResponse } from "@/lib/api/types";
import { Browser, ORIGIN } from "@/test-support/session-sim";

import { createSessionClient } from "./session-client";

import { SessionProvider, useSession } from "./session-provider";

function Status() {
  const session = useSession();
  // One string, so server rendering emits no text-node separators.
  return <p>{`${session.status}:${session.me?.user.email ?? "-"}`}</p>;
}

function signedInBrowser() {
  const browser = new Browser();
  browser.backend.login(browser.backend.addUser(1));
  return browser;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SessionProvider", () => {
  it("restores the session and re-renders on change", async () => {
    const browser = signedInBrowser();
    const tab = browser.openTab();
    render(
      <SessionProvider manager={tab.manager}>
        <Status />
      </SessionProvider>,
    );
    expect(screen.getByText("unknown:-")).toBeDefined();
    await act(() => browser.sim.run());
    expect(screen.getByText("signedIn:user1@example.test")).toBeDefined();
    await act(async () => {
      void tab.manager.logout();
      await browser.sim.run();
    });
    expect(screen.getByText("signedOut:-")).toBeDefined();
  });

  it("restores only once under StrictMode's double mount", async () => {
    const browser = signedInBrowser();
    const tab = browser.openTab();
    render(
      <StrictMode>
        <SessionProvider manager={tab.manager}>
          <Status />
        </SessionProvider>
      </StrictMode>,
    );
    await act(() => browser.sim.run());
    expect(browser.backend.calls.refresh).toBe(1);
    expect(screen.getByText("signedIn:user1@example.test")).toBeDefined();
  });

  it("a child's mount effect may call the API before the provider connects (M-a)", async () => {
    const browser = signedInBrowser();
    const tab = browser.openTab();
    const api = createSessionClient(tab.manager, {
      fetch: browser.backend.fetchFor(tab.id),
      origin: ORIGIN,
    });
    const results: unknown[] = [];
    function Child() {
      // React runs this effect before SessionProvider's (the parent's) connect() effect.
      useEffect(() => {
        api<MeResponse>("/auth/me").then(
          (me) => results.push(me.user.email),
          (error: unknown) => results.push(error),
        );
      }, []);
      return null;
    }
    render(
      <SessionProvider manager={tab.manager}>
        <Child />
      </SessionProvider>,
    );
    await act(() => browser.sim.run());
    expect(results).toEqual(["user1@example.test"]);
    expect(browser.backend.calls.refresh).toBe(1);
  });

  it("stops listening to other tabs when unmounted", async () => {
    const browser = signedInBrowser();
    const tab = browser.openTab();
    const other = browser.openTab();
    other.manager.connect();
    const view = render(
      <SessionProvider manager={tab.manager}>
        <Status />
      </SessionProvider>,
    );
    await act(() => browser.sim.run());
    view.unmount();
    await act(async () => {
      void other.manager.logout();
      await browser.sim.run();
    });
    // The unmounted tab no longer received signed-out.
    expect(tab.manager.getState().status).toBe("signedIn");
  });

  it("renders 'unknown' on the server and makes no request", () => {
    const browser = signedInBrowser();
    const tab = browser.openTab();
    const html = renderToString(
      <SessionProvider manager={tab.manager}>
        <Status />
      </SessionProvider>,
    );
    expect(html).toContain("unknown:-");
    expect(browser.backend.calls.refresh + browser.backend.calls.me).toBe(0);
  });

  it("useSession outside the provider is a programming error", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(() => render(<Status />)).toThrow(/SessionProvider/);
  });
});

describe("tokens never touch browser storage", () => {
  it("writes nothing to localStorage, sessionStorage, cookies or IndexedDB", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const cookie = vi.spyOn(document, "cookie", "set");
    const indexedDbOpen = vi.fn();
    vi.stubGlobal("indexedDB", { open: indexedDbOpen });
    const snapshot = () => ({
      local: JSON.stringify({ ...window.localStorage }),
      session: JSON.stringify({ ...window.sessionStorage }),
      cookie: document.cookie,
    });
    const before = snapshot();
    const browser = signedInBrowser();
    const second = browser.backend.addUser(2);
    const tabs = [browser.openTab(), browser.openTab(), browser.openTab()];
    for (const tab of tabs) tab.manager.connect();
    await browser.sim.run();
    void tabs[0].manager.acquireToken(tabs[0].manager.getAccessToken()); // rotation
    await browser.sim.run();
    void tabs[2].signIn(second); // identity change
    await browser.sim.run();
    void tabs[1].manager.logout();
    await browser.sim.run();
    expect(setItem).not.toHaveBeenCalled();
    expect(cookie).not.toHaveBeenCalled();
    expect(indexedDbOpen).not.toHaveBeenCalled();
    // Contents too, in case something assigned properties directly.
    expect(snapshot()).toEqual(before);
    vi.unstubAllGlobals();
  });
});
