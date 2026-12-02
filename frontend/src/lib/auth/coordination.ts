/**
 * Cross-tab coordination for the session (P2-T7.4; docs/SECURITY_DESIGN.md §2.4).
 *
 * - Web Locks (`navigator.locks`) serialise every refresh-token rotation in the browser. This is
 *   what prevents refresh-token reuse: the next lock holder always sends the newest cookie.
 * - BroadcastChannel shares access tokens between tabs (in memory, same origin only), so tabs do
 *   not rotate needlessly and never depend on having caught one particular message.
 *
 * Both are required. Without either, the session layer runs in fallback mode and never refreshes.
 * Every message received is shape-checked; anything else is ignored.
 */

export const LOCK_NAME = "resolveai-refresh";
export const CHANNEL_NAME = "resolveai-session";
const MAX_TOKEN_LENGTH = 4096;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const NONCE = /^[A-Za-z0-9_-]{8,64}$/;

/**
 * Messages between tabs. `generation` is the sign-in generation: every sign-in (a new session
 * family) gets the next number, learned from the other tabs under the lock. Tabs ignore messages
 * from an older generation, so a late message about a previous login or session can never undo a
 * newer one. Rotations keep the generation of their family.
 */
export type SessionMessage =
  | { type: "token-request"; nonce: string }
  /** Reply to a request: this tab's usable token (or null) and the newest generation it knows. */
  | { type: "token-response"; nonce: string; accessToken: string | null; generation: number }
  | {
      type: "token-issued";
      accessToken: string;
      userId: string;
      organizationId: string;
      generation: number;
    }
  /**
   * The session of `generation` ended (logout, or the server refused a token). A tab holding
   * `accessToken` signs out at once; every other tab of that generation re-checks its own token.
   */
  | { type: "signed-out"; accessToken: string | null; generation: number };

export interface LockManagerLike {
  /** Run `callback` while holding the exclusive lock `name`; resolves with its result. */
  request<T>(name: string, callback: () => Promise<T>): Promise<T>;
}

export interface ChannelLike {
  postMessage(message: SessionMessage): void;
  addEventListener(type: "message", listener: (event: { data: unknown }) => void): void;
  close(): void;
}

export interface Coordination {
  locks: LockManagerLike;
  openChannel(): ChannelLike;
}

/** A compact JWT: three base64url parts, bounded length. Ordering is never derived from it. */
export function looksLikeJwt(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length <= MAX_TOKEN_LENGTH &&
    /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(value)
  );
}

/**
 * Upper bound of a sign-in generation (generations are sign-in times in milliseconds; 2^52 is far
 * beyond any real clock and keeps `generation + 1` an exact integer).
 */
export const MAX_GENERATION = 2 ** 52;

function isGeneration(value: unknown): value is number {
  return (
    typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= MAX_GENERATION
  );
}

/** The message, if `data` is a well-formed session message; otherwise null. */
export function parseMessage(data: unknown): SessionMessage | null {
  if (typeof data !== "object" || data === null) return null;
  const message = data as Record<string, unknown>;
  const validNonce = typeof message.nonce === "string" && NONCE.test(message.nonce);
  const optionalToken = message.accessToken === null || looksLikeJwt(message.accessToken);
  switch (message.type) {
    case "token-request":
      return validNonce ? { type: "token-request", nonce: message.nonce as string } : null;
    case "token-response":
      return validNonce && optionalToken && isGeneration(message.generation)
        ? {
            type: "token-response",
            nonce: message.nonce as string,
            accessToken: message.accessToken as string | null,
            generation: message.generation,
          }
        : null;
    case "token-issued":
      return looksLikeJwt(message.accessToken) &&
        typeof message.userId === "string" &&
        UUID.test(message.userId) &&
        typeof message.organizationId === "string" &&
        UUID.test(message.organizationId) &&
        isGeneration(message.generation)
        ? {
            type: "token-issued",
            accessToken: message.accessToken,
            userId: message.userId,
            organizationId: message.organizationId,
            generation: message.generation,
          }
        : null;
    case "signed-out":
      return optionalToken && isGeneration(message.generation)
        ? {
            type: "signed-out",
            accessToken: message.accessToken as string | null,
            generation: message.generation,
          }
        : null;
    default:
      return null;
  }
}

export interface BrowserEnvironment {
  isSecureContext?: boolean;
  navigator?: { locks?: { request?: unknown } };
  BroadcastChannel?: new (name: string) => unknown;
}

/**
 * Real browser coordination, or null when it is not fully available: a non-secure context, no
 * Web Locks, or no BroadcastChannel (null means fallback mode). Opening the channel can still fail
 * later; the session manager treats that as fallback too.
 */
export function detectCoordination(
  env: BrowserEnvironment = globalThis as BrowserEnvironment,
): Coordination | null {
  const locks = env.navigator?.locks as
    | { request(name: string, options: object, callback: () => Promise<unknown>): Promise<unknown> }
    | undefined;
  const Channel = env.BroadcastChannel;
  if (env.isSecureContext !== true || typeof locks?.request !== "function" || !Channel) {
    return null;
  }
  return {
    locks: {
      request: <T>(name: string, callback: () => Promise<T>) =>
        locks.request(name, { mode: "exclusive" }, callback) as Promise<T>,
    },
    openChannel: () => new Channel(CHANNEL_NAME) as ChannelLike,
  };
}
