import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { THEME_STORAGE_KEY } from "@/lib/theme";

import { ThemeToggle } from "./theme-toggle";

// jsdom component test: proves the React Testing Library setup (P2-T7.1) against an existing
// component. The theme logic itself is unit-tested in src/lib/theme.test.ts.
describe("ThemeToggle", () => {
  afterEach(() => {
    document.documentElement.className = "";
    document.documentElement.style.colorScheme = "";
    window.localStorage.clear();
  });

  it("renders an accessible button", () => {
    render(<ThemeToggle />);
    expect(screen.getByRole("button", { name: "Toggle dark mode" })).toBeDefined();
  });

  it("switches between light and dark and remembers the choice", () => {
    render(<ThemeToggle />);
    const button = screen.getByRole("button", { name: "Toggle dark mode" });
    const root = document.documentElement;

    fireEvent.click(button);
    expect(root.classList.contains("dark")).toBe(true);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");

    fireEvent.click(button);
    expect(root.classList.contains("dark")).toBe(false);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });
});
