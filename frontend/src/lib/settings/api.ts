/**
 * Admin settings API calls (P4-T6): staff, invitations and ticket categories. Like the other
 * modules', every call goes through an `ApiFetch` from the caller, so tokens never pass through
 * here, and the backend decides what is allowed (`users.manage`, `settings.manage`).
 */

import type { ApiFetch } from "@/lib/api/client";
import type {
  AiSettings,
  AiSettingsUpdate,
  CategoryCreate,
  CategoryOut,
  CategoryUpdate,
  AgentProfileUpdate,
  AssignmentSettings,
  SlaPolicy,
  SlaPolicyCreate,
  SlaPolicyUpdate,
  WorkloadRow,
  InvitationCreated,
  InvitationOut,
  RoleOut,
  StaffRole,
  UserOut,
  UserUpdate,
} from "@/lib/api/types";
import { isUuid } from "@/lib/inbox/query";

const PAGE_SIZE = 100; // the API's maximum
const MAX_PAGES = 10; // 1,000 entries: far beyond one support team

/** Every page of a keyset-paginated list, in the server's order. */
async function allPages<T>(api: ApiFetch, path: string): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
    if (cursor) params.set("cursor", cursor);
    const body: { items: T[]; next_cursor: string | null } = await api(
      `${path}?${params.toString()}`,
    );
    items.push(...body.items);
    cursor = body.next_cursor;
    if (!cursor) break;
  }
  return items;
}

function idPath(base: string, id: string): string {
  if (!isUuid(id)) throw new TypeError("not an id");
  return `${base}/${id}`;
}

export const settingsApi = {
  /** All staff (agents and admins, active and disabled), sorted by name. */
  async staff(api: ApiFetch): Promise<UserOut[]> {
    const users = await allPages<UserOut>(api, "/users");
    return users.sort((a, b) => a.full_name.localeCompare(b.full_name));
  },

  roles: (api: ApiFetch) => api<RoleOut[]>("/roles"),

  updateUser: (api: ApiFetch, userId: string, changes: UserUpdate) =>
    api<UserOut>(idPath("/users", userId), { method: "PATCH", body: changes }),

  /** All invitations, newest first. */
  invitations: (api: ApiFetch) => allPages<InvitationOut>(api, "/invitations"),

  invite: (api: ApiFetch, email: string, role: StaffRole) =>
    api<InvitationCreated>("/invitations", { method: "POST", body: { email, role } }),

  revokeInvitation: (api: ApiFetch, invitationId: string) =>
    api<void>(idPath("/invitations", invitationId), { method: "DELETE" }),

  /** Every category, inactive ones included. */
  categories: (api: ApiFetch) => api<CategoryOut[]>("/ticket-categories"),

  createCategory: (api: ApiFetch, category: CategoryCreate) =>
    api<CategoryOut>("/ticket-categories", { method: "POST", body: category }),

  updateCategory: (api: ApiFetch, categoryId: string, changes: CategoryUpdate) =>
    api<CategoryOut>(idPath("/ticket-categories", categoryId), { method: "PATCH", body: changes }),

  /** Workload and auto-assignment (P9-T3). */
  workload: (api: ApiFetch) => api<WorkloadRow[]>("/workload"),

  updateProfile: (api: ApiFetch, userId: string, profile: AgentProfileUpdate) =>
    api<WorkloadRow>(`${idPath("/agents", userId)}/profile`, { method: "PUT", body: profile }),

  assignmentSettings: (api: ApiFetch) => api<AssignmentSettings>("/assignment-settings"),

  updateAssignmentSettings: (api: ApiFetch, settings: AssignmentSettings) =>
    api<AssignmentSettings>("/assignment-settings", { method: "PATCH", body: settings }),

  /** SLA policies (P9-T1), active first. */
  slaPolicies: (api: ApiFetch) => api<SlaPolicy[]>("/sla-policies"),

  createSlaPolicy: (api: ApiFetch, policy: SlaPolicyCreate) =>
    api<SlaPolicy>("/sla-policies", { method: "POST", body: policy }),

  updateSlaPolicy: (api: ApiFetch, policyId: string, changes: SlaPolicyUpdate) =>
    api<SlaPolicy>(idPath("/sla-policies", policyId), { method: "PATCH", body: changes }),

  /** P5-T8: auto-apply and the confidence threshold of the AI triage. */
  aiSettings: (api: ApiFetch) => api<AiSettings>("/ai-settings"),

  updateAiSettings: (api: ApiFetch, changes: AiSettingsUpdate) =>
    api<AiSettings>("/ai-settings", { method: "PATCH", body: changes }),
};
