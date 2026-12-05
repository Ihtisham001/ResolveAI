"use client";

/**
 * Invite an agent or admin by email (FR-1.5, P4-T6). The server emails a single-use link and
 * also returns it once, to the inviting admin only: when email is off (no SMTP configured) the
 * dialog shows the link so it can be shared another way. Inviting an address that already has a
 * pending invitation replaces it.
 */

import { Check, Copy, UserPlus } from "lucide-react";
import { type FormEvent, useId, useState } from "react";

import { FieldMessage, FormError } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { InvitationCreated, StaffRole } from "@/lib/api/types";
import { formatDateTime } from "@/lib/portal/format";
import { fieldErrors } from "@/lib/portal/forms";
import { inviteSchema, ROLE_LABELS, roleLabel, STAFF_ROLES } from "@/lib/settings/format";

import { useInvite } from "./hooks";

export function InviteDialog() {
  const invite = useInvite();
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<StaffRole>("agent");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [created, setCreated] = useState<InvitationCreated | null>(null);
  const ids = { email: useId(), emailError: useId(), role: useId() };

  function openChange(next: boolean) {
    if (invite.isPending) return;
    setOpen(next);
    if (!next) {
      setEmail("");
      setRole("agent");
      setErrors({});
      setCreated(null);
      invite.reset();
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = fieldErrors(inviteSchema, { email, role });
    setErrors(found ?? {});
    if (found) return;
    invite.mutate({ email: email.trim(), role }, { onSuccess: setCreated });
  }

  return (
    <Dialog open={open} onOpenChange={openChange}>
      <DialogTrigger render={<Button size="sm" />}>
        <UserPlus aria-hidden="true" /> Invite
      </DialogTrigger>
      <DialogContent className="sm:max-w-md" showCloseButton={!invite.isPending}>
        {created ? (
          <Invited invitation={created} />
        ) : (
          <form noValidate aria-label="Invite a team member" onSubmit={submit} className="contents">
            <DialogHeader>
              <DialogTitle>Invite a team member</DialogTitle>
              <DialogDescription>
                They get a link to choose their name and password. The link works once and expires.
              </DialogDescription>
            </DialogHeader>
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.email} className="text-sm font-medium">
                Email
              </label>
              <Input
                id={ids.email}
                type="email"
                autoComplete="off"
                value={email}
                aria-invalid={errors.email ? true : undefined}
                aria-describedby={errors.email ? ids.emailError : undefined}
                onChange={(event) => {
                  setEmail(event.target.value);
                  if (errors.email) setErrors({});
                }}
              />
              <FieldMessage id={ids.emailError} message={errors.email} />
            </div>
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.role} className="text-sm font-medium">
                Role
              </label>
              <NativeSelect
                id={ids.role}
                value={role}
                onChange={(event) => setRole(event.target.value as StaffRole)}
              >
                {STAFF_ROLES.map((key) => (
                  <option key={key} value={key}>
                    {ROLE_LABELS[key]}
                  </option>
                ))}
              </NativeSelect>
              <p className="text-xs text-muted-foreground">
                Admins can also manage the team and the settings.
              </p>
            </div>
            {invite.isError && (
              <FormError error={invite.error} fallback="The invitation could not be sent." />
            )}
            <DialogFooter>
              <DialogClose
                render={<Button type="button" variant="outline" disabled={invite.isPending} />}
              >
                Cancel
              </DialogClose>
              <Button type="submit" disabled={invite.isPending}>
                {invite.isPending ? "Inviting…" : "Send invitation"}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Invited({ invitation }: { invitation: InvitationCreated }) {
  const [copied, setCopied] = useState<"yes" | "failed" | null>(null);
  const linkId = useId();

  async function copy() {
    try {
      await navigator.clipboard.writeText(invitation.accept_url);
      setCopied("yes");
    } catch {
      setCopied("failed");
    }
  }

  return (
    <div data-testid="invitation-created" className="contents">
      <DialogHeader>
        <DialogTitle>
          {invitation.email_sent ? "Invitation sent" : "Invitation created"}
        </DialogTitle>
        <DialogDescription>
          {invitation.email_sent
            ? `We emailed ${invitation.email} a link to join as ${roleLabel(invitation.role)}.`
            : `Email is not set up on this server, so nothing was sent. Share this link with ${invitation.email} to join as ${roleLabel(invitation.role)}.`}
        </DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-1">
        <label htmlFor={linkId} className="text-sm font-medium">
          Invitation link
        </label>
        <div className="flex gap-2">
          <Input
            id={linkId}
            readOnly
            value={invitation.accept_url}
            className="font-mono text-xs"
            onFocus={(event) => event.currentTarget.select()}
          />
          <Button type="button" variant="outline" onClick={() => void copy()}>
            {copied === "yes" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
            {copied === "yes" ? "Copied" : "Copy"}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground" aria-live="polite">
          {copied === "failed"
            ? "Could not copy: select the link and copy it yourself."
            : `Shown only now. It works once and expires ${formatDateTime(invitation.expires_at)}.`}
        </p>
      </div>
      <DialogFooter>
        <DialogClose render={<Button type="button" />}>Done</DialogClose>
      </DialogFooter>
    </div>
  );
}
