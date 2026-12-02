/**
 * Safe post-login redirects (P2-T7.4): `?next=` is attacker-controllable, so it may only name a
 * same-origin page under an allowed area. Anything else falls back to the default destination,
 * which prevents open redirects (`//evil.example`, `https://...`, `/\evil`, encoded tricks).
 */

const MAX_LENGTH = 2048;
const BASE = "https://resolveai.invalid";

/** True if `pathname` is `prefix` itself or below it (`/app` allows `/app` and `/app/inbox`). */
function under(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

/**
 * `value` if it is a safe same-origin path below one of `allowedPrefixes`, else `fallback`.
 * Prefixes are exact path prefixes such as `/app` or `/portal/acme`. The result keeps the query
 * but drops any fragment.
 */
export function safeNextPath(
  value: string | null | undefined,
  allowedPrefixes: readonly string[],
  fallback: string,
): string {
  if (typeof value !== "string" || value.length === 0 || value.length > MAX_LENGTH) return fallback;
  const pathPart = value.split(/[?#]/, 1)[0];
  if (
    !value.startsWith("/") ||
    value.startsWith("//") ||
    /[\\\u0000-\u001f\u007f]/.test(value) ||
    /%(2e|2f|5c|00)/i.test(pathPart)
  ) {
    return fallback;
  }
  let url: URL;
  try {
    url = new URL(value, BASE);
  } catch {
    return fallback;
  }
  if (url.origin !== BASE) return fallback;
  if (!allowedPrefixes.some((prefix) => under(url.pathname, prefix))) return fallback;
  return `${url.pathname}${url.search}`;
}
