"use client";

import { Moon, Sun } from "lucide-react";

import { Button } from "@/components/ui/button";
import { applyTheme, currentTheme, saveTheme } from "@/lib/theme";

/**
 * Switches between light and dark. It reads the current theme from <html> at click time and
 * shows the right icon with CSS (`dark:`), so the server and client render identical markup.
 */
export function ThemeToggle() {
  function toggle() {
    const root = document.documentElement;
    const next = currentTheme(root) === "dark" ? "light" : "dark";
    applyTheme(root, next);
    saveTheme(window.localStorage, next);
  }

  return (
    <Button variant="ghost" size="icon" onClick={toggle} aria-label="Toggle dark mode">
      <Sun aria-hidden="true" className="dark:hidden" />
      <Moon aria-hidden="true" className="hidden dark:block" />
    </Button>
  );
}
