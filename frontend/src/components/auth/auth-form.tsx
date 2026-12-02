"use client";

/**
 * One form component for every sign-in flow (P2-T7.5): client validation (zod), submission under
 * the session lock (`submitAuth` → SessionManager.signInWith), error display, and a disabled
 * submit button while the request runs (a second sign-in in the same tab would be refused).
 */

import { zodResolver } from "@hookform/resolvers/zod";
import { type ReactNode, useState } from "react";
import { type FieldValues, type Path, useForm } from "react-hook-form";
import type { z } from "zod";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { MeResponse } from "@/lib/api/types";
import { getSessionManager } from "@/lib/auth/browser-session";
import {
  type AuthAction,
  type AuthErrorView,
  describeAuthError,
  submitAuth,
} from "@/lib/auth/forms";
import type { SessionManager } from "@/lib/auth/session-manager";

export interface AuthField<T> {
  name: Path<T> & string;
  label: string;
  type?: "text" | "email" | "password";
  autoComplete: string;
  hint?: string;
}

export interface AuthFormProps<T extends FieldValues> {
  title: string;
  description?: ReactNode;
  action: AuthAction;
  schema: z.ZodType<T, T>;
  fields: AuthField<T>[];
  defaultValues: T;
  submitLabel: string;
  /** Extra request fields that are not form inputs (e.g. the slug from the URL). */
  extraBody?: Record<string, string>;
  onSignedIn: (me: MeResponse | null) => void;
  footer?: ReactNode;
  /** For tests. */
  manager?: SessionManager;
}

export function AuthForm<T extends FieldValues>({
  title,
  description,
  action,
  schema,
  fields,
  defaultValues,
  submitLabel,
  extraBody,
  onSignedIn,
  footer,
  manager,
}: AuthFormProps<T>) {
  const form = useForm<T>({ resolver: zodResolver(schema), defaultValues: defaultValues as never });
  const [failure, setFailure] = useState<AuthErrorView | null>(null);

  const onSubmit = form.handleSubmit(async (values) => {
    setFailure(null);
    try {
      const me = await submitAuth(manager ?? getSessionManager(), action, {
        ...values,
        ...extraBody,
      });
      onSignedIn(me);
    } catch (error) {
      const view = describeAuthError(error, action);
      for (const [name, message] of Object.entries(view.fields)) {
        if (fields.some((field) => field.name === name)) {
          form.setError(name as Path<T>, { type: "server", message });
        }
      }
      const unplaced = Object.keys(view.fields).some(
        (name) => !fields.some((field) => field.name === name),
      );
      setFailure(
        view.message || unplaced
          ? { ...view, message: view.message ?? "Please check the form and try again." }
          : null,
      );
    }
  });

  const submitting = form.formState.isSubmitting;
  return (
    <Card className="w-full max-w-sm">
      <CardHeader>
        <CardTitle>
          <h1 className="text-lg font-semibold">{title}</h1>
        </CardTitle>
        {description ? <CardDescription>{description}</CardDescription> : null}
      </CardHeader>
      <CardContent>
        <form noValidate onSubmit={onSubmit} className="flex flex-col gap-4">
          {failure?.message ? (
            <Alert variant="destructive" role="alert">
              <AlertDescription>
                {failure.message}
                {failure.requestId ? (
                  <span className="mt-1 block font-mono text-xs">
                    Reference: {failure.requestId}
                  </span>
                ) : null}
              </AlertDescription>
            </Alert>
          ) : null}
          {fields.map((field) => {
            const id = `${action}-${field.name}`;
            const error = form.formState.errors[field.name]?.message;
            const message = typeof error === "string" ? error : null;
            return (
              <div key={field.name} className="flex flex-col gap-1.5">
                <Label htmlFor={id}>{field.label}</Label>
                <Input
                  id={id}
                  type={field.type ?? "text"}
                  autoComplete={field.autoComplete}
                  aria-invalid={message ? true : undefined}
                  aria-describedby={message ? `${id}-error` : undefined}
                  disabled={submitting}
                  {...form.register(field.name)}
                />
                {message ? (
                  <p id={`${id}-error`} className="text-sm text-destructive">
                    {message}
                  </p>
                ) : field.hint ? (
                  <p className="text-xs text-muted-foreground">{field.hint}</p>
                ) : null}
              </div>
            );
          })}
          <Button type="submit" disabled={submitting} className="w-full">
            {submitting ? "Please wait…" : submitLabel}
          </Button>
        </form>
        {footer ? <div className="mt-4 text-sm text-muted-foreground">{footer}</div> : null}
      </CardContent>
    </Card>
  );
}

/** Centred page frame for the auth pages. */
export function AuthPage({ children }: { children: ReactNode }) {
  return <main className="flex flex-1 items-center justify-center px-4 py-12">{children}</main>;
}
