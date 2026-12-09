"use client";

/** TanStack Query hooks of the admin settings screens (P4-T6). */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "@/components/data/query-provider";
import { inboxKeys } from "@/components/inbox/hooks";
import type {
  AiSettingsUpdate,
  CategoryCreate,
  CategoryUpdate,
  AgentProfileUpdate,
  SlaPolicyCreate,
  SlaPolicyUpdate,
  StaffRole,
  UserUpdate,
} from "@/lib/api/types";
import { settingsApi } from "@/lib/settings/api";

export const settingsKeys = {
  // Under the inbox's "users" key, so a role or status change also refreshes the inbox's and the
  // assignee picker's lists of active staff.
  staff: () => [...inboxKeys.all, "users", "all"] as const,
  roles: () => [...inboxKeys.all, "roles"] as const,
  invitations: () => [...inboxKeys.all, "invitations"] as const,
  ai: () => [...inboxKeys.all, "ai-settings"] as const,
  sla: () => [...inboxKeys.all, "sla-policies"] as const,
  workload: () => [...inboxKeys.all, "workload"] as const,
  assignment: () => [...inboxKeys.all, "assignment-settings"] as const,
};

export function useStaff() {
  const api = useApi();
  return useQuery({ queryKey: settingsKeys.staff(), queryFn: () => settingsApi.staff(api) });
}

export function useRoles() {
  const api = useApi();
  return useQuery({
    queryKey: settingsKeys.roles(),
    queryFn: () => settingsApi.roles(api),
    staleTime: 5 * 60_000,
  });
}

export function useInvitations() {
  const api = useApi();
  return useQuery({
    queryKey: settingsKeys.invitations(),
    queryFn: () => settingsApi.invitations(api),
  });
}

/** The same categories query as the inbox's filter and the workspace's select. */
export function useCategories() {
  const api = useApi();
  return useQuery({
    queryKey: inboxKeys.categories(),
    queryFn: () => settingsApi.categories(api),
  });
}

export function useUpdateUser() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, changes }: { userId: string; changes: UserUpdate }) =>
      settingsApi.updateUser(api, userId, changes),
    onSettled: () => queries.invalidateQueries({ queryKey: [...inboxKeys.all, "users"] }),
  });
}

export function useInvite() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ email, role }: { email: string; role: StaffRole }) =>
      settingsApi.invite(api, email, role),
    onSuccess: () => queries.invalidateQueries({ queryKey: settingsKeys.invitations() }),
  });
}

export function useRevokeInvitation() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (invitationId: string) => settingsApi.revokeInvitation(api, invitationId),
    // Also on failure: a 404 or 409 means the list is out of date.
    onSettled: () => queries.invalidateQueries({ queryKey: settingsKeys.invitations() }),
  });
}

export function useCreateCategory() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (category: CategoryCreate) => settingsApi.createCategory(api, category),
    onSuccess: () => queries.invalidateQueries({ queryKey: inboxKeys.categories() }),
  });
}

export function useUpdateCategory() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ categoryId, changes }: { categoryId: string; changes: CategoryUpdate }) =>
      settingsApi.updateCategory(api, categoryId, changes),
    onSettled: () => queries.invalidateQueries({ queryKey: inboxKeys.categories() }),
  });
}

export function useAiSettings() {
  const api = useApi();
  return useQuery({ queryKey: settingsKeys.ai(), queryFn: () => settingsApi.aiSettings(api) });
}

export function useUpdateAiSettings() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (changes: AiSettingsUpdate) => settingsApi.updateAiSettings(api, changes),
    onSuccess: (saved) => queries.setQueryData(settingsKeys.ai(), saved),
  });
}

export function useSlaPolicies() {
  const api = useApi();
  return useQuery({ queryKey: settingsKeys.sla(), queryFn: () => settingsApi.slaPolicies(api) });
}

export function useCreateSlaPolicy() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (policy: SlaPolicyCreate) => settingsApi.createSlaPolicy(api, policy),
    onSuccess: () => queries.invalidateQueries({ queryKey: settingsKeys.sla() }),
  });
}

export function useUpdateSlaPolicy() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ policyId, changes }: { policyId: string; changes: SlaPolicyUpdate }) =>
      settingsApi.updateSlaPolicy(api, policyId, changes),
    onSettled: () => queries.invalidateQueries({ queryKey: settingsKeys.sla() }),
  });
}

export function useWorkload() {
  const api = useApi();
  return useQuery({ queryKey: settingsKeys.workload(), queryFn: () => settingsApi.workload(api) });
}

export function useUpdateProfile() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, profile }: { userId: string; profile: AgentProfileUpdate }) =>
      settingsApi.updateProfile(api, userId, profile),
    onSettled: () => queries.invalidateQueries({ queryKey: settingsKeys.workload() }),
  });
}

export function useAssignmentSettings(enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: settingsKeys.assignment(),
    queryFn: () => settingsApi.assignmentSettings(api),
    enabled,
  });
}

export function useUpdateAssignmentSettings() {
  const api = useApi();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) =>
      settingsApi.updateAssignmentSettings(api, { auto_assign_enabled: enabled }),
    onSuccess: (saved) => queries.setQueryData(settingsKeys.assignment(), saved),
  });
}
