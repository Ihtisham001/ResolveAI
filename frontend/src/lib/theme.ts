/**
 * Light/dark theme without a flash of the wrong theme.
 *
 * Follows the inline-script approach in the Next.js guide "Preventing flash before hydration"
 * (node_modules/next/dist/docs/01-app/02-guides/preventing-flash-before-hydration.md):
 * a tiny script in <head> applies the saved theme (or the OS preference) to <html> before the
 * first paint. The toggle then only flips a class, so React state never has to match the DOM.
 *
 * Styling uses shadcn/ui's convention: the `dark` class on <html> (see globals.css).
 */

export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "resolveai-theme";

export function isTheme(value: unknown): value is Theme {
  return value === "light" || value === "dark";
}

/** A saved choice wins; otherwise follow the operating system. */
export function resolveTheme(stored: string | null, prefersDark: boolean): Theme {
  if (isTheme(stored)) return stored;
  return prefersDark ? "dark" : "light";
}

/**
 * Runs before first paint. Kept as a literal string (not derived from `resolveTheme`) so it is
 * independent of how the bundler transforms functions; tests execute it to prove both agree.
 * Any failure (e.g. storage blocked) leaves the default light theme, never an error.
 */
export const THEME_INIT_SCRIPT = `(function(){try{var t=null;try{t=localStorage.getItem(${JSON.stringify(
  THEME_STORAGE_KEY,
)})}catch(e){}if(t!=="light"&&t!=="dark"){t=window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"}var r=document.documentElement;r.classList.toggle("dark",t==="dark");r.style.colorScheme=t}catch(e){}})()`;

export interface ThemeTarget {
  classList: { toggle(token: string, force: boolean): boolean; contains(token: string): boolean };
  style: { colorScheme: string };
}

export function currentTheme(root: ThemeTarget): Theme {
  return root.classList.contains("dark") ? "dark" : "light";
}

export function applyTheme(root: ThemeTarget, theme: Theme): void {
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
}

/** Saving is best effort: the theme still applies for this page if storage is unavailable. */
export function saveTheme(storage: Pick<Storage, "setItem"> | undefined, theme: Theme): void {
  try {
    storage?.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Private mode or blocked storage: keep the in-page change only.
  }
}
