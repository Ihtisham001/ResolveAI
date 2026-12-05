"use client";

/**
 * Settings → Team & invitations (P4-T6, FR-1.5/FR-1.6): staff with their role and status, the
 * invitations, and what each role may do. Admins change other people only: the server refuses
 * changes to yourself and any change that would leave no active admin, and the page shows its
 * message. Disabling someone signs them out everywhere at once.
 */

import { type ReactNode, useState } from "react";

import { useMe } from "@/components/shell/session-guard";
import { EmptyState, ErrorState } from "@/components/portal/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { InvitationOut, InvitationStatus, RoleOut, UserOut } from "@/lib/api/types";
import { formatDate, formatDateTime } from "@/lib/portal/format";
import {
  INVITATION_STATUS_LABELS,
  isStaffRole,
  mayRevoke,
  roleLabel,
  staffOrder,
  USER_STATUS_LABELS,
} from "@/lib/settings/format";

import { ConfirmDialog } from "./confirm-dialog";
import { useInvitations, useRevokeInvitation, useRoles, useStaff, useUpdateUser } from "./hooks";
import { InviteDialog } from "./invite-dialog";

export function TeamPage() {
  const staff = useStaff();
  const [notice, setNotice] = useState("");

  return (
    <div className="flex flex-col gap-8">
      <section aria-labelledby="staff-heading" className="flex flex-col gap-3">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 id="staff-heading" className="text-lg font-semibold">
              Team
            </h2>
            <p className="text-sm text-muted-foreground">
              Agents and admins of your organisation. Customers sign up on the portal.
            </p>
          </div>
          <InviteDialog />
        </div>
        <p role="status" className="sr-only">
          {notice}
        </p>
        {staff.isPending ? (
          <RowsSkeleton label="Loading the team" />
        ) : staff.isError ? (
          <ErrorState
            error={staff.error}
            title="Could not load the team"
            onRetry={() => void staff.refetch()}
          />
        ) : (
          <StaffTable users={staff.data} onChanged={setNotice} />
        )}
      </section>
      <InvitationsSection names={new Map(staff.data?.map((user) => [user.id, user.full_name]))} />
      <RolesSection />
    </div>
  );
}

function StaffTable({
  users,
  onChanged,
}: {
  users: UserOut[];
  onChanged: (notice: string) => void;
}) {
  const me = useMe();
  const update = useUpdateUser();
  const sorted = [...users].sort(staffOrder);

  return (
    <div className="overflow-x-auto rounded-lg border">
      <Table aria-label="Team">
        <TableHeader>
          <TableRow>
            <TableHead>Name</TableHead>
            <TableHead>Role</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="hidden md:table-cell">Last sign-in</TableHead>
            <TableHead className="text-right">
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {sorted.map((user) => {
            const self = user.id === me.user.id;
            const otherRole = user.role === "admin" ? "agent" : "admin";
            return (
              <TableRow key={user.id} data-testid="staff-row" data-email={user.email}>
                <TableCell className="max-w-64 min-w-40">
                  <div className="flex flex-col">
                    <span className="truncate font-medium">
                      {user.full_name}
                      {self && (
                        <Badge variant="outline" className="ml-2 align-middle">
                          You
                        </Badge>
                      )}
                    </span>
                    <span className="truncate text-xs text-muted-foreground">{user.email}</span>
                  </div>
                </TableCell>
                <TableCell>{roleLabel(user.role)}</TableCell>
                <TableCell>
                  <Badge variant={user.status === "active" ? "success" : "secondary"}>
                    {USER_STATUS_LABELS[user.status]}
                  </Badge>
                </TableCell>
                <TableCell className="hidden text-muted-foreground md:table-cell">
                  {user.last_login_at ? formatDateTime(user.last_login_at) : "Never"}
                </TableCell>
                <TableCell>
                  {self ? (
                    <p className="text-right text-xs text-muted-foreground">
                      Another admin can change your account.
                    </p>
                  ) : (
                    <div className="flex flex-wrap justify-end gap-2">
                      {isStaffRole(user.role) && (
                        <ConfirmDialog
                          trigger={
                            <Button size="sm" variant="outline">
                              Make {roleLabel(otherRole).toLowerCase()}
                            </Button>
                          }
                          title={`Make ${user.full_name} ${roleLabel(otherRole).toLowerCase()}?`}
                          description={
                            otherRole === "admin"
                              ? "Admins can also manage the team and the settings and assign tickets to anyone. The change applies at once."
                              : "They keep working tickets but can no longer manage the team or the settings, or assign tickets to others. The change applies at once."
                          }
                          confirmLabel={`Make ${roleLabel(otherRole).toLowerCase()}`}
                          busyLabel="Changing…"
                          fallback="The role could not be changed."
                          onConfirm={async () => {
                            await update.mutateAsync({
                              userId: user.id,
                              changes: { role: otherRole },
                            });
                            onChanged(`${user.full_name} is now ${roleLabel(otherRole)}.`);
                          }}
                        />
                      )}
                      {user.status === "active" ? (
                        <ConfirmDialog
                          trigger={
                            <Button size="sm" variant="destructive">
                              Disable
                            </Button>
                          }
                          title={`Disable ${user.full_name}?`}
                          description="They are signed out everywhere at once and cannot sign in until enabled again. Their tickets stay assigned to them."
                          confirmLabel="Disable"
                          busyLabel="Disabling…"
                          destructive
                          fallback="The account could not be disabled."
                          onConfirm={async () => {
                            await update.mutateAsync({
                              userId: user.id,
                              changes: { status: "disabled" },
                            });
                            onChanged(`${user.full_name} is disabled.`);
                          }}
                        />
                      ) : (
                        <ConfirmDialog
                          trigger={
                            <Button size="sm" variant="outline">
                              Enable
                            </Button>
                          }
                          title={`Enable ${user.full_name}?`}
                          description="They can sign in again with their existing password."
                          confirmLabel="Enable"
                          busyLabel="Enabling…"
                          fallback="The account could not be enabled."
                          onConfirm={async () => {
                            await update.mutateAsync({
                              userId: user.id,
                              changes: { status: "active" },
                            });
                            onChanged(`${user.full_name} is enabled.`);
                          }}
                        />
                      )}
                    </div>
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

const INVITATION_BADGE: Record<InvitationStatus, "attention" | "secondary" | "success"> = {
  pending: "attention",
  expired: "secondary",
  accepted: "success",
};

function InvitationsSection({ names }: { names: Map<string, string> }) {
  const invitations = useInvitations();
  const revoke = useRevokeInvitation();

  return (
    <section aria-labelledby="invitations-heading" className="flex flex-col gap-3">
      <div>
        <h2 id="invitations-heading" className="text-lg font-semibold">
          Invitations
        </h2>
        <p className="text-sm text-muted-foreground">
          Revoking a pending or expired invitation stops its link from working.
        </p>
      </div>
      {invitations.isPending ? (
        <RowsSkeleton label="Loading invitations" />
      ) : invitations.isError ? (
        <ErrorState
          error={invitations.error}
          title="Could not load invitations"
          onRetry={() => void invitations.refetch()}
        />
      ) : invitations.data.length === 0 ? (
        <EmptyState title="No invitations yet">
          Use Invite to add agents and admins to your team.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table aria-label="Invitations">
            <TableHeader>
              <TableRow>
                <TableHead>Email</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="hidden md:table-cell">Invited by</TableHead>
                <TableHead className="hidden sm:table-cell">Expires</TableHead>
                <TableHead className="text-right">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {invitations.data.map((invitation) => (
                <InvitationRow
                  key={invitation.id}
                  invitation={invitation}
                  inviter={names.get(invitation.invited_by)}
                  action={
                    mayRevoke(invitation.status) ? (
                      <ConfirmDialog
                        trigger={
                          <Button size="sm" variant="destructive">
                            Revoke
                          </Button>
                        }
                        title={`Revoke the invitation for ${invitation.email}?`}
                        description="Its link stops working. You can invite them again later."
                        confirmLabel="Revoke"
                        busyLabel="Revoking…"
                        destructive
                        fallback="The invitation could not be revoked."
                        onConfirm={() => revoke.mutateAsync(invitation.id)}
                      />
                    ) : null
                  }
                />
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}

function InvitationRow({
  invitation,
  inviter,
  action,
}: {
  invitation: InvitationOut;
  inviter: string | undefined;
  action: ReactNode;
}) {
  return (
    <TableRow data-testid="invitation-row" data-email={invitation.email}>
      <TableCell className="max-w-64 truncate font-medium">{invitation.email}</TableCell>
      <TableCell>{roleLabel(invitation.role)}</TableCell>
      <TableCell>
        <Badge variant={INVITATION_BADGE[invitation.status]}>
          {INVITATION_STATUS_LABELS[invitation.status]}
        </Badge>
      </TableCell>
      <TableCell className="hidden text-muted-foreground md:table-cell">
        {inviter ?? "A former admin"}
      </TableCell>
      <TableCell className="hidden text-muted-foreground sm:table-cell">
        {invitation.accepted_at
          ? `Accepted ${formatDate(invitation.accepted_at)}`
          : formatDate(invitation.expires_at)}
      </TableCell>
      <TableCell className="text-right">{action}</TableCell>
    </TableRow>
  );
}

function RolesSection() {
  const roles = useRoles();
  if (!roles.isSuccess) return null; // reference only: the page works without it
  const staffRoles = roles.data.filter((role: RoleOut) => isStaffRole(role.key));
  return (
    <section aria-labelledby="roles-heading" className="flex flex-col gap-3">
      <h2 id="roles-heading" className="text-lg font-semibold">
        What each role can do
      </h2>
      <div className="grid gap-3 md:grid-cols-2">
        {staffRoles.map((role) => (
          <details key={role.id} className="rounded-lg border p-3" data-testid="role">
            <summary className="cursor-pointer text-sm font-medium">
              {role.name}{" "}
              <span className="font-normal text-muted-foreground">
                · {role.permissions.length} permissions
              </span>
            </summary>
            <ul className="mt-2 flex flex-wrap gap-1">
              {role.permissions.map((permission) => (
                <li key={permission}>
                  <Badge variant="outline" className="font-mono text-[11px]">
                    {permission}
                  </Badge>
                </li>
              ))}
            </ul>
          </details>
        ))}
      </div>
    </section>
  );
}

export function RowsSkeleton({ label }: { label: string }) {
  return (
    <ul className="flex flex-col gap-2" aria-label={label} aria-busy>
      {[0, 1, 2].map((index) => (
        <li key={index} className="h-12 animate-pulse rounded-lg border bg-muted/40" />
      ))}
    </ul>
  );
}
