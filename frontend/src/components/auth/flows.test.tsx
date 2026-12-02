import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { MeResponse, TokenResponse } from "@/lib/api/types";

const navigation = vi.hoisted(() => ({
  replace: vi.fn(),
  search: new URLSearchParams(),
  params: { orgSlug: "acme" } as Record<string, string>,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => navigation.search,
  useParams: () => navigation.params,
}));

const session = vi.hoisted(() => ({
  me: null as MeResponse | null,
  signInWith: vi.fn(),
}));

vi.mock("@/lib/auth/browser-session", () => ({
  getSessionManager: () => ({
    signInWith: session.signInWith,
    getState: () => ({
      status: session.me ? "signedIn" : "signedOut",
      mode: "coordinated",
      me: session.me,
      error: null,
    }),
  }),
}));

import {
  AcceptInvitation,
  OrganizationSignup,
  PortalLogin,
  PortalRegister,
  StaffLogin,
} from "./flows";

const TOKENS: TokenResponse = {
  access_token: "a.b.c",
  token_type: "bearer",
  expires_in: 900,
  user_id: "00000000-0000-4000-8000-000000000001",
  organization_id: "00000000-0000-4000-8000-000000000002",
};

function me(role: string): MeResponse {
  return {
    user: { id: "u", email: "ada@acme.test", full_name: "Ada", role },
    organization: { id: "o", name: "Acme", slug: "acme" },
    permissions: [],
    session_id: "s",
  };
}

function json(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": status >= 400 ? "application/problem+json" : "application/json",
      ...headers,
    },
  });
}

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  navigation.replace.mockReset();
  navigation.search = new URLSearchParams();
  session.me = me("admin");
  session.signInWith.mockReset();
  // Like SessionManager.signInWith: runs the request (under the lock) and rethrows its errors.
  session.signInWith.mockImplementation(async (request: () => Promise<TokenResponse>) => {
    await request();
  });
  fetchMock.mockReset();
  // A fresh Response per call (a body can be read only once).
  fetchMock.mockImplementation(() => Promise.resolve(json(200, TOKENS)));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function fill(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function sentBody(): Record<string, unknown> {
  const init = fetchMock.mock.calls[0][1] as RequestInit;
  return JSON.parse(init.body as string) as Record<string, unknown>;
}

function sentPath(): string {
  return new URL(String(fetchMock.mock.calls[0][0]), "http://x").pathname;
}

async function submit(name: RegExp) {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
}

function fillLogin() {
  fill("Organisation", "acme");
  fill("Email", "ada@acme.test");
  fill("Password", "correct horse");
}

describe("staff login", () => {
  it("checks the form before sending anything", async () => {
    render(<StaffLogin />);
    await submit(/log in/i);
    expect(await screen.findByText(/lowercase letters, digits and hyphens/)).toBeDefined();
    expect(screen.getByText("Enter your password.")).toBeDefined();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("signs in through the session lock and goes to a safe next page", async () => {
    navigation.search = new URLSearchParams("next=/app/inbox");
    render(<StaffLogin />);
    fillLogin();
    await submit(/log in/i);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/app/inbox"));
    expect(session.signInWith).toHaveBeenCalledTimes(1);
    expect(sentPath()).toBe("/api/v1/auth/login");
    expect(sentBody()).toEqual({
      org_slug: "acme",
      email: "ada@acme.test",
      password: "correct horse",
    });
  });

  it("ignores a hostile next and sends customers to their portal", async () => {
    navigation.search = new URLSearchParams("next=//evil.example");
    const { unmount } = render(<StaffLogin />);
    fillLogin();
    await submit(/log in/i);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/app"));
    unmount();

    session.me = me("customer");
    navigation.replace.mockReset();
    render(<StaffLogin />);
    fillLogin();
    await submit(/log in/i);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/portal/acme"));
  });

  it("shows one generic message for wrong credentials and stays on the page", async () => {
    fetchMock.mockResolvedValue(json(401, { type: "x#invalid-credentials", status: 401 }));
    render(<StaffLogin />);
    fillLogin();
    await submit(/log in/i);
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The organisation, email or password is incorrect.",
    );
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it("shows the Retry-After wait on 429", async () => {
    fetchMock.mockResolvedValue(
      json(429, { type: "x#too-many-requests", status: 429 }, { "Retry-After": "30" }),
    );
    render(<StaffLogin />);
    fillLogin();
    await submit(/log in/i);
    expect((await screen.findByRole("alert")).textContent).toContain("Try again in 30 seconds.");
  });

  it("disables the form while the request runs (no second sign-in from this tab)", async () => {
    let release: (value: Response) => void = () => {};
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (release = resolve)));
    render(<StaffLogin />);
    fillLogin();
    await submit(/log in/i);
    const button = screen.getByRole("button", { name: /please wait/i });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText("Password") as HTMLInputElement).disabled).toBe(true);
    await act(async () => release(json(200, TOKENS)));
    await waitFor(() => expect(navigation.replace).toHaveBeenCalled());
    expect(session.signInWith).toHaveBeenCalledTimes(1);
  });
});

describe("portal", () => {
  it("login sends the organisation from the URL and lands on the portal", async () => {
    session.me = me("customer");
    render(<PortalLogin />);
    fill("Email", "ada@acme.test");
    fill("Password", "pw");
    await submit(/log in/i);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/portal/acme"));
    expect(sentBody()).toMatchObject({ org_slug: "acme", email: "ada@acme.test" });
  });

  it("registration shows the server's password-policy error at the password field", async () => {
    fetchMock.mockResolvedValue(
      json(422, {
        type: "x#validation-error",
        status: 422,
        errors: [{ loc: ["body", "password"], msg: "This password is too common.", type: "p" }],
      }),
    );
    render(<PortalRegister />);
    fill("Full name", "Ada");
    fill("Email", "ada@acme.test");
    fill("Password", "password123");
    await submit(/create account/i);
    expect(await screen.findByText("This password is too common.")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(sentPath()).toBe("/api/v1/auth/register");
    expect(sentBody()).toMatchObject({ org_slug: "acme" });
  });
});

describe("organisation signup", () => {
  it("creates the organisation and lands on /app; 404 means signup is disabled", async () => {
    render(<OrganizationSignup />);
    fill("Organisation name", "Acme");
    fill("Organisation address", "acme");
    fill("Your name", "Ada");
    fill("Email", "ada@acme.test");
    fill("Password", "a long enough password");
    await submit(/create organisation/i);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/app"));
    expect(sentPath()).toBe("/api/v1/auth/organizations");

    fetchMock.mockResolvedValue(json(404, { type: "x#not-found", status: 404 }));
    await submit(/create organisation/i);
    expect((await screen.findByRole("alert")).textContent).toContain("disabled");
  });
});

describe("invitation acceptance", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("reads the token from the fragment, removes it from the address bar, and sends it", async () => {
    window.history.replaceState(null, "", "/invitations/accept#token=tok_123-abc");
    render(<AcceptInvitation />);
    await screen.findByLabelText("Full name");
    expect(window.location.hash).toBe("");
    expect(window.location.pathname).toBe("/invitations/accept");
    fill("Full name", "Ada");
    fill("Password", "a long enough password");
    await submit(/accept invitation/i);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/app"));
    expect(sentPath()).toBe("/api/v1/auth/invitations/accept");
    expect(sentBody()).toEqual({
      full_name: "Ada",
      password: "a long enough password",
      token: "tok_123-abc",
    });
  });

  it("explains an incomplete link and an invalid invitation", async () => {
    window.history.replaceState(null, "", "/invitations/accept");
    const { unmount } = render(<AcceptInvitation />);
    expect((await screen.findByRole("alert")).textContent).toContain("incomplete");
    unmount();

    window.history.replaceState(null, "", "/invitations/accept#token=used");
    fetchMock.mockResolvedValue(json(400, { type: "x#invalid-invitation", status: 400 }));
    render(<AcceptInvitation />);
    fill("Full name", "Ada");
    fill("Password", "pw");
    await submit(/accept invitation/i);
    expect((await screen.findByRole("alert")).textContent).toContain("has already been used");
  });
});
