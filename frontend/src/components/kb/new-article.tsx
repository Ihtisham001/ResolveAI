"use client";

/** New knowledge base article (P7-T1): a title starts a draft; the editor opens next. */

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useId, useState } from "react";

import { FieldMessage, FormError } from "@/components/portal/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { titleProblem } from "@/lib/kb/api";

import { useCreateArticle } from "./hooks";

export function NewArticlePage() {
  const router = useRouter();
  const create = useCreateArticle();
  const ids = { title: useId(), error: useId() };
  const [title, setTitle] = useState("");
  const [tried, setTried] = useState(false);
  const problem = titleProblem(title);

  function submit(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    if (problem) return;
    create.mutate(
      { title: title.trim() },
      { onSuccess: (article) => router.push(`/app/kb/${article.id}`) },
    );
  }

  return (
    <div className="flex max-w-xl flex-col gap-4">
      <Link
        href="/app/kb"
        className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:underline"
      >
        <ArrowLeft aria-hidden className="size-4" /> Knowledge base
      </Link>
      <h1 className="text-xl font-semibold">New article</h1>
      <form onSubmit={submit} noValidate className="flex flex-col gap-3" aria-label="New article">
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.title} className="text-sm font-medium">
            Title
          </label>
          <Input
            id={ids.title}
            value={title}
            maxLength={200}
            aria-invalid={tried && problem ? true : undefined}
            aria-describedby={tried && problem ? ids.error : undefined}
            onChange={(event) => setTitle(event.target.value)}
          />
          <FieldMessage id={ids.error} message={tried ? (problem ?? undefined) : undefined} />
          <p className="text-xs text-muted-foreground">
            It starts as a draft: only admins see it until you publish it.
          </p>
        </div>
        <Button type="submit" size="sm" className="w-fit" disabled={create.isPending}>
          Create draft
        </Button>
        {create.isError && (
          <FormError error={create.error} fallback="The article was not created." />
        )}
      </form>
    </div>
  );
}
