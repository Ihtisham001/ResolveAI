import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const identity = vi.hoisted(() => ({
  permissions: ["tickets.read.all", "users.manage", "settings.manage"] as string[],
  pathname: "/app/settings/team",
  replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => identity.pathname,
  useRouter: () => ({ push: vi.fn(), replace: identity.replace }),
}));
vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: ME, email: "ada@example.test", full_name: "Ada Admin", role: "admin" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: identity.permissions,
    session_id: "s",
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import { STAFF_NAV, visibleNav } from "@/components/shell/nav";
import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type {
  SlaPolicy,
  CategoryOut,
  InvitationCreated,
  InvitationOut,
  MeResponse,
  UserOut,
} from "@/lib/api/types";

import { AiSettingsPage } from "./ai-settings-page";

const SAVED_AI = {
  auto_apply_ai_category: false,
  ai_confidence_threshold: 0.6,
  duplicate_suggestions_enabled: true,
  duplicate_threshold: 0.95,
};
import { CategoriesPage } from "./categories-page";
import { SettingsHome } from "./settings-home";
import { SettingsLayout } from "./settings-layout";
import { SlaPage } from "./sla-page";
import { TeamPage } from "./team-page";

const ME = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a01";
const AGENT = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a02";
const OTHER_ADMIN = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a03";
const INV_PENDING = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a11";
const INV_ACCEPTED = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a12";
const CAT_BILLING = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a21";
const CAT_OLD = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a22";
const NOW = "2026-12-05T10:00:00Z";

function staffMember(overrides: Partial<UserOut>): UserOut {
  return {
    id: AGENT,
    email: "sam@example.test",
    full_name: "Sam Agent",
    role: "agent",
    status: "active",
    last_login_at: null,
    created_at: NOW,
    ...overrides,
  };
}

function invitation(overrides: Partial<InvitationOut>): InvitationOut {
  return {
    id: INV_PENDING,
    email: "new@example.test",
    role: "agent",
    status: "pending",
    invited_by: ME,
    created_at: NOW,
    expires_at: "2026-12-08T10:00:00Z",
    accepted_at: null,
    ...overrides,
  };
}

function problem(status: number, detail: string | null, fieldErrors: ApiError["fieldErrors"] = []) {
  return new ApiError({
    kind: "problem",
    status,
    code: status === 409 ? "conflict" : status === 422 ? "validation-error" : "forbidden",
    title: "Refused",
    detail,
    requestId: "req-7",
    retryAfterSeconds: null,
    fieldErrors,
  });
}

type Handler = (options: ApiRequestOptions, path: string) => unknown;

function fakeApi(routes: Record<string, Handler>) {
  const calls: { key: string; path: string; options: ApiRequestOptions }[] = [];
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const bare = path.split("?")[0];
    const key = `${options.method ?? "GET"} ${bare}`;
    calls.push({ key, path, options });
    const handler = routes[key];
    if (!handler) throw new Error(`unexpected call ${key}`);
    return handler(options, path);
  });
  return { api: api as unknown as ApiFetch, calls };
}

function teamRoutes(state: { staff: UserOut[]; invitations: InvitationOut[] }) {
  return {
    "GET /users": () => ({ items: state.staff, next_cursor: null }),
    "GET /invitations": () => ({ items: state.invitations, next_cursor: null }),
    "GET /roles": () => [
      {
        id: "r1",
        key: "admin",
        name: "Admin",
        is_system: true,
        permissions: ["settings.manage", "users.manage"],
      },
      { id: "r2", key: "agent", name: "Agent", is_system: true, permissions: ["tickets.read.all"] },
      { id: "r3", key: "customer", name: "Customer", is_system: true, permissions: [] },
    ],
  } satisfies Record<string, Handler>;
}

function renderWith(api: ApiFetch, ui: React.ReactNode) {
  return render(<DataProvider api={api}>{ui}</DataProvider>);
}

beforeEach(() => {
  identity.permissions = ["tickets.read.all", "users.manage", "settings.manage"];
  identity.pathname = "/app/settings/team";
  identity.replace.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Settings navigation (P4-T6)", () => {
  const who = (permissions: string[]) => ({ permissions }) as unknown as MeResponse;

  it("shows Settings to anyone holding a settings page's permission, never to agents", () => {
    const labels = (permissions: string[]) =>
      visibleNav(STAFF_NAV, who(permissions)).map((item) => item.label);
    expect(labels(["tickets.read.all"])).toEqual(["Home", "Inbox"]);
    expect(labels(["tickets.read.all", "users.manage", "settings.manage"])).toEqual([
      "Home",
      "Inbox",
      "Settings",
    ]);
    expect(labels(["settings.manage"])).toEqual(["Home", "Settings"]);
  });

  it("lists only the allowed tabs and marks the current one", () => {
    identity.permissions = ["users.manage"];
    renderWith(fakeApi({}).api, <SettingsLayout>content</SettingsLayout>);
    const tabs = within(screen.getByRole("navigation", { name: "Settings" })).getAllByRole("link");
    expect(tabs.map((tab) => [tab.textContent, tab.getAttribute("aria-current")])).toEqual([
      ["Team & invitations", "page"],
    ]);
  });

  it("/app/settings opens the first allowed page, or says there is no access", () => {
    identity.permissions = ["settings.manage"];
    const { unmount } = renderWith(fakeApi({}).api, <SettingsHome />);
    expect(identity.replace).toHaveBeenCalledWith("/app/settings/categories");
    unmount();

    identity.permissions = ["tickets.read.all"];
    identity.replace.mockReset();
    renderWith(fakeApi({}).api, <SettingsHome />);
    expect(screen.getByRole("heading", { name: "No access" })).toBeDefined();
    expect(identity.replace).not.toHaveBeenCalled();
  });
});

describe("TeamPage (P4-T6)", () => {
  function team() {
    return {
      staff: [
        staffMember({ id: AGENT }),
        staffMember({
          id: ME,
          email: "ada@example.test",
          full_name: "Ada Admin",
          role: "admin",
          last_login_at: NOW,
        }),
        staffMember({
          id: OTHER_ADMIN,
          email: "olly@example.test",
          full_name: "Olly Old",
          role: "admin",
          status: "disabled",
        }),
      ],
      invitations: [
        invitation({}),
        invitation({
          id: INV_ACCEPTED,
          email: "joined@example.test",
          status: "accepted",
          invited_by: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4aff",
          accepted_at: NOW,
        }),
      ],
    };
  }

  it("lists staff (active admins first), marks you without actions, and shows invitations and roles", async () => {
    const { api } = fakeApi(teamRoutes(team()));
    renderWith(api, <TeamPage />);
    const rows = await screen.findAllByTestId("staff-row");
    expect(rows.map((row) => row.getAttribute("data-email"))).toEqual([
      "ada@example.test",
      "sam@example.test",
      "olly@example.test",
    ]);
    expect(within(rows[0]).getByText("You")).toBeDefined();
    expect(within(rows[0]).queryAllByRole("button")).toHaveLength(0);
    expect(within(rows[0]).getByText(/Another admin can change your account/)).toBeDefined();
    expect(within(rows[1]).getByRole("button", { name: "Make admin" })).toBeDefined();
    expect(within(rows[1]).getByRole("button", { name: "Disable" })).toBeDefined();
    expect(within(rows[2]).getByText("Disabled")).toBeDefined();
    expect(within(rows[2]).getByRole("button", { name: "Enable" })).toBeDefined();

    const invites = await screen.findAllByTestId("invitation-row");
    expect(within(invites[0]).getByText("Pending")).toBeDefined();
    expect(within(invites[0]).getByText("Ada Admin")).toBeDefined();
    expect(within(invites[0]).getByRole("button", { name: "Revoke" })).toBeDefined();
    expect(within(invites[1]).getByText("Accepted")).toBeDefined();
    expect(within(invites[1]).getByText("A former admin")).toBeDefined();
    expect(within(invites[1]).queryByRole("button")).toBeNull();

    // Customers are not staff: only the two staff roles are explained.
    expect((await screen.findAllByTestId("role")).map((r) => r.textContent)).toEqual([
      expect.stringContaining("Admin · 2 permissions"),
      expect.stringContaining("Agent · 1 permissions"),
    ]);
  });

  it("disables someone after confirming, and refreshes the list", async () => {
    const state = team();
    const { api, calls } = fakeApi({
      ...teamRoutes(state),
      [`PATCH /users/${AGENT}`]: (options) => {
        state.staff = state.staff.map((u) =>
          u.id === AGENT ? { ...u, ...(options.body as Partial<UserOut>) } : u,
        );
        return state.staff.find((u) => u.id === AGENT);
      },
    });
    renderWith(api, <TeamPage />);
    const row = (await screen.findAllByTestId("staff-row"))[1];
    fireEvent.click(within(row).getByRole("button", { name: "Disable" }));
    const dialog = await screen.findByRole("dialog", { name: "Disable Sam Agent?" });
    expect(dialog.textContent).toContain("signed out everywhere");
    fireEvent.click(within(dialog).getByRole("button", { name: "Disable" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.find((c) => c.key === `PATCH /users/${AGENT}`)?.options.body).toEqual({
      status: "disabled",
    });
    await waitFor(() =>
      expect(
        within(screen.getAllByTestId("staff-row")[2]).getByRole("button", { name: "Enable" }),
      ).toBeDefined(),
    );
    expect(screen.getByRole("status").textContent).toBe("Sam Agent is disabled.");
  });

  it("keeps the dialog open with the server's message when a change is refused", async () => {
    const { api } = fakeApi({
      ...teamRoutes(team()),
      [`PATCH /users/${AGENT}`]: () => {
        throw problem(409, "The organisation must keep at least one active admin.");
      },
    });
    renderWith(api, <TeamPage />);
    const row = (await screen.findAllByTestId("staff-row"))[1];
    fireEvent.click(within(row).getByRole("button", { name: "Make admin" }));
    const dialog = await screen.findByRole("dialog", { name: "Make Sam Agent admin?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Make admin" }));
    expect(
      await within(dialog).findByText("The organisation must keep at least one active admin."),
    ).toBeDefined();
    expect(within(dialog).getByText("Request ID: req-7")).toBeDefined();
    expect(screen.getByRole("dialog")).toBe(dialog);
  });

  it("invites with checks; without email it shows the link once", async () => {
    const created: InvitationCreated = {
      ...invitation({ id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a13", email: "pat@example.test" }),
      role: "admin",
      accept_url: "http://localhost:3000/invitations/accept#token=abc",
      email_sent: false,
    };
    const { api, calls } = fakeApi({
      ...teamRoutes(team()),
      "POST /invitations": () => created,
    });
    renderWith(api, <TeamPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Invite" }));
    const form = await screen.findByRole("form", { name: "Invite a team member" });
    fireEvent.click(within(form).getByRole("button", { name: "Send invitation" }));
    expect(await within(form).findByText("Enter an email address.")).toBeDefined();
    expect(calls.some((c) => c.key === "POST /invitations")).toBe(false);

    fireEvent.change(within(form).getByLabelText("Email"), {
      target: { value: " pat@example.test " },
    });
    fireEvent.change(within(form).getByLabelText("Role"), { target: { value: "admin" } });
    fireEvent.click(within(form).getByRole("button", { name: "Send invitation" }));
    const done = await screen.findByTestId("invitation-created");
    expect(calls.find((c) => c.key === "POST /invitations")?.options.body).toEqual({
      email: "pat@example.test",
      role: "admin",
    });
    expect(done.textContent).toContain("Email is not set up on this server");
    expect((within(done).getByLabelText("Invitation link") as HTMLInputElement).value).toBe(
      created.accept_url,
    );
    // The list is refreshed after the invitation is created.
    await waitFor(() =>
      expect(calls.filter((c) => c.key === "GET /invitations").length).toBeGreaterThan(1),
    );
  });

  it("shows a refused invitation's message", async () => {
    const { api } = fakeApi({
      ...teamRoutes(team()),
      "POST /invitations": () => {
        throw problem(409, "A user with this email already exists in this organisation.");
      },
    });
    renderWith(api, <TeamPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Invite" }));
    const form = await screen.findByRole("form", { name: "Invite a team member" });
    fireEvent.change(within(form).getByLabelText("Email"), {
      target: { value: "sam@example.test" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Send invitation" }));
    expect(
      await within(form).findByText("A user with this email already exists in this organisation."),
    ).toBeDefined();
  });

  it("revokes a pending invitation after confirming", async () => {
    const state = team();
    const { api, calls } = fakeApi({
      ...teamRoutes(state),
      [`DELETE /invitations/${INV_PENDING}`]: () => {
        state.invitations = state.invitations.filter((i) => i.id !== INV_PENDING);
        return undefined;
      },
    });
    renderWith(api, <TeamPage />);
    const row = (await screen.findAllByTestId("invitation-row"))[0];
    fireEvent.click(within(row).getByRole("button", { name: "Revoke" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Revoke the invitation for new@example.test?",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(screen.getAllByTestId("invitation-row")).toHaveLength(1));
    expect(calls.some((c) => c.key === `DELETE /invitations/${INV_PENDING}`)).toBe(true);
  });

  it("shows errors with retry and an empty invitations state", async () => {
    let fail = true;
    const { api } = fakeApi({
      ...teamRoutes({ staff: [], invitations: [] }),
      "GET /users": () => {
        if (fail) throw new Error("network down");
        return { items: [staffMember({})], next_cursor: null };
      },
    });
    renderWith(api, <TeamPage />);
    const error = await screen.findByTestId("error-state", {}, { timeout: 4000 });
    expect(within(error).getByText("Could not load the team")).toBeDefined();
    expect(await screen.findByText("No invitations yet")).toBeDefined();
    fail = false;
    fireEvent.click(within(error).getByRole("button", { name: /try again/i }));
    expect(await screen.findByTestId("staff-row")).toBeDefined();
  });
});

describe("CategoriesPage (P4-T6)", () => {
  function categories(): CategoryOut[] {
    return [
      { id: CAT_OLD, key: "legacy", name: "Legacy", is_active: false },
      { id: CAT_BILLING, key: "billing", name: "Billing", is_active: true },
    ];
  }

  function categoryRoutes(state: { categories: CategoryOut[] }): Record<string, Handler> {
    const patch: Handler = (options, path) => {
      const id = path.split("/").pop();
      state.categories = state.categories.map((c) =>
        c.id === id ? { ...c, ...(options.body as Partial<CategoryOut>) } : c,
      );
      return state.categories.find((c) => c.id === id);
    };
    return {
      "GET /ticket-categories": () => state.categories,
      [`PATCH /ticket-categories/${CAT_BILLING}`]: patch,
      [`PATCH /ticket-categories/${CAT_OLD}`]: patch,
    };
  }

  it("lists active categories first with their key and status", async () => {
    const { api } = fakeApi(categoryRoutes({ categories: categories() }));
    renderWith(api, <CategoriesPage />);
    const rows = await screen.findAllByTestId("category-row");
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^Billingbilling.*Active.*Deactivate/),
      expect.stringMatching(/^Legacylegacy.*Inactive.*Reactivate/),
    ]);
  });

  it("adds a category with the suggested key, or one the admin typed", async () => {
    const state = { categories: categories() };
    const { api, calls } = fakeApi({
      ...categoryRoutes(state),
      "POST /ticket-categories": (options) => {
        const body = options.body as { key: string; name: string };
        const created = { id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a23", ...body, is_active: true };
        state.categories = [...state.categories, created];
        return created;
      },
    });
    renderWith(api, <CategoriesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New category" }));
    let form = await screen.findByRole("form", { name: "New category" });
    fireEvent.change(within(form).getByLabelText("Name"), {
      target: { value: "Returns & Refunds" },
    });
    expect((within(form).getByLabelText("Key") as HTMLInputElement).value).toBe("returns_refunds");
    fireEvent.click(within(form).getByRole("button", { name: "Add category" }));
    await waitFor(() => expect(screen.getAllByTestId("category-row")).toHaveLength(3));
    expect(calls.find((c) => c.key === "POST /ticket-categories")?.options.body).toEqual({
      name: "Returns & Refunds",
      key: "returns_refunds",
    });
    expect(screen.getByRole("status").textContent).toBe("Returns & Refunds added.");

    fireEvent.click(screen.getByRole("button", { name: "New category" }));
    form = await screen.findByRole("form", { name: "New category" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Shipping" } });
    fireEvent.change(within(form).getByLabelText("Key"), { target: { value: "Ship-It" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add category" }));
    expect(
      await within(form).findByText(/lowercase letters, digits and underscores/),
    ).toBeDefined();
    fireEvent.change(within(form).getByLabelText("Key"), { target: { value: "delivery" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add category" }));
    await waitFor(() => expect(screen.getAllByTestId("category-row")).toHaveLength(4));
    expect(calls.filter((c) => c.key === "POST /ticket-categories")[1].options.body).toEqual({
      name: "Shipping",
      key: "delivery",
    });
  });

  it("shows a duplicate key refusal inside the dialog", async () => {
    const { api } = fakeApi({
      ...categoryRoutes({ categories: categories() }),
      "POST /ticket-categories": () => {
        throw problem(409, "A category with this key already exists.");
      },
    });
    renderWith(api, <CategoriesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New category" }));
    const form = await screen.findByRole("form", { name: "New category" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Billing" } });
    fireEvent.click(within(form).getByRole("button", { name: "Add category" }));
    expect(await within(form).findByText("A category with this key already exists.")).toBeDefined();
  });

  it("renames a category (the key stays) and deactivates and reactivates one", async () => {
    const state = { categories: categories() };
    const { api, calls } = fakeApi(categoryRoutes(state));
    renderWith(api, <CategoriesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Rename Billing" }));
    const form = await screen.findByRole("form", { name: "Rename category" });
    expect(form.textContent).toContain("Key: billing (never changes)");
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Payments" } });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Payments")).toBeDefined();
    expect(
      calls.find((c) => c.key === `PATCH /ticket-categories/${CAT_BILLING}`)?.options.body,
    ).toEqual({ name: "Payments" });

    fireEvent.click(screen.getByRole("button", { name: "Deactivate Payments" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Reactivate Payments" })).toBeDefined(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Reactivate Legacy" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Deactivate Legacy" })).toBeDefined(),
    );
    expect(
      calls
        .filter((c) => c.key.startsWith("PATCH"))
        .map((c) => [c.path.split("/").pop(), c.options.body]),
    ).toEqual([
      [CAT_BILLING, { name: "Payments" }],
      [CAT_BILLING, { is_active: false }],
      [CAT_OLD, { is_active: true }],
    ]);
  });

  it("shows the empty state", async () => {
    const { api } = fakeApi(categoryRoutes({ categories: [] }));
    renderWith(api, <CategoriesPage />);
    expect(await screen.findByText("No categories yet")).toBeDefined();
  });
});

describe("AiSettingsPage (P5-T8)", () => {
  it("is a settings tab for settings.manage", () => {
    identity.permissions = ["settings.manage"];
    identity.pathname = "/app/settings/ai";
    renderWith(fakeApi({}).api, <SettingsLayout>content</SettingsLayout>);
    const tabs = within(screen.getByRole("navigation", { name: "Settings" })).getAllByRole("link");
    expect(tabs.map((tab) => [tab.textContent, tab.getAttribute("aria-current")])).toEqual([
      ["Categories", null],
      ["SLA policies", null],
      ["AI triage", "page"],
    ]);
  });

  it("shows the saved settings, checks the threshold and saves both", async () => {
    const { api, calls } = fakeApi({
      "GET /ai-settings": () => SAVED_AI,
      "PATCH /ai-settings": (options) => options.body,
    });
    renderWith(api, <AiSettingsPage />);
    const auto = await screen.findByLabelText("Set categories automatically");
    const threshold = screen.getByLabelText("Confidence threshold (%)");
    expect((auto as HTMLInputElement).checked).toBe(false);
    expect((threshold as HTMLInputElement).value).toBe("60");

    fireEvent.change(threshold, { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Enter a whole number from 50 to 99.")).toBeDefined();
    expect(calls.some((call) => call.key === "PATCH /ai-settings")).toBe(false);

    fireEvent.change(threshold, { target: { value: "75" } });
    fireEvent.click(auto);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved.")).toBeDefined();
    const patch = calls.find((call) => call.key === "PATCH /ai-settings");
    expect(patch?.options.body).toEqual({
      auto_apply_ai_category: true,
      ai_confidence_threshold: 0.75,
      duplicate_suggestions_enabled: true,
      duplicate_threshold: 0.95,
    });
  });

  it("changes the possible-duplicate hints and says the default is not validated", async () => {
    const { api, calls } = fakeApi({
      "GET /ai-settings": () => SAVED_AI,
      "PATCH /ai-settings": (options) => options.body,
    });
    renderWith(api, <AiSettingsPage />);
    const duplicate = await screen.findByLabelText("Possible-duplicate similarity (%)");
    expect((duplicate as HTMLInputElement).value).toBe("95");
    expect(screen.getByTestId("duplicate-threshold-help").textContent).toContain(
      "not a validated value",
    );

    fireEvent.change(duplicate, { target: { value: "60" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Enter a whole number from 70 to 99.")).toBeDefined();
    expect(calls.some((call) => call.key === "PATCH /ai-settings")).toBe(false);

    fireEvent.change(duplicate, { target: { value: "90" } });
    fireEvent.click(screen.getByLabelText("Show “Possible duplicate” hints"));
    expect((duplicate as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved.")).toBeDefined();
    const patch = calls.find((call) => call.key === "PATCH /ai-settings");
    expect(patch?.options.body).toMatchObject({
      duplicate_suggestions_enabled: false,
      duplicate_threshold: 0.9,
    });
  });

  it("shows an error with a retry when the settings cannot be loaded", async () => {
    const { api } = fakeApi({
      "GET /ai-settings": () => {
        throw problem(403, "Forbidden");
      },
    });
    renderWith(api, <AiSettingsPage />);
    expect((await screen.findByTestId("error-state")).textContent).toContain(
      "Could not load the AI settings",
    );
  });
});

describe("SlaPage (P9-T1)", () => {
  const POLICY = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a31";

  function policies(): SlaPolicy[] {
    return [
      {
        id: POLICY,
        name: "Standard",
        priority: "medium",
        category_id: null,
        first_response_minutes: 240,
        resolution_minutes: 2880,
        is_active: true,
        created_at: NOW,
        updated_at: NOW,
      },
      {
        id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a32",
        name: "Urgent billing",
        priority: "high",
        category_id: CAT_BILLING,
        first_response_minutes: 30,
        resolution_minutes: 480,
        is_active: false,
        created_at: NOW,
        updated_at: NOW,
      },
    ];
  }

  function routes(state: { policies: SlaPolicy[] }): Record<string, Handler> {
    return {
      "GET /sla-policies": () => state.policies,
      "GET /ticket-categories": () => [
        { id: CAT_BILLING, key: "billing", name: "Billing", is_active: true },
      ],
      [`PATCH /sla-policies/${POLICY}`]: (options) => {
        state.policies = state.policies.map((p) =>
          p.id === POLICY ? { ...p, ...(options.body as Partial<SlaPolicy>) } : p,
        );
        return state.policies.find((p) => p.id === POLICY);
      },
      "POST /sla-policies": (options) => {
        const created = {
          ...(options.body as SlaPolicy),
          id: "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a33",
          is_active: true,
          created_at: NOW,
          updated_at: NOW,
        };
        state.policies = [...state.policies, created];
        return created;
      },
    };
  }

  it("is a settings tab for settings.manage", () => {
    identity.permissions = ["settings.manage"];
    identity.pathname = "/app/settings/sla";
    renderWith(fakeApi({}).api, <SettingsLayout>content</SettingsLayout>);
    const tabs = within(screen.getByRole("navigation", { name: "Settings" })).getAllByRole("link");
    expect(tabs.map((tab) => tab.textContent)).toContain("SLA policies");
  });

  it("lists policies with their target and readable times", async () => {
    const { api } = fakeApi(routes({ policies: policies() }));
    renderWith(api, <SlaPage />);
    const rows = await screen.findAllByTestId("sla-row");
    await waitFor(() => expect(rows[1].textContent).toContain("High · Billing"));
    expect(rows[0].textContent).toMatch(/^StandardMedium · Any category4 h2 d.*Active.*Deactivate/);
    expect(rows[1].textContent).toMatch(/30 min8 h.*Inactive.*Reactivate/);
  });

  it("adds a policy after checking the times, and edits and deactivates one", async () => {
    const state = { policies: policies() };
    const { api, calls } = fakeApi(routes(state));
    renderWith(api, <SlaPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New policy" }));
    const form = await screen.findByRole("form", { name: "New SLA policy" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "Critical" } });
    fireEvent.change(within(form).getByLabelText("Priority"), { target: { value: "critical" } });
    fireEvent.change(within(form).getByLabelText("First response (minutes)"), {
      target: { value: "60" },
    });
    fireEvent.change(within(form).getByLabelText("Resolution (minutes)"), {
      target: { value: "60" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Add policy" }));
    expect(
      await within(form).findByText("Must be longer than the first response time."),
    ).toBeTruthy();
    expect(calls.some((c) => c.key === "POST /sla-policies")).toBe(false);
    fireEvent.change(within(form).getByLabelText("Resolution (minutes)"), {
      target: { value: "480" },
    });
    expect(within(form).getByText("= 8 h")).toBeTruthy();
    fireEvent.click(within(form).getByRole("button", { name: "Add policy" }));
    await waitFor(() => expect(screen.getAllByTestId("sla-row")).toHaveLength(3));
    expect(calls.find((c) => c.key === "POST /sla-policies")?.options.body).toEqual({
      name: "Critical",
      priority: "critical",
      category_id: null,
      first_response_minutes: 60,
      resolution_minutes: 480,
    });
    expect(screen.getByRole("status").textContent).toBe("Critical added.");

    fireEvent.click(screen.getByRole("button", { name: "Edit Standard" }));
    const edit = await screen.findByRole("form", { name: "Edit SLA policy" });
    expect(within(edit).queryByLabelText("Priority")).toBeNull(); // the target never changes
    fireEvent.change(within(edit).getByLabelText("First response (minutes)"), {
      target: { value: "120" },
    });
    fireEvent.click(within(edit).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Standard saved."));
    expect(calls.find((c) => c.key === `PATCH /sla-policies/${POLICY}`)?.options.body).toEqual({
      name: "Standard",
      first_response_minutes: 120,
      resolution_minutes: 2880,
    });

    fireEvent.click(screen.getByRole("button", { name: "Deactivate Standard" }));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe("Standard is inactive."),
    );
  });

  it("shows the empty state", async () => {
    const { api } = fakeApi(routes({ policies: [] }));
    renderWith(api, <SlaPage />);
    expect(await screen.findByText("No SLA policies yet")).toBeTruthy();
  });
});
