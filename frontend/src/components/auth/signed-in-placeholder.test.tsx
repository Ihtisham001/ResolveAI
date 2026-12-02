import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useParams: () => ({ orgSlug: "acme" }) }));

import { Browser } from "@/test-support/session-sim";

import { SignedInPlaceholder } from "./signed-in-placeholder";

function signedInBrowser() {
  const browser = new Browser();
  const user = browser.backend.addUser(1);
  browser.backend.login(user);
  return { browser, user };
}

describe("SignedInPlaceholder (mounts the session)", () => {
  it("restores the session with one refresh and shows who is signed in", async () => {
    const { browser } = signedInBrowser();
    const tab = browser.openTab();
    render(<SignedInPlaceholder loginHref="/login" manager={tab.manager} />);
    expect(screen.getByText("Loading…")).toBeDefined();
    await act(() => browser.sim.run());
    expect(screen.getByTestId("signed-in-as").textContent).toBe("Test User · Acme");
    expect(browser.backend.calls.refresh).toBe(1);
  });

  it("offers the login link when there is no session", async () => {
    const browser = new Browser();
    const tab = browser.openTab();
    render(<SignedInPlaceholder loginHref="/portal/acme/login" manager={tab.manager} />);
    await act(() => browser.sim.run());
    expect(screen.getByRole("link", { name: "Log in" }).getAttribute("href")).toBe(
      "/portal/acme/login",
    );
  });

  it("a failed logout is reported and the session stays signed in", async () => {
    const { browser } = signedInBrowser();
    const tab = browser.openTab();
    render(<SignedInPlaceholder loginHref="/login" manager={tab.manager} />);
    await act(() => browser.sim.run());
    browser.backend.forceLogoutStatus = 429;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Log out" }));
      await browser.sim.run();
    });
    expect(screen.getByRole("alert").textContent).toContain("Logout failed");
    expect(screen.getByTestId("signed-in-as")).toBeDefined();
    expect(browser.backend.cookieIsLive()).toBe(true);

    browser.backend.forceLogoutStatus = null;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Log out" }));
      await browser.sim.run();
    });
    expect(screen.getByRole("heading", { name: "You are signed out" })).toBeDefined();
    expect(browser.backend.cookieIsLive()).toBe(false);
  });
});
