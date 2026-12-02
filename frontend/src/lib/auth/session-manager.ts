/**
 * Browser session (P2-T7.4; protocol in docs/SECURITY_DESIGN.md §2.4).
 *
 * - The access token lives in memory only (this object and same-origin BroadcastChannel
 *   messages); nothing is written to localStorage, sessionStorage, IndexedDB or cookies.
 * - Safety: every request that changes the refresh cookie (refresh, sign-in through
 *   `signInWith`, logout) runs while holding one exclusive Web Lock and waits for the full
 *   response, so the cookie never changes under another tab's request and refresh-token reuse
 *   cannot be triggered by this client.
 * - Liveness: before refreshing, the lock holder asks the other tabs for their tokens and checks
 *   each with `GET /auth/me` (not rate-limited). Only if none is valid does it refresh. Tokens are
 *   never ordered by their contents; a token the server refused is not adopted again.
 * - Sign-in generations: each sign-in (a new session family) gets a generation: its sign-in time
 *   in milliseconds, and at least one more than the newest generation learned from the other tabs
 *   under the lock. Messages carry it, and tabs ignore messages from an older generation, so a late
 *   message about a previous login or session cannot undo a newer one. Using the time means a tab
 *   that did not answer (closed channel, frozen, slow) cannot make a later login look older.
 * - Logout only reports success after the server confirmed it (it can be rate-limited); a failure
 *   keeps the session and is reported, so the UI never shows "signed out" for a live session.
 * - Fallback: without Web Locks or BroadcastChannel (or if either fails at runtime) the session
 *   never calls `/auth/refresh`: no restore on reload, sign in again after a 401.
 * - The lock is not re-entrant. Concurrent calls from the same tab simply wait their turn (or share
 *   the token acquisition already running). The one place that could call back into the lock is
 *   the request passed to `signInWith`: while it runs, `acquireToken`, `signInWith` and `logout`
 *   fail at once with `SessionLockReentryError` instead of waiting forever. Sign-in requests
 *   therefore use the plain API client (`createApiClient`), not `createSessionClient`.
 */

import { ApiError, createApiClient } from "@/lib/api/client";
import type { MeResponse, TokenResponse } from "@/lib/api/types";

import {
  type ChannelLike,
  type Coordination,
  detectCoordination,
  LOCK_NAME,
  MAX_GENERATION,
  parseMessage,
  type SessionMessage,
} from "./coordination";

export type SessionStatus = "unknown" | "signedIn" | "signedOut" | "error";
export type SessionMode = "coordinated" | "fallback";

export interface SessionState {
  status: SessionStatus;
  mode: SessionMode;
  me: MeResponse | null;
  /** The last failure (rate limit, server or network error, failed logout). Cleared on success. */
  error: ApiError | null;
}

/** Another tab signed this browser in as a different user or organisation (D-7.4-2). */
export interface IdentityChange {
  previous: MeResponse;
  current: MeResponse;
}

export interface SessionManagerOptions {
  /** Defaults to the browser's; null forces fallback mode. */
  coordination?: Coordination | null;
  fetch?: typeof fetch;
  origin?: string;
  /** How long the lock holder collects other tabs' tokens. */
  collectWindowMs?: number;
  sleep?: (ms: number) => Promise<void>;
  newNonce?: () => string;
  /** Wall-clock milliseconds (sign-in generations). Defaults to Date.now. */
  now?: () => number;
  /**
   * Calls `callback` when the page resumes after it may have missed messages (restored from the
   * back/forward cache, or unfrozen); returns an unsubscribe function. Defaults to the browser's
   * `pageshow` (persisted) and `resume` events.
   */
  onResume?: (callback: () => void) => () => void;
}

/**
 * Called while this tab's `signInWith` request runs under the session lock: from inside that
 * request it would wait forever, so it fails at once.
 */
export class SessionLockReentryError extends Error {
  constructor() {
    super(
      "a signInWith request is running under the session lock: it must not call acquireToken, " +
        "signInWith or logout (use createApiClient there), and this tab cannot start another " +
        "sign-in or logout until it has finished",
    );
    this.name = "SessionLockReentryError";
  }
}

const DEFAULT_WINDOW_MS = 200;
/** Refused tokens remembered per tab (oldest forgotten first; a forgotten one fails /me again). */
export const MAX_REJECTED_TOKENS = 64;

interface Candidate {
  token: string;
  generation: number;
}

function defaultNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function defaultOnResume(callback: () => void): () => void {
  if (typeof window === "undefined" || typeof document === "undefined") return () => {};
  const onPageShow = (event: PageTransitionEvent) => {
    if (event.persisted) callback(); // restored from the back/forward cache
  };
  const onResume = () => callback(); // unfrozen (Page Lifecycle API)
  window.addEventListener("pageshow", onPageShow);
  document.addEventListener("resume", onResume);
  return () => {
    window.removeEventListener("pageshow", onPageShow);
    document.removeEventListener("resume", onResume);
  };
}

function isUnauthorized(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 401;
}

/** The lock itself is unusable here (not a failure of the work done under it). */
function isLockUnavailable(error: unknown): boolean {
  return (
    error instanceof Error &&
    !(error instanceof ApiError) &&
    (error.name === "NotSupportedError" || error.name === "SecurityError")
  );
}

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError(
    {
      kind: "network",
      status: null,
      code: null,
      title: "The session could not be checked",
      detail: null,
      requestId: null,
      retryAfterSeconds: null,
      fieldErrors: [],
    },
    { cause: error },
  );
}

function sameIdentity(a: MeResponse, b: { userId: string; organizationId: string }): boolean {
  return a.user.id === b.userId && a.organization.id === b.organizationId;
}

export class SessionManager {
  private state: SessionState;
  private token: string | null = null;
  /** Newest sign-in generation this tab knows (see the module comment). */
  private generation = 0;
  /**
   * Generation of the token this tab holds. It can be older than `generation` (e.g. the tab missed
   * a newer login and then learned its generation from a failed sign-in or logout), so replies
   * offer the token with this one, never with `generation`.
   */
  private tokenGeneration = 0;
  /** Changes whenever the token changes or the tab signs out (guards late async results). */
  private epoch = 0;
  private readonly rejected = new Set<string>();
  private inflight: Promise<string | null> | null = null;
  private readonly collectors = new Map<string, Candidate[]>();
  private readonly listeners = new Set<() => void>();
  private readonly identityListeners = new Set<(change: IdentityChange) => void>();
  private readonly coordination: Coordination | null;
  private channel: ChannelLike | null = null;
  private connections = 0;
  private started: Promise<void> | null = null;
  private disconnectedSinceStart = false;
  private stopResumeListener: (() => void) | null = null;
  /** This tab's signInWith request is running (under the lock). */
  private inSignInRequest = false;
  private disposed = false;
  private readonly options: SessionManagerOptions;

  constructor(options: SessionManagerOptions = {}) {
    this.options = options;
    this.coordination =
      options.coordination === undefined ? detectCoordination() : options.coordination;
    this.state = {
      status: "unknown",
      mode: this.coordination ? "coordinated" : "fallback",
      me: null,
      error: null,
    };
  }

  // ------------------------------------------------------------------ observable state

  getState = (): SessionState => this.state;

  getAccessToken = (): string | null => this.usableToken();

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  onIdentityChange(listener: (change: IdentityChange) => void): () => void {
    this.identityListeners.add(listener);
    return () => {
      this.identityListeners.delete(listener);
    };
  }

  /** How many refused tokens this tab remembers (bounded by MAX_REJECTED_TOKENS). */
  get rejectedTokenCount(): number {
    return this.rejected.size;
  }

  private setState(patch: Partial<SessionState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of [...this.listeners]) listener();
  }

  private usableToken(): string | null {
    return this.token && !this.rejected.has(this.token) ? this.token : null;
  }

  private setToken(token: string | null, generation = this.tokenGeneration): void {
    if (token !== this.token) {
      this.token = token;
      this.tokenGeneration = generation;
      this.epoch += 1;
    }
  }

  private reject(token: string): void {
    this.rejected.delete(token);
    this.rejected.add(token);
    while (this.rejected.size > MAX_REJECTED_TOKENS) {
      this.rejected.delete(this.rejected.values().next().value as string);
    }
  }

  // ------------------------------------------------------------------ lifecycle

  /**
   * Listen to other tabs and restore the session (once per manager). Reference counted, so
   * React's development double-mount (connect, disconnect, connect) is harmless. After a real
   * disconnect, reconnecting re-checks the session, because messages were missed meanwhile.
   */
  connect(): () => void {
    this.connections += 1;
    if (this.connections === 1) {
      this.openChannel();
      this.stopResumeListener = (this.options.onResume ?? defaultOnResume)(() => this.resumed());
      if (!this.started) {
        this.started = this.restore();
      } else if (this.disconnectedSinceStart) {
        this.disconnectedSinceStart = false;
        this.queueRecheck();
      }
    }
    let connected = true;
    return () => {
      if (!connected) return;
      connected = false;
      this.connections -= 1;
      if (this.connections === 0) {
        this.disconnectedSinceStart = true;
        this.stopResumeListener?.();
        this.stopResumeListener = null;
        this.closeChannel();
      }
    };
  }

  /**
   * Resolves when the current restore or re-check has finished. If the session has not been
   * restored yet (e.g. a child component's effect ran before the provider's `connect()`), this
   * starts the restore; `connect()` then reuses it.
   */
  ready(): Promise<void> {
    if (!this.started) this.started = this.restore();
    return this.started;
  }

  /** Try again after a transient failure (e.g. the user pressed "Retry"). */
  retry(): Promise<void> {
    this.started = this.restore();
    return this.started;
  }

  /** The tab is closing: no further network calls, messages or state changes. */
  dispose(): void {
    this.disposed = true;
    this.stopResumeListener?.();
    this.stopResumeListener = null;
    this.closeChannel();
    this.listeners.clear();
    this.identityListeners.clear();
  }

  /** The page may have missed messages while it was in the back/forward cache or frozen. */
  private resumed(): void {
    if (!this.disposed && this.started) this.queueRecheck();
  }

  private queueRecheck(): void {
    const previous = this.started ?? Promise.resolve();
    this.started = previous.then(() => this.recheck());
  }

  private async restore(): Promise<void> {
    if (this.state.mode === "fallback") {
      if (!this.usableToken()) this.signOutLocally();
      return;
    }
    try {
      const token = await this.acquireToken();
      if (token && !this.state.me) await this.loadMe(token);
    } catch (error) {
      // Refused: no session. Otherwise transient: already in state.error.
      if (isUnauthorized(error) && !this.usableToken()) this.signOutLocally();
    }
  }

  /**
   * After missed messages: is the token we hold still accepted? Without a token, take over a
   * session another tab may have started meanwhile (without refreshing: a signed-out visitor
   * must not cost a rate-limited refresh on every remount).
   */
  private async recheck(): Promise<void> {
    const token = this.usableToken();
    if (!token) {
      if (this.state.mode === "coordinated") {
        try {
          await this.underRefreshLock(() => this.underLock({ refresh: false }), false);
        } catch {
          // Transient: already in state.error.
        }
      }
      return;
    }
    try {
      await this.loadMe(token);
    } catch (error) {
      if (!isUnauthorized(error)) return; // transient: state.error is set
      try {
        await this.acquireToken(token);
      } catch {
        // Transient: already in state.error.
      }
    }
  }

  /**
   * Load `/me` for `token` and sign in with it, unless the session moved on meanwhile (a late
   * answer must not overwrite a newer token or undo a sign-out). `reportErrors: false` is for
   * background checks triggered by other tabs, which must not flag the current session.
   */
  private async loadMe(
    token: string,
    reportErrors = true,
    generation = this.tokenGeneration,
  ): Promise<void> {
    const epoch = this.epoch;
    let me: MeResponse;
    try {
      me = await this.fetchMe(token);
    } catch (error) {
      if (isUnauthorized(error)) this.reject(token);
      else if (reportErrors && this.epoch === epoch) this.setState({ error: asApiError(error) });
      throw error;
    }
    if (this.epoch === epoch && !this.rejected.has(token) && !this.disposed) {
      this.signIn(token, me, generation);
    }
  }

  // ------------------------------------------------------------------ the lock

  /**
   * Run `work` while holding the session lock (coordinated mode), or directly in fallback mode.
   * If the lock is unusable at runtime (rejected before `work` started), the tab switches to
   * fallback mode and, if `allowFallback`, runs `work` directly. Once `work` has started, its
   * errors are passed on as they are: it never runs a second time.
   */
  private async underRefreshLock<T>(
    work: () => Promise<T>,
    allowFallback: boolean,
  ): Promise<{ ran: true; value: T } | { ran: false }> {
    if (this.state.mode === "fallback" || !this.coordination) {
      return allowFallback ? { ran: true, value: await work() } : { ran: false };
    }
    const temporary = this.connections === 0 && !this.channel;
    if (temporary) this.openChannel(); // take part in the protocol even while disconnected
    let started = false;
    try {
      const value = await this.coordination.locks.request(LOCK_NAME, async () => {
        started = true;
        return work();
      });
      return { ran: true, value };
    } catch (error) {
      if (started || !isLockUnavailable(error)) throw error;
      this.enterFallback();
      return allowFallback ? { ran: true, value: await work() } : { ran: false };
    } finally {
      if (temporary && this.connections === 0) this.closeChannel();
    }
  }

  // ------------------------------------------------------------------ tokens

  /**
   * A valid access token, or null when signed out. `failedToken` is a token the server just
   * refused (it is not adopted again). Throws the ApiError of a transient failure (rate limit,
   * server or network error); the session is kept and state.error is set. Throws
   * SessionLockReentryError while this tab's signInWith request runs. Concurrent callers share one
   * attempt; a call made while the tab's own refresh, sign-in or logout holds the lock waits.
   */
  acquireToken(failedToken?: string | null): Promise<string | null> {
    if (failedToken) this.reject(failedToken);
    const usable = this.usableToken();
    if (usable) return Promise.resolve(usable);
    if (this.inSignInRequest) return Promise.reject(new SessionLockReentryError());
    if (this.inflight) return this.inflight;
    const attempt = this.acquireOnce().finally(() => {
      this.inflight = null;
    });
    this.inflight = attempt;
    return attempt;
  }

  private async acquireOnce(): Promise<string | null> {
    if (this.disposed) return null;
    try {
      // Fallback mode never refreshes, so the lock-less path only keeps or drops the token.
      const result = await this.underRefreshLock(() => this.underLock({ refresh: true }), false);
      return result.ran ? result.value : this.fallbackToken();
    } catch (error) {
      if (error instanceof SessionLockReentryError) throw error;
      throw this.transient(error);
    }
  }

  /** Fallback mode never refreshes: keep a still-usable token, otherwise sign out. */
  private fallbackToken(): string | null {
    const usable = this.usableToken();
    if (!usable) this.signOutLocally();
    return usable;
  }

  /**
   * Under the lock: use a token we hold, else the newest-generation valid token of another tab,
   * else (if `refresh`) rotate the cookie's session.
   */
  private async underLock({ refresh }: { refresh: boolean }): Promise<string | null> {
    // A newer token may have arrived from another tab while we waited for the lock.
    let usable = this.usableToken();
    if (usable) return usable;

    const candidates = await this.collectTokens();
    usable = this.usableToken(); // ...or during the collection window
    if (usable) return usable;

    for (const candidate of candidates) {
      if (this.disposed) return null;
      if (this.rejected.has(candidate.token) || candidate.generation < this.generation) continue;
      let me: MeResponse;
      try {
        me = await this.fetchMe(candidate.token);
      } catch (error) {
        if (!isUnauthorized(error)) throw error;
        this.reject(candidate.token);
        continue;
      }
      if (this.rejected.has(candidate.token)) continue; // a signed-out arrived meanwhile
      this.generation = Math.max(this.generation, candidate.generation);
      this.signIn(candidate.token, me, candidate.generation);
      return candidate.token;
    }

    if (!refresh || this.disposed) return null;
    if (this.state.mode === "fallback") return this.fallbackToken();
    let tokens: TokenResponse;
    try {
      tokens = await this.api()<TokenResponse>("/auth/refresh", { method: "POST", csrf: true });
    } catch (error) {
      if (isUnauthorized(error)) {
        this.signOut({ broadcast: this.state.status === "signedIn" });
        return null;
      }
      throw error;
    }
    // A rotation keeps the generation of the cookie's session family (the newest known).
    return this.takeIssued(tokens);
  }

  /**
   * Ask the other tabs for their tokens and generations (collection window). Learns the newest
   * generation; returns candidates newest generation first.
   */
  private async collectTokens(): Promise<Candidate[]> {
    if (!this.channel) return [];
    const nonce = (this.options.newNonce ?? defaultNonce)();
    this.collectors.set(nonce, []);
    try {
      if (!this.post({ type: "token-request", nonce })) return [];
      await (this.options.sleep ?? defaultSleep)(this.options.collectWindowMs ?? DEFAULT_WINDOW_MS);
      const replies = this.collectors.get(nonce) ?? [];
      for (const reply of replies) this.generation = Math.max(this.generation, reply.generation);
      const seen = new Set<string>();
      return replies
        .filter((reply) => reply.token && !seen.has(reply.token) && seen.add(reply.token))
        .sort((a, b) => b.generation - a.generation);
    } finally {
      this.collectors.delete(nonce);
    }
  }

  /** Record a transient failure and return it as an ApiError for the caller to throw. */
  private transient(error: unknown): ApiError {
    const apiError = asApiError(error);
    this.setState({ status: this.usableToken() ? this.state.status : "error", error: apiError });
    return apiError;
  }

  /**
   * Use freshly issued tokens (refresh, or sign-in) of the current generation. The other tabs are
   * told first (a rotation has just revoked their old token); then `/me` is loaded. If only `/me`
   * fails transiently, the token is kept and the error reported.
   */
  private async takeIssued(tokens: TokenResponse): Promise<string | null> {
    if (this.disposed) return null;
    this.setToken(tokens.access_token, this.generation);
    this.post({
      type: "token-issued",
      accessToken: tokens.access_token,
      userId: tokens.user_id,
      organizationId: tokens.organization_id,
      generation: this.generation,
    });
    try {
      await this.loadMe(tokens.access_token);
    } catch (error) {
      if (isUnauthorized(error)) {
        this.signOutAfterRejection(tokens.access_token);
        return null;
      }
      if (!this.state.me) this.setState({ status: "error" });
    }
    return this.usableToken();
  }

  /**
   * Sign in (P2-T7.5): `request` performs the login, signup or invitation acceptance and returns
   * the issued tokens. It runs under the session lock, because its response replaces the refresh
   * cookie: a refresh in another tab can then neither delete nor overwrite the new cookie. The tab
   * first learns the newest generation from the other tabs and starts the next one. `request`
   * must use the plain API client (see SessionLockReentryError). Its errors (wrong password,
   * validation, rate limit) are passed to the caller unchanged and do not alter the session.
   */
  async signInWith(request: () => Promise<TokenResponse>): Promise<void> {
    if (this.disposed) return;
    if (this.inSignInRequest) throw new SessionLockReentryError();
    await this.underRefreshLock(async () => {
      await this.collectTokens(); // learn the newest generation
      let tokens: TokenResponse;
      this.inSignInRequest = true;
      try {
        tokens = await request();
      } finally {
        this.inSignInRequest = false;
      }
      this.generation = this.nextGeneration();
      await this.takeIssued(tokens);
    }, true);
  }

  /** The sign-in time, but always newer than every generation this tab has learned. */
  private nextGeneration(): number {
    const now = Math.floor((this.options.now ?? Date.now)());
    return Math.min(MAX_GENERATION, Math.max(now, this.generation + 1));
  }

  /**
   * Sign out everywhere. Revokes the session on the server (under the lock), then tells the other
   * tabs which session ended. If the server did not confirm (rate limit, server or network error)
   * this throws the ApiError and the session stays signed in: the UI must not claim a logout that
   * did not happen.
   */
  async logout(): Promise<void> {
    if (this.disposed) return;
    if (this.inSignInRequest) throw new SessionLockReentryError();
    try {
      await this.underRefreshLock(async () => {
        await this.collectTokens(); // learn the newest generation before announcing it
        await this.api()("/auth/logout", { method: "POST", csrf: true });
        // Confirmed. Announce the token this tab holds *now* (another tab may have rotated it
        // while we waited for the lock), with the newest generation.
        this.signOut({ broadcast: true });
      }, true);
    } catch (error) {
      if (error instanceof SessionLockReentryError) throw error;
      const apiError = asApiError(error);
      this.setState({ error: apiError });
      throw apiError;
    }
  }

  /**
   * The server refused a token that should have been valid (e.g. the user was deactivated or the
   * role changed). The other tabs are told; tabs of a newer generation are not affected.
   */
  signOutAfterRejection(token: string): void {
    this.reject(token);
    if (!this.usableToken()) this.signOut({ broadcast: true, token });
  }

  // ------------------------------------------------------------------ state transitions

  private signIn(token: string, me: MeResponse, generation: number): void {
    const previous = this.state.me;
    this.setToken(token, generation);
    this.setState({ status: "signedIn", me, error: null });
    const changed =
      previous !== null &&
      !sameIdentity(previous, { userId: me.user.id, organizationId: me.organization.id });
    if (changed) {
      for (const listener of [...this.identityListeners]) listener({ previous, current: me });
    }
  }

  private signOutLocally(): void {
    if (this.token) this.reject(this.token);
    this.setToken(null);
    this.setState({ status: "signedOut", me: null });
  }

  private signOut({ broadcast, token }: { broadcast: boolean; token?: string | null }): void {
    const ended = token ?? this.token;
    this.signOutLocally();
    if (broadcast) {
      this.post({ type: "signed-out", accessToken: ended, generation: this.generation });
    }
  }

  private enterFallback(): void {
    this.closeChannel();
    if (this.state.mode !== "fallback") this.setState({ mode: "fallback" });
  }

  // ------------------------------------------------------------------ messaging

  private openChannel(): void {
    if (!this.coordination || this.state.mode === "fallback" || this.channel || this.disposed) {
      return;
    }
    try {
      const channel = this.coordination.openChannel();
      channel.addEventListener("message", (event) => this.receive(event.data));
      this.channel = channel;
    } catch {
      this.enterFallback();
    }
  }

  private closeChannel(): void {
    try {
      this.channel?.close();
    } catch {
      // Closing is best effort.
    }
    this.channel = null;
  }

  /** False if the message could not be sent (the tab then switches to fallback mode). */
  private post(message: SessionMessage): boolean {
    if (!this.channel || this.disposed) return false;
    try {
      this.channel.postMessage(message);
      return true;
    } catch {
      this.enterFallback();
      return false;
    }
  }

  private receive(data: unknown): void {
    if (this.disposed) return;
    const message = parseMessage(data);
    if (!message) return;
    switch (message.type) {
      case "token-request":
        this.post({
          type: "token-response",
          nonce: message.nonce,
          accessToken: this.usableToken(),
          // A token is offered with its own generation; without one, the newest this tab knows.
          generation: this.usableToken() ? this.tokenGeneration : this.generation,
        });
        return;
      case "token-response":
        this.collectors
          .get(message.nonce)
          ?.push({ token: message.accessToken ?? "", generation: message.generation });
        return;
      case "token-issued":
        void this.receiveIssued(message);
        return;
      case "signed-out":
        void this.receiveSignedOut(message);
        return;
    }
  }

  private async receiveIssued(
    message: Extract<SessionMessage, { type: "token-issued" }>,
  ): Promise<void> {
    if (message.generation < this.generation) return; // about an older login: ignore
    if (this.rejected.has(message.accessToken) || this.token === message.accessToken) return;
    // Raised now, so that late messages of older generations are ignored while /me runs; undone if
    // the server refuses the token (a refused message must not hide newer, lower generations).
    const previousGeneration = this.generation;
    this.generation = message.generation;
    const me = this.state.me;
    if (me && sameIdentity(me, message)) {
      // Same identity and generation (another tab rotated). Only the server's refusal marks a
      // token as rejected: messages can arrive out of order, so adopting must not blacklist ours.
      this.setToken(message.accessToken, message.generation);
      if (this.state.status !== "signedIn") this.setState({ status: "signedIn", error: null });
      return;
    }
    // A newer sign-in as someone else, or this tab was signed out: load whose token it is.
    try {
      await this.loadMe(message.accessToken, false, message.generation);
    } catch (error) {
      // Refused (remembered as rejected) or transient: keep the current state.
      if (
        isUnauthorized(error) &&
        this.generation === message.generation &&
        this.token !== message.accessToken
      ) {
        this.generation = previousGeneration;
      }
    }
  }

  /**
   * A session of `message.generation` ended. Holding exactly that token: sign out. Holding
   * another token of the same generation (e.g. one rotated meanwhile, or this tab missed an
   * update): check it with `/me`; if refused, sign out without refreshing (the cookie of that
   * session is gone). Newer generations are not affected.
   */
  private async receiveSignedOut(
    message: Extract<SessionMessage, { type: "signed-out" }>,
  ): Promise<void> {
    if (message.generation < this.generation) return;
    if (message.accessToken) this.reject(message.accessToken);
    const token = this.token;
    if (!token) return;
    if (token === message.accessToken) {
      this.signOutLocally();
      return;
    }
    const epoch = this.epoch;
    try {
      await this.fetchMe(token);
    } catch (error) {
      if (isUnauthorized(error) && this.epoch === epoch && !this.disposed) this.signOutLocally();
    }
  }

  // ------------------------------------------------------------------ API access

  private api(token: string | null = null) {
    return createApiClient({
      fetch: this.options.fetch,
      origin: this.options.origin,
      getAccessToken: () => token,
    });
  }

  private fetchMe(token: string): Promise<MeResponse> {
    if (this.disposed) return Promise.reject(new Error("session disposed"));
    return this.api(token)<MeResponse>("/auth/me");
  }
}
