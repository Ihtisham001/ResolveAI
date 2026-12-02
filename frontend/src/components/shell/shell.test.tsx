import { act, fireEvent, render, screen } from "@testing-library/react";
import { House } from "lucide-react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const navigation = vi.hoisted(() => ({
  replace: vi.fn<(to: string) => void>(),
  pathname: "/app",
  orgSlug: "acme",
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: navigation.replace }),
  usePathname: () => navigation.pathname,
  useParams: () => ({ orgSlug: navigation.orgSlug }),
}));

import type { MeResponse } from "@/lib/api/types";
import { Browser, type FakeUser } from "@/test-support/session-sim";

import { StaffApp } from "./app-shell";
import { isActive, type NavItem, visibleNav } from "./nav";
import { CustomerPortal } from "./portal-shell";
import { RequirePermission } from "./require-permission";

function at(path: string) {
  const url = new URL(path, "http://localhost");
  navigation.pathname = url.pathname;
  window.history.replaceState(null, "", path);
}

function signedIn(profile: Partial<FakeUser> = {}) {
  const browser = new Browser();
  const user = browser.backend.addUser(1, profile);
  browser.backend.login(user);
  return { browser, user };
}

beforeEach(() => {
  navigation.replace.mockReset();
  navigation.orgSlug = "acme";
  at("/app");
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("StaffApp (guard + shell)", () => {
  it("shows loading, then the shell with the signed-in user (one refresh)", async () => {
    const { browser } = signedIn();
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    expect(screen.getByRole("status").textContent).toBe("Loading…");
    await act(() => browser.sim.run());
    expect(screen.getByText("page body")).toBeDefined();
    expect(screen.getByTestId("signed-in-as").textContent).toBe("Test User · Acme");
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Home" }).getAttribute("aria-current")).toBe("page");
    expect(browser.backend.calls.refresh).toBe(1);
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it("agents get the staff app too", async () => {
    const { browser } = signedIn({ role: "agent", permissions: ["tickets.read.all"] });
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    expect(screen.getByText("page body")).toBeDefined();
    expect(screen.getByTestId("signed-in-role").textContent).toBe("agent");
  });

  it("sends signed-out visitors to login with the full path as next", async () => {
    const browser = new Browser();
    const tab = browser.openTab();
    at("/app/somewhere?view=mine");
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    expect(screen.queryByText("page body")).toBeNull();
    expect(navigation.replace).toHaveBeenCalledTimes(1);
    expect(navigation.replace).toHaveBeenCalledWith("/login?next=%2Fapp%2Fsomewhere%3Fview%3Dmine");
  });

  it("sends a customer to their own portal", async () => {
    const { browser } = signedIn({ role: "customer", orgSlug: "beta", permissions: [] });
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    expect(screen.queryByText("page body")).toBeNull();
    expect(navigation.replace).toHaveBeenCalledWith("/portal/beta");
  });

  it("shows a retry when the session cannot be checked", async () => {
    const { browser } = signedIn();
    browser.backend.forceRefreshStatus = 503;
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    expect(screen.queryByText("page body")).toBeNull();
    expect(navigation.replace).not.toHaveBeenCalled();
    browser.backend.forceRefreshStatus = null;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      await browser.sim.run();
    });
    expect(screen.getByText("page body")).toBeDefined();
  });

  it("moves on when another tab logs out", async () => {
    const { browser } = signedIn();
    const tab = browser.openTab();
    const other = browser.openTab();
    other.manager.connect();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    expect(screen.getByText("page body")).toBeDefined();
    await act(async () => {
      const done = other.manager.logout();
      await browser.sim.run();
      await done;
    });
    expect(screen.queryByText("page body")).toBeNull();
    expect(navigation.replace).toHaveBeenCalledWith("/login?next=%2Fapp");
  });

  it("a failed logout is reported and the user stays signed in; a retry signs out", async () => {
    const { browser } = signedIn();
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    browser.backend.forceLogoutStatus = 429;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Log out" }));
      await browser.sim.run();
    });
    expect(screen.getByRole("alert").textContent).toContain("Logout failed");
    expect(screen.getByText("page body")).toBeDefined();
    expect(browser.backend.cookieIsLive()).toBe(true);
    expect(navigation.replace).not.toHaveBeenCalled();

    browser.backend.forceLogoutStatus = null;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Log out" }));
      await browser.sim.run();
    });
    expect(browser.backend.cookieIsLive()).toBe(false);
    expect(navigation.replace).toHaveBeenCalledWith("/login?next=%2Fapp");
  });

  it("the sidebar collapses and expands", async () => {
    const { browser } = signedIn();
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <p>page body</p>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Home" })).toBeDefined();
  });
});

describe("CustomerPortal (guard + shell)", () => {
  beforeEach(() => at("/portal/acme"));

  it("renders the portal for its own customer", async () => {
    const { browser } = signedIn({ role: "customer", permissions: ["tickets.create"] });
    const tab = browser.openTab();
    render(
      <CustomerPortal manager={tab.manager}>
        <p>portal body</p>
      </CustomerPortal>,
    );
    await act(() => browser.sim.run());
    expect(screen.getByText("portal body")).toBeDefined();
    expect(screen.getByRole("link", { name: "My tickets" }).getAttribute("href")).toBe(
      "/portal/acme",
    );
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it("sends signed-out visitors to the portal login", async () => {
    const browser = new Browser();
    const tab = browser.openTab();
    render(
      <CustomerPortal manager={tab.manager}>
        <p>portal body</p>
      </CustomerPortal>,
    );
    await act(() => browser.sim.run());
    expect(navigation.replace).toHaveBeenCalledWith("/portal/acme/login?next=%2Fportal%2Facme");
  });

  it("sends staff to /app and other organisations' customers to their portal", async () => {
    const staff = signedIn();
    const staffTab = staff.browser.openTab();
    const first = render(
      <CustomerPortal manager={staffTab.manager}>
        <p>portal body</p>
      </CustomerPortal>,
    );
    await act(() => staff.browser.sim.run());
    expect(navigation.replace).toHaveBeenLastCalledWith("/app");
    first.unmount();

    const other = signedIn({ role: "customer", orgSlug: "beta", permissions: [] });
    const otherTab = other.browser.openTab();
    render(
      <CustomerPortal manager={otherTab.manager}>
        <p>portal body</p>
      </CustomerPortal>,
    );
    await act(() => other.browser.sim.run());
    expect(navigation.replace).toHaveBeenLastCalledWith("/portal/beta");
    expect(screen.queryByText("portal body")).toBeNull();
  });
});

describe("RequirePermission", () => {
  async function renderWith(permissions: string[]) {
    const { browser } = signedIn({ permissions });
    const tab = browser.openTab();
    render(
      <StaffApp manager={tab.manager}>
        <RequirePermission permissions={["kb.manage"]}>
          <p>secret page</p>
        </RequirePermission>
      </StaffApp>,
    );
    await act(() => browser.sim.run());
  }

  it("shows the page with the permission", async () => {
    await renderWith(["kb.manage"]);
    expect(screen.getByText("secret page")).toBeDefined();
  });

  it("shows no access without it", async () => {
    await renderWith(["kb.read"]);
    expect(screen.queryByText("secret page")).toBeNull();
    expect(screen.getByRole("heading", { name: "No access" })).toBeDefined();
  });
});

describe("nav", () => {
  const who = (permissions: string[]): MeResponse => ({
    user: { id: "u", email: "e", full_name: "n", role: "agent" },
    organization: { id: "o", slug: "acme", name: "Acme" },
    permissions,
    session_id: "s",
  });
  const items: NavItem[] = [
    { href: "/app", label: "Home", icon: House },
    { href: "/app/kb", label: "KB", icon: House, permissions: ["kb.read"] },
  ];

  it("shows only items whose permissions the user holds", () => {
    expect(visibleNav(items, who([])).map((item) => item.label)).toEqual(["Home"]);
    expect(visibleNav(items, who(["kb.read"])).map((item) => item.label)).toEqual(["Home", "KB"]);
  });

  it("marks the current page", () => {
    expect(isActive(items[0], "/app")).toBe(true);
    expect(isActive(items[0], "/app/kb")).toBe(false);
    expect(isActive(items[1], "/app/kb/3")).toBe(true);
    expect(isActive(items[1], "/app/kbx")).toBe(false);
  });
});
