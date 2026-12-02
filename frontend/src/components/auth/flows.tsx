"use client";

/**
 * The sign-in flows (P2-T7.5). Each page renders one of these inside a Suspense boundary (they
 * read the URL, which is runtime data under Cache Components).
 */

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  type AcceptInvitationValues,
  acceptInvitationSchema,
  invitationTokenFromHash,
  landingPath,
  type LoginValues,
  loginSchema,
  type RegisterValues,
  registerSchema,
  type SignupValues,
  signupSchema,
} from "@/lib/auth/forms";

import { AuthForm } from "./auth-form";

/** Staff login (`/login`); customers who log in here are sent to their portal. */
export function StaffLogin() {
  const router = useRouter();
  const next = useSearchParams().get("next");
  return (
    <AuthForm<LoginValues>
      title="Log in"
      description="Staff sign-in for your organisation."
      action="login"
      schema={loginSchema}
      fields={[
        { name: "org_slug", label: "Organisation", autoComplete: "organization" },
        { name: "email", label: "Email", type: "email", autoComplete: "username" },
        { name: "password", label: "Password", type: "password", autoComplete: "current-password" },
      ]}
      defaultValues={{ org_slug: "", email: "", password: "" }}
      submitLabel="Log in"
      onSignedIn={(me) => router.replace(landingPath(me, next, "/app"))}
      footer={
        <>
          New to ResolveAI?{" "}
          <Link className="underline" href="/signup">
            Create an organisation
          </Link>
        </>
      }
    />
  );
}

/** The `[orgSlug]` of a portal route. */
function usePortalSlug(): string {
  const params = useParams<{ orgSlug: string }>();
  return params.orgSlug;
}

/** Customer login on an organisation's portal (`/portal/[orgSlug]/login`). */
export function PortalLogin() {
  const router = useRouter();
  const slug = usePortalSlug();
  const next = useSearchParams().get("next");
  return (
    <AuthForm<Omit<LoginValues, "org_slug">>
      title="Log in"
      description={`Customer portal · ${slug}`}
      action="login"
      schema={loginSchema.omit({ org_slug: true })}
      fields={[
        { name: "email", label: "Email", type: "email", autoComplete: "username" },
        { name: "password", label: "Password", type: "password", autoComplete: "current-password" },
      ]}
      defaultValues={{ email: "", password: "" }}
      extraBody={{ org_slug: slug }}
      submitLabel="Log in"
      onSignedIn={(me) => router.replace(landingPath(me, next, `/portal/${slug}`))}
      footer={
        <>
          No account yet?{" "}
          <Link className="underline" href={`/portal/${slug}/register`}>
            Register
          </Link>
        </>
      }
    />
  );
}

/** Customer self-registration (`/portal/[orgSlug]/register`). */
export function PortalRegister() {
  const router = useRouter();
  const slug = usePortalSlug();
  return (
    <AuthForm<RegisterValues>
      title="Create your account"
      description={`Customer portal · ${slug}`}
      action="register"
      schema={registerSchema}
      fields={[
        { name: "full_name", label: "Full name", autoComplete: "name" },
        { name: "email", label: "Email", type: "email", autoComplete: "email" },
        {
          name: "password",
          label: "Password",
          type: "password",
          autoComplete: "new-password",
          hint: "At least 12 characters; avoid common passwords.",
        },
      ]}
      defaultValues={{ full_name: "", email: "", password: "" }}
      extraBody={{ org_slug: slug }}
      submitLabel="Create account"
      onSignedIn={(me) => router.replace(landingPath(me, null, `/portal/${slug}`))}
      footer={
        <>
          Already registered?{" "}
          <Link className="underline" href={`/portal/${slug}/login`}>
            Log in
          </Link>
        </>
      }
    />
  );
}

/** Organisation signup (`/signup`): creates the organisation and its first admin. */
export function OrganizationSignup() {
  const router = useRouter();
  return (
    <AuthForm<SignupValues>
      title="Create your organisation"
      description="You will be its first admin."
      action="signup"
      schema={signupSchema}
      fields={[
        { name: "organization_name", label: "Organisation name", autoComplete: "organization" },
        {
          name: "organization_slug",
          label: "Organisation address",
          autoComplete: "off",
          hint: "Used to log in and in your portal's URL, e.g. acme-support.",
        },
        { name: "full_name", label: "Your name", autoComplete: "name" },
        { name: "email", label: "Email", type: "email", autoComplete: "email" },
        {
          name: "password",
          label: "Password",
          type: "password",
          autoComplete: "new-password",
          hint: "At least 12 characters; avoid common passwords.",
        },
      ]}
      defaultValues={{
        organization_name: "",
        organization_slug: "",
        full_name: "",
        email: "",
        password: "",
      }}
      submitLabel="Create organisation"
      onSignedIn={(me) => router.replace(landingPath(me, null, "/app"))}
      footer={
        <>
          Already have an account?{" "}
          <Link className="underline" href="/login">
            Log in
          </Link>
        </>
      }
    />
  );
}

/**
 * Invitation acceptance (`/invitations/accept#token=...`). The token is in the fragment, which the
 * browser never sends to a server; it is read once, then removed from the address bar and history.
 */
export function AcceptInvitation() {
  const router = useRouter();
  const [token, setToken] = useState<string | null | undefined>(undefined);

  useEffect(() => {
    const found = invitationTokenFromHash(window.location.hash);
    if (window.location.hash) {
      window.history.replaceState(
        window.history.state,
        "",
        `${window.location.pathname}${window.location.search}`,
      );
    }
    // Reading the fragment is only possible after mounting (it is never sent to the server).
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setToken(found);
  }, []);

  if (token === undefined) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (token === null) {
    return (
      <Alert variant="destructive" role="alert" className="max-w-sm">
        <AlertDescription>
          This invitation link is incomplete. Open the link from your invitation email again.
        </AlertDescription>
      </Alert>
    );
  }
  return (
    <AuthForm<AcceptInvitationValues>
      title="Join your team"
      description="Set your name and password to accept the invitation."
      action="accept-invitation"
      schema={acceptInvitationSchema}
      fields={[
        { name: "full_name", label: "Full name", autoComplete: "name" },
        {
          name: "password",
          label: "Password",
          type: "password",
          autoComplete: "new-password",
          hint: "At least 12 characters; avoid common passwords.",
        },
      ]}
      defaultValues={{ full_name: "", password: "" }}
      extraBody={{ token }}
      submitLabel="Accept invitation"
      onSignedIn={(me) => router.replace(landingPath(me, null, "/app"))}
    />
  );
}
