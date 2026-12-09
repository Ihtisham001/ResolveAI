import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const identity = vi.hoisted(() => ({ permissions: [] as string[] }));

vi.mock("@/components/shell/session-guard", () => ({
  useMe: () => ({
    user: { id: "me", email: "ada@example.test", full_name: "Ada Admin", role: "admin" },
    organization: { id: "o1", slug: "acme", name: "Acme" },
    permissions: identity.permissions,
    session_id: "s",
  }),
}));
vi.mock("@/lib/auth/session-provider", () => ({ useSessionManager: () => ({}) }));

import { DataProvider } from "@/components/data/query-provider";
import type { ApiFetch, ApiRequestOptions } from "@/lib/api/client";
import type { WorkloadRow } from "@/lib/api/types";
import { notificationLead } from "@/lib/notifications/format";
import { capacityProblem } from "@/lib/settings/workload";

import { WorkloadPage } from "./workload-page";

const AGENT = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a02";
const BILLING = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a21";
const ADMIN_PERMISSIONS = ["tickets.assign.any", "users.manage", "settings.manage"];

function rows(): WorkloadRow[] {
  return [
    {
      user_id: AGENT,
      full_name: "Alex Agent",
      role: "agent",
      has_profile: true,
      is_available: true,
      max_open_tickets: 3,
      open_tickets: 3,
      at_risk: 1,
      breached: 2,
      skills: [{ category_id: BILLING, proficiency: 4 }],
    },
  ];
}

function fakeApi() {
  const calls: { key: string; body: unknown }[] = [];
  let enabled = false;
  const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
    const key = `${options.method ?? "GET"} ${path}`;
    calls.push({ key, body: options.body });
    if (key === "GET /workload") return rows();
    if (key === "GET /ticket-categories")
      return [{ id: BILLING, key: "billing", name: "Billing", is_active: true }];
    if (key === "GET /assignment-settings") return { auto_assign_enabled: enabled };
    if (key === "PATCH /assignment-settings") {
      enabled = (options.body as { auto_assign_enabled: boolean }).auto_assign_enabled;
      return { auto_assign_enabled: enabled };
    }
    if (key === `PUT /agents/${AGENT}/profile`)
      return { ...rows()[0], ...(options.body as object) };
    throw new Error(`unexpected call ${key}`);
  });
  return { api: api as unknown as ApiFetch, calls };
}

describe("WorkloadPage (P9-T3)", () => {
  it("shows load against capacity with SLA risk, and full people stand out", async () => {
    identity.permissions = ["tickets.assign.any"];
    const { api, calls } = fakeApi();
    render(
      <DataProvider api={api}>
        <WorkloadPage />
      </DataProvider>,
    );
    const row = await screen.findByTestId("workload-row");
    await waitFor(() => expect(row.textContent).toContain("Billing"));
    expect(row.textContent).toMatch(/Alex Agent.*Available.*3 \/ 3full12Billing/);
    // Without settings.manage or users.manage: no switch, no edit button, no settings call.
    expect(screen.queryByLabelText("Assign new tickets automatically")).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit Alex Agent" })).toBeNull();
    expect(calls.some((c) => c.key === "GET /assignment-settings")).toBe(false);
  });

  it("turns auto-assignment on and saves a profile with skills", async () => {
    identity.permissions = ADMIN_PERMISSIONS;
    const { api, calls } = fakeApi();
    render(
      <DataProvider api={api}>
        <WorkloadPage />
      </DataProvider>,
    );
    fireEvent.click(await screen.findByLabelText("Assign new tickets automatically"));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe("Auto-assignment is on."),
    );

    fireEvent.click(screen.getByRole("button", { name: "Edit Alex Agent" }));
    const form = await screen.findByRole("form", { name: "Assignment settings for Alex Agent" });
    fireEvent.change(within(form).getByLabelText("Capacity (open tickets)"), {
      target: { value: "0" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await within(form).findByText("Must be between 1 and 500.")).toBeTruthy();
    fireEvent.change(within(form).getByLabelText("Capacity (open tickets)"), {
      target: { value: "8" },
    });
    fireEvent.change(within(form).getByLabelText("Billing proficiency"), {
      target: { value: "5" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Alex Agent saved."));
    expect(calls.find((c) => c.key === `PUT /agents/${AGENT}/profile`)?.body).toEqual({
      max_open_tickets: 8,
      is_available: true,
      skills: [{ category_id: BILLING, proficiency: 5 }],
    });
  });
});

describe("helpers", () => {
  it("checks capacity and words an automatic assignment", () => {
    expect(capacityProblem("12")).toBeNull();
    expect(capacityProblem("501")).toBe("Must be between 1 and 500.");
    expect(capacityProblem("ten")).toBe("Enter a whole number.");
    expect(notificationLead({ type: "ticket_assigned", actor: null })).toBe("You were assigned");
    expect(notificationLead({ type: "sla_breached", actor: null })).toBe("SLA breached on");
  });
});
