import { describe, expect, it, vi } from "vitest";

import { ApiError, type ApiFetch, type ApiRequestOptions } from "@/lib/api/client";
import type { StaffTicket, TicketEvent } from "@/lib/api/types";

import { workspaceApi } from "./api";
import {
  assignmentActions,
  csatSummary,
  describeEvent,
  escalationReasonProblem,
  filterStaff,
  isConflict,
  mayEscalate,
  mayPickAssignee,
  mayReplyPublicly,
  nameBook,
} from "./format";

const ME = { id: "u-me" };
const OTHER = { id: "u-other", full_name: "Sam Staff" };
const TICKET_ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const CATEGORY = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a51";

function event(overrides: Partial<TicketEvent>): TicketEvent {
  return {
    id: "e1",
    ticket_id: TICKET_ID,
    event_type: "created",
    actor_type: "user",
    actor: { id: "u-me", full_name: "Alex Agent" },
    from_value: null,
    to_value: null,
    metadata: {},
    created_at: "2026-12-04T10:00:00Z",
    ...overrides,
  };
}

const NAMES = nameBook(
  ME,
  { assignee: OTHER },
  [event({ actor: { id: "u-cust", full_name: "Cara Customer" } })],
  [{ id: CATEGORY, name: "Billing" }],
);

function line(overrides: Partial<TicketEvent>): string {
  const view = describeEvent(event(overrides), NAMES);
  return `${view.actor} ${view.summary}${view.detail ? ` (${view.detail})` : ""}`;
}

describe("describeEvent", () => {
  it("words status changes, with the reason and who triggered them", () => {
    expect(
      line({
        event_type: "status_changed",
        from_value: { status: "open" },
        to_value: { status: "in_progress" },
        metadata: { reason: "Looking into it" },
      }),
    ).toBe("You changed the status from Open to In progress (Looking into it)");
    expect(
      line({
        event_type: "status_changed",
        actor: { id: "u-cust", full_name: "Cara Customer" },
        from_value: { status: "pending" },
        to_value: { status: "in_progress" },
        metadata: { trigger: "customer_reply" },
      }),
    ).toBe("Cara Customer replied, which moved the status from Pending to In progress");
    expect(
      line({
        event_type: "status_changed",
        actor: { id: "u-cust", full_name: "Cara Customer" },
        metadata: { trigger: "customer_confirmed" },
      }),
    ).toBe("Cara Customer confirmed the resolution, which closed the ticket");
  });

  it("words AI category changes: the AI applying one, and an agent accepting one (P5-T8)", () => {
    expect(
      line({
        event_type: "category_changed",
        actor_type: "ai",
        actor: null,
        from_value: { category_id: null, source: null },
        to_value: { category_id: CATEGORY, source: "ai" },
      }),
    ).toBe("AI changed the category from none to Billing");
    expect(
      line({
        event_type: "category_changed",
        from_value: { category_id: null },
        to_value: { category_id: CATEGORY, source: "ai" },
        metadata: { analysis_id: "a1", accepted_suggestion: true },
      }),
    ).toBe("You applied the AI's suggested category, from none to Billing");
  });

  it("words an agent accepting the recommended priority (P6-T4)", () => {
    expect(
      line({
        event_type: "priority_changed",
        from_value: { priority: "medium", source: "default" },
        to_value: { priority: "high", source: "ai" },
        metadata: { accepted_suggestion: true, rules_version: "priority-rules-v1" },
      }),
    ).toBe("You applied the recommended priority, from Medium to High");
  });

  it("words ticket links on both tickets and rejected duplicate hints (P6-T3)", () => {
    const metadata = { other_reference: "ACME-000007", link_type: "duplicate" };
    expect(line({ event_type: "ticket_linked", metadata })).toBe(
      "You linked this ticket to ACME-000007 as a duplicate",
    );
    expect(
      line({ event_type: "ticket_linked", metadata: { ...metadata, link_type: "related" } }),
    ).toBe("You linked this ticket to ACME-000007 as related");
    expect(line({ event_type: "ticket_unlinked", metadata })).toBe(
      "You removed the duplicate link to ACME-000007",
    );
    expect(line({ event_type: "duplicate_suggestion_rejected", metadata })).toBe(
      "You marked ACME-000007 as not a duplicate",
    );
    expect(line({ event_type: "ticket_linked", metadata: {} })).toBe(
      "You linked this ticket to another ticket as a duplicate",
    );
  });

  it("words priority and category changes with names, not ids", () => {
    expect(
      line({
        event_type: "priority_changed",
        from_value: { priority: "medium" },
        to_value: { priority: "critical" },
      }),
    ).toBe("You changed the priority from Medium to Critical");
    expect(
      line({
        event_type: "category_changed",
        from_value: { category_id: null },
        to_value: { category_id: CATEGORY },
      }),
    ).toBe("You changed the category from none to Billing");
    expect(
      line({
        event_type: "category_changed",
        from_value: { category_id: CATEGORY },
        to_value: { category_id: "gone" },
      }),
    ).toBe("You changed the category from Billing to a removed category");
  });

  it("words assignment: taking, assigning, unassigning, unknown people", () => {
    expect(line({ event_type: "assigned", to_value: { assignee_id: "u-me" } })).toBe(
      "You took the ticket",
    );
    expect(
      line({
        event_type: "assigned",
        actor: OTHER,
        from_value: { assignee_id: null },
        to_value: { assignee_id: "u-me" },
      }),
    ).toBe("Sam Staff assigned the ticket to you");
    expect(line({ event_type: "assigned", to_value: { assignee_id: "u-unknown" } })).toBe(
      "You assigned the ticket to a team member",
    );
    expect(
      line({
        event_type: "assigned",
        from_value: { assignee_id: "u-other" },
        to_value: { assignee_id: null },
      }),
    ).toBe("You unassigned Sam Staff");
  });

  it("words escalation, reopening, feedback, unknown types and system actors", () => {
    expect(line({ event_type: "escalated", metadata: { reason: "Charged twice" } })).toBe(
      "You escalated the ticket (Charged twice)",
    );
    expect(line({ event_type: "reopened" })).toBe("You reopened the ticket");
    expect(line({ event_type: "feedback_submitted", to_value: { rating: 4 } })).toBe(
      "You rated the support 4/5",
    );
    expect(line({ event_type: "sla_breached", actor: null })).toBe("System sla breached");
  });

  it("never shows raw values it does not recognise", () => {
    expect(
      line({
        event_type: "status_changed",
        from_value: { status: "<img>" },
        to_value: null,
      }),
    ).toBe("You changed the status from unknown to unknown");
  });
});

describe("assignmentActions", () => {
  const agent = ["tickets.read.all", "tickets.update", "tickets.assign.self"];
  const admin = [...agent, "tickets.assign.any"];
  const at = (assignee: { id: string; full_name: string } | null, status = "open") =>
    ({ assignee, status }) as Pick<StaffTicket, "assignee" | "status">;

  it("agents take unassigned tickets and release their own only", () => {
    expect(assignmentActions(at(null), ME, agent)).toEqual({ take: true, release: false });
    expect(assignmentActions(at({ id: "u-me", full_name: "Me" }), ME, agent)).toEqual({
      take: false,
      release: true,
    });
    expect(assignmentActions(at(OTHER), ME, agent)).toEqual({ take: false, release: false });
  });

  it("admins may take or release anyone's ticket", () => {
    expect(assignmentActions(at(OTHER), ME, admin)).toEqual({ take: true, release: true });
  });

  it("nothing on closed tickets or without the permission", () => {
    expect(assignmentActions(at(null, "closed"), ME, admin)).toEqual({
      take: false,
      release: false,
    });
    expect(assignmentActions(at(null), ME, ["tickets.read.all"])).toEqual({
      take: false,
      release: false,
    });
  });
});

describe("assigning others and escalating (P4-T3)", () => {
  const agent = ["tickets.read.all", "tickets.update", "tickets.assign.self", "tickets.escalate"];
  const admin = [...agent, "tickets.assign.any", "users.manage"];

  it("the picker needs assign.any and users.manage, and an open ticket", () => {
    expect(mayPickAssignee({ status: "open" }, admin)).toBe(true);
    expect(mayPickAssignee({ status: "escalated" }, admin)).toBe(true);
    expect(mayPickAssignee({ status: "closed" }, admin)).toBe(false);
    expect(mayPickAssignee({ status: "open" }, agent)).toBe(false);
    expect(mayPickAssignee({ status: "open" }, [...agent, "tickets.assign.any"])).toBe(false);
    expect(mayPickAssignee({ status: "open" }, [...agent, "users.manage"])).toBe(false);
  });

  it("escalation follows the server's can_escalate and the permission", () => {
    expect(mayEscalate({ can_escalate: true }, agent)).toBe(true);
    expect(mayEscalate({ can_escalate: false }, admin)).toBe(false);
    expect(mayEscalate({ can_escalate: true }, ["tickets.read.all"])).toBe(false);
  });

  it("a reason is required, trimmed, and at most 1,000 characters", () => {
    expect(escalationReasonProblem("  ")).toBe("Give a reason for the escalation.");
    expect(escalationReasonProblem(` ${"x".repeat(1000)} `)).toBeNull();
    expect(escalationReasonProblem("x".repeat(1001))).toBe(
      "Keep the reason to 1,000 characters or fewer.",
    );
  });

  it("filters staff by name or email, any case, keeping the order", () => {
    const staff = [
      { full_name: "Avery Agent", email: "avery@example.test" },
      { full_name: "Sam Staff", email: "sam@support.test" },
    ];
    expect(filterStaff(staff, "")).toEqual(staff);
    expect(filterStaff(staff, " sam ")).toEqual([staff[1]]);
    expect(filterStaff(staff, "EXAMPLE")).toEqual([staff[0]]);
    expect(filterStaff(staff, "a")).toEqual(staff);
    expect(filterStaff(staff, "zed")).toEqual([]);
  });
});

describe("small rules", () => {
  it("public replies stop when the ticket is closed", () => {
    expect(mayReplyPublicly("resolved")).toBe(true);
    expect(mayReplyPublicly("closed")).toBe(false);
  });

  it("only 409 is a conflict", () => {
    const problem = (status: number) =>
      new ApiError({
        kind: "problem",
        status,
        code: "conflict",
        title: "Conflict",
        detail: null,
        requestId: null,
        retryAfterSeconds: null,
        fieldErrors: [],
      });
    expect(isConflict(problem(409))).toBe(true);
    expect(isConflict(problem(422))).toBe(false);
    expect(isConflict(new Error("x"))).toBe(false);
  });
});

describe("workspaceApi", () => {
  function recorder(answer: unknown = {}) {
    const calls: { path: string; options: ApiRequestOptions }[] = [];
    const api = vi.fn(async (path: string, options: ApiRequestOptions = {}) => {
      calls.push({ path, options });
      return answer;
    }) as unknown as ApiFetch;
    return { api, calls };
  }
  const ticket = { id: TICKET_ID, version: 7 } as StaffTicket;

  it("reads a customer's profile and latest tickets by id only (P4-T3b)", async () => {
    const { api, calls } = recorder();
    const customer = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a88";
    await workspaceApi.getCustomer(api, customer);
    await workspaceApi.customerTickets(api, customer, 6);
    expect(calls.map((call) => call.path)).toEqual([
      `/customers/${customer}`,
      `/tickets?customer_id=${customer}&limit=6`,
    ]);
    expect(() => workspaceApi.getCustomer(api, "../users")).toThrow(TypeError);
    expect(() => workspaceApi.customerTickets(api, "x&assignee_id=me", 6)).toThrow(TypeError);
    expect(calls).toHaveLength(2);
  });

  it("sends the version the page saw as If-Match on every change", async () => {
    const { api, calls } = recorder();
    await workspaceApi.changeStatus(api, ticket, "resolved");
    await workspaceApi.update(api, ticket, { priority: "high" });
    await workspaceApi.assign(api, ticket, "me");
    expect(calls.map((call) => [call.options.method, call.path, call.options.body])).toEqual([
      ["POST", `/tickets/${TICKET_ID}/status`, { status: "resolved" }],
      ["PATCH", `/tickets/${TICKET_ID}`, { priority: "high" }],
      ["POST", `/tickets/${TICKET_ID}/assign`, { assignee_id: "me" }],
    ]);
    for (const call of calls) expect(call.options.headers).toEqual({ "If-Match": '"7"' });
  });

  it("assigns a colleague by id and escalates with a reason, both with If-Match", async () => {
    const { api, calls } = recorder();
    const colleague = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a77";
    await workspaceApi.assign(api, ticket, colleague);
    await workspaceApi.escalate(api, ticket, "Charged twice");
    expect(calls.map((call) => [call.path, call.options.body, call.options.headers])).toEqual([
      [`/tickets/${TICKET_ID}/assign`, { assignee_id: colleague }, { "If-Match": '"7"' }],
      [`/tickets/${TICKET_ID}/escalate`, { reason: "Charged twice" }, { "If-Match": '"7"' }],
    ]);
    expect(() => workspaceApi.assign(api, ticket, "../users")).toThrow(TypeError);
    expect(calls).toHaveLength(2);
  });

  it("refuses ids that are not UUIDs before any request", async () => {
    const { api, calls } = recorder();
    expect(() => workspaceApi.getTicket(api, "../users")).toThrow(TypeError);
    expect(() => workspaceApi.downloadAttachment(api, "x")).toThrow(TypeError);
    expect(calls).toHaveLength(0);
  });

  it("reads every page of messages and events", async () => {
    const paths: string[] = [];
    const api = vi.fn(async (path: string) => {
      paths.push(path);
      return path.includes("cursor=")
        ? { items: [{ id: "2" }], next_cursor: null }
        : { items: [{ id: "1" }], next_cursor: "c2" };
    }) as unknown as ApiFetch;
    expect((await workspaceApi.listMessages(api, TICKET_ID)).map((m) => m.id)).toEqual(["1", "2"]);
    expect(paths[0]).toBe(`/tickets/${TICKET_ID}/messages?limit=100`);
    expect(paths[1]).toContain("cursor=c2");
  });
});

describe("csatSummary (P4-T3b, PRD §6)", () => {
  it("is the share of ratings at 4 or 5, with the mean and the count", () => {
    expect(csatSummary({ ratings: 2, satisfied: 1, average: 3.5 })).toEqual({
      percent: "50%",
      detail: "1 of 2 ratings at 4 or 5 · average 3.5 / 5",
    });
    expect(csatSummary({ ratings: 3, satisfied: 2, average: 4.33 })).toEqual({
      percent: "67%",
      detail: "2 of 3 ratings at 4 or 5 · average 4.3 / 5",
    });
    expect(csatSummary({ ratings: 1, satisfied: 1, average: 5 })?.detail).toBe(
      "1 of 1 rating at 4 or 5 · average 5.0 / 5",
    );
  });

  it("is null without ratings", () => {
    expect(csatSummary({ ratings: 0, satisfied: 0, average: null })).toBeNull();
  });
});
