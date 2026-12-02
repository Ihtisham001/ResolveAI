/**
 * Deterministic simulation of one browser with several tabs and the auth backend, for the session
 * tests (P2-T7.4). Nothing here is used by application code.
 *
 * - `Sim`: virtual clock and task queue. Every timer, message delivery, lock grant and network
 *   hop is a task, run in (time, insertion) order, so a run is fully reproducible.
 * - `FakeLocks`: Web Locks semantics: one exclusive holder, FIFO queue, the lock is released when
 *   the callback settles or the holder's tab closes. `broken = true` removes mutual exclusion (a
 *   negative control proving the detectors below really fire).
 * - `FakeHub`: BroadcastChannel semantics: delivered to every other open channel (never the
 *   sender), cloned, with configurable delay, drops and failures.
 * - `FakeBackend`: the refresh-session model of docs/SECURITY_DESIGN.md §2.1: rotation revokes the
 *   previous session row (its access token stops working); presenting a rotated refresh token that
 *   has a newer row in its family is reuse and revokes the whole family; logout revokes the
 *   session; deactivation revokes everything. Login, refresh and logout go over the simulated
 *   network; one cookie jar per browser, updated when a response arrives. Detectors:
 *   `reuseDetections` and `overlappingRefreshes` (two refreshes in flight at once, from sending
 *   until the response arrives).
 */

import type { MeResponse, TokenResponse } from "@/lib/api/types";
import type {
  ChannelLike,
  Coordination,
  LockManagerLike,
  SessionMessage,
} from "@/lib/auth/coordination";
import { SessionManager } from "@/lib/auth/session-manager";

const PROBLEM_BASE = "https://github.com/Ihtisham001/ResolveAI/blob/main/docs/API_DESIGN.md#";
export const ORIGIN = "https://app.test";

// ------------------------------------------------------------------------------ randomness

/** Small seeded PRNG (mulberry32): same seed, same sequence. */
export function seededRandom(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ------------------------------------------------------------------------------ scheduler

interface Task {
  at: number;
  seq: number;
  run: () => void;
}

export class Sim {
  now = 0;
  private seq = 0;
  private queue: Task[] = [];

  schedule(delay: number, run: () => void): void {
    this.queue.push({ at: this.now + Math.max(0, delay), seq: this.seq++, run });
    this.queue.sort((a, b) => a.at - b.at || a.seq - b.seq);
  }

  sleep = (ms: number): Promise<void> => new Promise((resolve) => this.schedule(ms, resolve));

  /** Run every task (including ones scheduled while running) until the queue is empty. */
  async run(maxTasks = 100_000): Promise<void> {
    for (let i = 0; i < maxTasks; i++) {
      await flushMicrotasks();
      const task = this.queue.shift();
      if (!task) {
        await flushMicrotasks();
        if (this.queue.length === 0) return;
        continue;
      }
      this.now = task.at;
      task.run();
    }
    throw new Error("simulation did not settle");
  }
}

async function flushMicrotasks(): Promise<void> {
  // A real macrotask turn lets every pending promise chain settle.
  await new Promise((resolve) => setImmediate(resolve));
}

// ------------------------------------------------------------------------------ Web Locks

interface LockEntry {
  tab: string;
  start: () => void;
}

export class FakeLocks {
  private holder: LockEntry | null = null;
  private queue: LockEntry[] = [];
  /** Tabs whose lock requests fail (e.g. NotSupportedError). */
  readonly failing = new Map<string, Error>();
  /** Negative control: grant every request at once, with no mutual exclusion. */
  broken = false;

  constructor(private readonly sim: Sim) {}

  for(tab: string): LockManagerLike {
    return {
      request: <T>(_name: string, callback: () => Promise<T>) =>
        new Promise<T>((resolve, reject) => {
          const error = this.failing.get(tab);
          if (error) {
            this.sim.schedule(0, () => reject(error));
            return;
          }
          if (this.broken) {
            this.sim.schedule(0, () => {
              callback().then(resolve, reject);
            });
            return;
          }
          const entry: LockEntry = {
            tab,
            start: () => {
              callback()
                .then(resolve, reject)
                .finally(() => this.release(entry));
            },
          };
          this.queue.push(entry);
          this.pump();
        }),
    };
  }

  private pump(): void {
    if (this.holder || this.queue.length === 0) return;
    const next = this.queue.shift()!;
    this.holder = next;
    this.sim.schedule(0, next.start);
  }

  private release(entry: LockEntry): void {
    if (this.holder !== entry) return;
    this.holder = null;
    this.pump();
  }

  /** A closing tab drops its queued requests and releases a held lock. */
  closeTab(tab: string): void {
    this.queue = this.queue.filter((entry) => entry.tab !== tab);
    if (this.holder?.tab === tab) {
      this.holder = null;
      this.pump();
    }
  }
}

// ------------------------------------------------------------------------------ BroadcastChannel

interface Endpoint {
  open: boolean;
  listeners: ((event: { data: unknown }) => void)[];
}

export class FakeHub {
  private readonly endpoints = new Map<string, Endpoint>();
  /** Delay of one delivery (ms). */
  delay: (from: string, to: string, message: SessionMessage) => number = () => 1;
  /** Return true to drop a delivery. */
  drop: (from: string, to: string, message: SessionMessage) => boolean = () => false;
  readonly failOpen = new Set<string>();
  readonly failPost = new Set<string>();
  readonly delivered: { from: string; to: string; type: string }[] = [];

  constructor(private readonly sim: Sim) {}

  open(tab: string): ChannelLike {
    if (this.failOpen.has(tab)) throw new Error("BroadcastChannel is not available");
    const endpoint: Endpoint = { open: true, listeners: [] };
    this.endpoints.set(tab, endpoint);
    return {
      postMessage: (message) => {
        if (this.failPost.has(tab)) throw new DOMException("could not post", "DataCloneError");
        const data = JSON.stringify(message);
        for (const [to, target] of this.endpoints) {
          if (to === tab || !target.open || this.drop(tab, to, message)) continue;
          this.sim.schedule(this.delay(tab, to, message), () => {
            if (!target.open) return;
            this.delivered.push({ from: tab, to, type: message.type });
            for (const listener of target.listeners) listener({ data: JSON.parse(data) });
          });
        }
      },
      addEventListener: (_type, listener) => {
        endpoint.listeners.push(listener);
      },
      close: () => {
        endpoint.open = false;
      },
    };
  }

  closeTab(tab: string): void {
    const endpoint = this.endpoints.get(tab);
    if (endpoint) endpoint.open = false;
  }
}

// ------------------------------------------------------------------------------ backend

export interface FakeUser {
  id: string;
  organizationId: string;
  email: string;
  active: boolean;
  /** What `/me` reports (defaults: an admin of "acme"). */
  role: "admin" | "agent" | "customer";
  orgSlug: string;
  orgName: string;
  permissions: string[];
}

interface FakeSession {
  id: string;
  family: string;
  userId: string;
  refreshToken: string;
  accessToken: string;
  revoked: boolean;
  createdSeq: number;
}

interface Reply {
  status: number;
  body?: unknown;
  /** Set (string) or clear (null) the refresh cookie when the response arrives. */
  cookie?: string | null;
  headers?: Record<string, string>;
}

function uuid(n: number): string {
  return `00000000-0000-4000-8000-${n.toString(16).padStart(12, "0")}`;
}

function problem(status: number, code: string, title: string): Reply {
  return {
    status,
    body: {
      type: `${PROBLEM_BASE}${code}`,
      title,
      status,
      detail: title,
      request_id: `req-${code}`,
    },
    headers:
      code === "not-authenticated" ? { "WWW-Authenticate": 'Bearer error="invalid_token"' } : {},
  };
}

function forcedFailure(status: number): Reply {
  return status === 429
    ? {
        ...problem(429, "too-many-requests", "Too many requests"),
        headers: { "Retry-After": "30" },
      }
    : problem(status, "service-unavailable", "Service unavailable");
}

export class FakeBackend {
  cookie: string | null = null;
  readonly users = new Map<string, FakeUser>();
  private readonly sessions = new Map<string, FakeSession>();
  private readonly byRefresh = new Map<string, FakeSession>();
  private readonly byAccess = new Map<string, FakeSession>();
  private seq = 0;
  private refreshesInFlight = 0;
  readonly closedTabs = new Set<string>();
  /** Network latency of one hop (ms). */
  latency: () => number = () => 5;
  /** Per-tab latency overrides (ms per hop). */
  readonly tabLatency = new Map<string, number>();
  /** Status to force on /auth/refresh, /auth/me or /auth/logout (e.g. 429, 503), or null. */
  forceRefreshStatus: number | null = null;
  forceMeStatus: number | null = null;
  forceLogoutStatus: number | null = null;
  /** Make every request fail at the network level (fetch rejects). */
  failNetwork = false;
  /** Called when a tab sends a request (tests use it to start a race at an exact moment). */
  onRequest: ((path: string, tab: string) => void) | null = null;
  readonly calls = { refresh: 0, me: 0, logout: 0, login: 0 };
  /** Every token presented to /auth/me, in order. */
  readonly meTokens: string[] = [];
  reuseDetections = 0;
  /** Two refreshes were in flight at the same time: serialisation was broken. */
  overlappingRefreshes = 0;

  constructor(private readonly sim: Sim) {}

  addUser(n: number, profile: Partial<FakeUser> = {}): FakeUser {
    const user: FakeUser = {
      id: uuid(n),
      organizationId: uuid(1000 + n),
      email: `user${n}@example.test`,
      active: true,
      role: "admin",
      orgSlug: "acme",
      orgName: "Acme",
      permissions: ["users.manage"],
      ...profile,
    };
    this.users.set(user.id, user);
    return user;
  }

  private token(kind: string): string {
    // Opaque on purpose: the session layer must never read or order tokens by their contents.
    this.seq += 1;
    const opaque = Buffer.from(`${kind}:${this.seq}:${Math.imul(this.seq, 2654435761) >>> 0}`);
    return `x${opaque.toString("base64url")}.y${this.seq}.z`;
  }

  private startSession(userId: string, family: string): FakeSession {
    const session: FakeSession = {
      id: uuid(500_000 + ++this.seq),
      family,
      userId,
      refreshToken: this.token("refresh"),
      accessToken: this.token("access"),
      revoked: false,
      createdSeq: this.seq,
    };
    this.sessions.set(session.id, session);
    this.byRefresh.set(session.refreshToken, session);
    this.byAccess.set(session.accessToken, session);
    return session;
  }

  private newFamily(userId: string): FakeSession {
    return this.startSession(userId, uuid(900_000 + ++this.seq));
  }

  private tokenResponse(session: FakeSession): TokenResponse {
    const user = this.users.get(session.userId)!;
    return {
      access_token: session.accessToken,
      token_type: "bearer",
      expires_in: 900,
      user_id: user.id,
      organization_id: user.organizationId,
    };
  }

  /**
   * Seed an existing login (as if it happened before the tabs opened): new session family, cookie
   * stored at once. Tests of signing in use a tab's `signIn()` (a real request under the lock).
   */
  login(user: FakeUser): TokenResponse {
    const session = this.newFamily(user.id);
    this.cookie = session.refreshToken;
    return this.tokenResponse(session);
  }

  /** Revoke every session of a user server-side (e.g. an admin revoked all sessions). */
  revokeAll(user: FakeUser): void {
    for (const session of this.sessions.values()) {
      if (session.userId === user.id) session.revoked = true;
    }
  }

  deactivate(user: FakeUser): void {
    user.active = false;
    this.revokeAll(user);
  }

  /** The `fetch` a tab uses. A closed tab's requests never complete. */
  fetchFor(tab: string): typeof fetch {
    return (async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const headers = new Headers(init?.headers);
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
      const hop = () => this.tabLatency.get(tab) ?? this.latency();
      const cookieSent = this.cookie; // the browser attaches the cookie when sending
      this.onRequest?.(path, tab);
      if (this.failNetwork) {
        await this.sim.sleep(hop());
        throw new TypeError("Failed to fetch");
      }
      // A refresh is "in flight" from sending until its response (and cookie) arrives. Two
      // refreshes overlapping anywhere in that span means serialisation was broken.
      const refresh = path === "/api/v1/auth/refresh";
      if (refresh && ++this.refreshesInFlight > 1) this.overlappingRefreshes += 1;
      try {
        await this.sim.sleep(hop());
        if (this.closedTabs.has(tab)) return new Promise<Response>(() => {});
        const reply = this.handle(init?.method ?? "GET", path, headers, cookieSent, body);
        await this.sim.sleep(hop());
        if (this.closedTabs.has(tab)) return new Promise<Response>(() => {});
        if (reply.cookie !== undefined) this.cookie = reply.cookie;
        return this.toResponse(reply);
      } finally {
        if (refresh) this.refreshesInFlight -= 1;
      }
    }) as typeof fetch;
  }

  private toResponse(reply: Reply): Response {
    const isProblem = reply.status >= 400;
    return new Response(reply.body === undefined ? null : JSON.stringify(reply.body), {
      status: reply.status,
      headers: {
        ...(reply.body === undefined
          ? {}
          : { "Content-Type": isProblem ? "application/problem+json" : "application/json" }),
        ...reply.headers,
      },
    });
  }

  private handle(
    method: string,
    path: string,
    headers: Headers,
    cookie: string | null,
    body: unknown,
  ): Reply {
    if (method === "POST" && path === "/api/v1/auth/login") return this.loginRequest(body);
    if (method === "POST" && path === "/api/v1/auth/refresh") return this.refresh(headers, cookie);
    if (method === "GET" && path === "/api/v1/auth/me") return this.me(headers);
    if (method === "POST" && path === "/api/v1/auth/logout") return this.logout(headers, cookie);
    return problem(404, "not-found", "Not found");
  }

  /** POST /auth/login {email}: a new session family; the cookie is set when the response arrives. */
  private loginRequest(body: unknown): Reply {
    this.calls.login += 1;
    const email = (body as { email?: unknown } | undefined)?.email;
    const user = [...this.users.values()].find((candidate) => candidate.email === email);
    if (!user?.active) return problem(401, "invalid-credentials", "Invalid credentials");
    const session = this.newFamily(user.id);
    return { status: 200, body: this.tokenResponse(session), cookie: session.refreshToken };
  }

  private refresh(headers: Headers, cookie: string | null): Reply {
    this.calls.refresh += 1;
    if (headers.get("X-Requested-With") !== "XMLHttpRequest") {
      return problem(403, "forbidden", "Forbidden");
    }
    if (this.forceRefreshStatus !== null) return forcedFailure(this.forceRefreshStatus);
    const session = cookie ? this.byRefresh.get(cookie) : undefined;
    if (!session) return { ...problem(401, "invalid-session", "Invalid session"), cookie: null };
    if (session.revoked) {
      const newer = [...this.sessions.values()].some(
        (other) => other.family === session.family && other.createdSeq > session.createdSeq,
      );
      if (newer) {
        this.reuseDetections += 1;
        for (const other of this.sessions.values()) {
          if (other.family === session.family) other.revoked = true;
        }
      }
      return { ...problem(401, "invalid-session", "Invalid session"), cookie: null };
    }
    const user = this.users.get(session.userId)!;
    if (!user.active)
      return { ...problem(401, "invalid-session", "Invalid session"), cookie: null };
    session.revoked = true;
    const next = this.startSession(session.userId, session.family);
    return { status: 200, body: this.tokenResponse(next), cookie: next.refreshToken };
  }

  private me(headers: Headers): Reply {
    this.calls.me += 1;
    if (this.forceMeStatus !== null) {
      return problem(this.forceMeStatus, "service-unavailable", "Unavailable");
    }
    const token = (headers.get("Authorization") ?? "").replace(/^Bearer /, "");
    this.meTokens.push(token);
    const session = this.byAccess.get(token);
    const user = session ? this.users.get(session.userId) : undefined;
    if (!session || session.revoked || !user?.active) {
      return problem(401, "not-authenticated", "Not authenticated");
    }
    const body: MeResponse = {
      user: { id: user.id, email: user.email, full_name: "Test User", role: user.role },
      organization: { id: user.organizationId, slug: user.orgSlug, name: user.orgName },
      permissions: [...user.permissions],
      session_id: session.id,
    };
    return { status: 200, body };
  }

  private logout(headers: Headers, cookie: string | null): Reply {
    this.calls.logout += 1;
    if (headers.get("X-Requested-With") !== "XMLHttpRequest") {
      return problem(403, "forbidden", "Forbidden");
    }
    // The real endpoint is rate-limited (429) and can be unavailable (503).
    if (this.forceLogoutStatus !== null) return forcedFailure(this.forceLogoutStatus);
    const session = cookie ? this.byRefresh.get(cookie) : undefined;
    if (session) session.revoked = true;
    return { status: 204, cookie: null };
  }

  /** True if `token` would currently be accepted by the API. */
  accepts(token: string | null): boolean {
    if (!token) return false;
    const session = this.byAccess.get(token);
    return !!session && !session.revoked && !!this.users.get(session.userId)?.active;
  }

  /** The session family `token` belongs to (null if unknown). */
  familyOf(token: string | null): string | null {
    return (token && this.byAccess.get(token)?.family) || null;
  }

  /** The session family of the browser's current refresh cookie (null if none). */
  cookieFamily(): string | null {
    return (this.cookie && this.byRefresh.get(this.cookie)?.family) || null;
  }

  /** True if the browser's current refresh cookie belongs to a live session. */
  cookieIsLive(): boolean {
    const session = this.cookie ? this.byRefresh.get(this.cookie) : undefined;
    return !!session && !session.revoked;
  }
}

// ------------------------------------------------------------------------------ browser

export interface Tab {
  id: string;
  manager: SessionManager;
  /** Sign in through the real flow: POST /auth/login inside `signInWith` (under the lock). */
  signIn(user: FakeUser): Promise<void>;
  /** The page comes back from the back/forward cache or is unfrozen. */
  resume(): void;
  close(): void;
}

export class Browser {
  readonly sim = new Sim();
  readonly locks = new FakeLocks(this.sim);
  readonly hub = new FakeHub(this.sim);
  readonly backend = new FakeBackend(this.sim);
  private tabCount = 0;
  private nonce = 0;

  openTab(options: { coordination?: Coordination | null; collectWindowMs?: number } = {}): Tab {
    const id = `tab${++this.tabCount}`;
    const coordination: Coordination | null =
      options.coordination === undefined
        ? { locks: this.locks.for(id), openChannel: () => this.hub.open(id) }
        : options.coordination;
    const fetchFn = this.backend.fetchFor(id);
    const resumeListeners = new Set<() => void>();
    const manager = new SessionManager({
      coordination,
      fetch: fetchFn,
      origin: ORIGIN,
      collectWindowMs: options.collectWindowMs ?? 200,
      sleep: this.sim.sleep,
      newNonce: () => `nonce-${id}-${++this.nonce}`,
      now: () => this.sim.now,
      onResume: (callback) => {
        resumeListeners.add(callback);
        return () => resumeListeners.delete(callback);
      },
    });
    return {
      id,
      manager,
      signIn: (user) =>
        manager.signInWith(async () => {
          const response = await fetchFn("/api/v1/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email: user.email }),
          });
          if (!response.ok) throw new Error(`login failed: ${response.status}`);
          return (await response.json()) as TokenResponse;
        }),
      resume: () => {
        for (const listener of [...resumeListeners]) listener();
      },
      close: () => {
        manager.dispose();
        this.hub.closeTab(id);
        this.locks.closeTab(id);
        this.backend.closedTabs.add(id);
      },
    };
  }
}
