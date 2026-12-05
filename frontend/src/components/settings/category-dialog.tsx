"use client";

/**
 * Create a ticket category, or rename one (P4-T6). A new category's key is suggested from its
 * name and can be edited; once created, the key never changes (the API refuses it), only the name.
 */

import { Pencil, Plus } from "lucide-react";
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
import type { CategoryOut } from "@/lib/api/types";
import { fieldErrors } from "@/lib/portal/forms";
import {
  CATEGORY_NAME_MAX,
  categoryKeyFor,
  newCategorySchema,
  renameCategorySchema,
} from "@/lib/settings/format";

import { useCreateCategory, useUpdateCategory } from "./hooks";

/** Without `category`: create one. With it: rename it. */
export function CategoryDialog({
  category,
  onSaved,
}: {
  category?: CategoryOut;
  onSaved: (notice: string) => void;
}) {
  const create = useCreateCategory();
  const update = useUpdateCategory();
  const save = category ? update : create;
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(category?.name ?? "");
  const [key, setKey] = useState("");
  const [keyEdited, setKeyEdited] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const ids = { name: useId(), nameError: useId(), key: useId(), keyHint: useId() };

  function openChange(next: boolean) {
    if (save.isPending) return;
    setOpen(next);
    if (next) {
      setName(category?.name ?? "");
      setKey("");
      setKeyEdited(false);
      setErrors({});
      save.reset();
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (category) {
      const found = fieldErrors(renameCategorySchema, { name });
      setErrors(found ?? {});
      if (found) return;
      if (name.trim() === category.name) return setOpen(false);
      update.mutate(
        { categoryId: category.id, changes: { name: name.trim() } },
        {
          onSuccess: (saved) => {
            setOpen(false);
            onSaved(`Renamed to ${saved.name}.`);
          },
        },
      );
      return;
    }
    const values = { name, key: keyEdited ? key : categoryKeyFor(name) };
    const found = fieldErrors(newCategorySchema, values);
    setErrors(found ?? {});
    if (found) return;
    create.mutate(
      { name: values.name.trim(), key: values.key.trim() },
      {
        onSuccess: (saved) => {
          setOpen(false);
          onSaved(`${saved.name} added.`);
        },
      },
    );
  }

  const shownKey = keyEdited ? key : categoryKeyFor(name);

  return (
    <Dialog open={open} onOpenChange={openChange}>
      {category ? (
        <DialogTrigger
          render={<Button size="sm" variant="outline" aria-label={`Rename ${category.name}`} />}
        >
          <Pencil aria-hidden="true" /> Rename
        </DialogTrigger>
      ) : (
        <DialogTrigger render={<Button size="sm" />}>
          <Plus aria-hidden="true" /> New category
        </DialogTrigger>
      )}
      <DialogContent className="sm:max-w-md" showCloseButton={!save.isPending}>
        <form
          noValidate
          aria-label={category ? "Rename category" : "New category"}
          onSubmit={submit}
          className="contents"
        >
          <DialogHeader>
            <DialogTitle>{category ? `Rename ${category.name}` : "New category"}</DialogTitle>
            <DialogDescription>
              {category
                ? "Tickets keep their category; only the name shown changes."
                : "Agents and customers can pick it for new tickets."}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.name} className="text-sm font-medium">
              Name
            </label>
            <Input
              id={ids.name}
              value={name}
              maxLength={CATEGORY_NAME_MAX + 20}
              aria-invalid={errors.name ? true : undefined}
              aria-describedby={errors.name ? ids.nameError : undefined}
              onChange={(event) => {
                setName(event.target.value);
                if (errors.name) setErrors((current) => without(current, "name"));
              }}
            />
            <FieldMessage id={ids.nameError} message={errors.name} />
          </div>
          {category ? (
            <p className="text-sm text-muted-foreground">
              Key: <code className="font-mono">{category.key}</code> (never changes)
            </p>
          ) : (
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.key} className="text-sm font-medium">
                Key
              </label>
              <Input
                id={ids.key}
                value={shownKey}
                className="font-mono"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={errors.key ? true : undefined}
                aria-describedby={ids.keyHint}
                onChange={(event) => {
                  setKey(event.target.value);
                  setKeyEdited(true);
                  if (errors.key) setErrors((current) => without(current, "key"));
                }}
              />
              {errors.key ? (
                <FieldMessage id={ids.keyHint} message={errors.key} />
              ) : (
                <p id={ids.keyHint} className="text-xs text-muted-foreground">
                  Used in imports and the API. It cannot be changed later.
                </p>
              )}
            </div>
          )}
          {save.isError && (
            <FormError
              error={save.error}
              fallback={
                category ? "The category could not be renamed." : "The category could not be added."
              }
            />
          )}
          <DialogFooter>
            <DialogClose
              render={<Button type="button" variant="outline" disabled={save.isPending} />}
            >
              Cancel
            </DialogClose>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : category ? "Save" : "Add category"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function without(errors: Record<string, string>, field: string): Record<string, string> {
  return Object.fromEntries(Object.entries(errors).filter(([name]) => name !== field));
}
