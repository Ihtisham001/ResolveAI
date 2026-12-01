import { describe, expect, it } from "vitest";

import {
  THEME_INIT_SCRIPT,
  THEME_STORAGE_KEY,
  applyTheme,
  currentTheme,
  resolveTheme,
  saveTheme,
  type ThemeTarget,
} from "./theme";

function fakeRoot(initial: string[] = []): ThemeTarget & { classes: Set<string> } {
  const classes = new Set(initial);
  return {
    classes,
    classList: {
      toggle(token, force) {
        if (force) classes.add(token);
        else classes.delete(token);
        return force;
      },
      contains: (token) => classes.has(token),
    },
    style: { colorScheme: "" },
  };
}

interface ScriptEnv {
  stored?: string | null;
  storageThrows?: boolean;
  prefersDark?: boolean;
  matchMediaThrows?: boolean;
}

/** Execute the real inline script against a fake browser and return the resulting <html>. */
function runInitScript(env: ScriptEnv) {
  const root = fakeRoot();
  const localStorage = {
    getItem(key: string) {
      if (env.storageThrows) throw new Error("SecurityError");
      return key === THEME_STORAGE_KEY ? (env.stored ?? null) : null;
    },
  };
  const window = {
    matchMedia(query: string) {
      if (env.matchMediaThrows) throw new Error("unsupported");
      return { matches: query === "(prefers-color-scheme: dark)" && Boolean(env.prefersDark) };
    },
  };
  const document = { documentElement: root };
  new Function("window", "localStorage", "document", THEME_INIT_SCRIPT)(
    window,
    localStorage,
    document,
  );
  return root;
}

describe("resolveTheme", () => {
  it("prefers a saved choice over the OS setting", () => {
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });

  it("follows the OS when nothing valid is saved", () => {
    expect(resolveTheme(null, true)).toBe("dark");
    expect(resolveTheme(null, false)).toBe("light");
    expect(resolveTheme("purple", true)).toBe("dark");
  });
});

describe("THEME_INIT_SCRIPT", () => {
  it.each([
    [null, false],
    [null, true],
    ["light", true],
    ["dark", false],
    ["garbage", true],
    ["garbage", false],
  ])("agrees with resolveTheme (stored=%s, prefersDark=%s)", (stored, prefersDark) => {
    const root = runInitScript({ stored, prefersDark });
    const expected = resolveTheme(stored, prefersDark);
    expect(currentTheme(root)).toBe(expected);
    expect(root.style.colorScheme).toBe(expected);
  });

  it("falls back to the OS setting when storage is blocked", () => {
    expect(currentTheme(runInitScript({ storageThrows: true, prefersDark: true }))).toBe("dark");
  });

  it("never throws, leaving the default light theme, if the browser API fails", () => {
    const root = runInitScript({ matchMediaThrows: true });
    expect(currentTheme(root)).toBe("light");
  });
});

describe("applyTheme / saveTheme", () => {
  it("switches the dark class and colour scheme both ways", () => {
    const root = fakeRoot();
    applyTheme(root, "dark");
    expect(root.classes.has("dark")).toBe(true);
    expect(root.style.colorScheme).toBe("dark");
    applyTheme(root, "light");
    expect(root.classes.has("dark")).toBe(false);
    expect(root.style.colorScheme).toBe("light");
  });

  it("saves the choice under the shared key", () => {
    const saved = new Map<string, string>();
    saveTheme({ setItem: (k, v) => void saved.set(k, v) }, "dark");
    expect(saved.get(THEME_STORAGE_KEY)).toBe("dark");
  });

  it("ignores storage failures", () => {
    const blocked = {
      setItem() {
        throw new Error("QuotaExceededError");
      },
    };
    expect(() => saveTheme(blocked, "dark")).not.toThrow();
    expect(() => saveTheme(undefined, "dark")).not.toThrow();
  });
});
