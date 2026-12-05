"use client";

/**
 * Settings → Categories (P4-T6): create, rename, deactivate and reactivate ticket categories.
 * Categories are never deleted: tickets keep an inactive category, but it is no longer offered
 * for new tickets or changes.
 */

import { useState } from "react";

import { EmptyState, ErrorState, FormError } from "@/components/portal/shared";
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
import type { CategoryOut } from "@/lib/api/types";

import { CategoryDialog } from "./category-dialog";
import { useCategories, useUpdateCategory } from "./hooks";
import { RowsSkeleton } from "./team-page";

export function CategoriesPage() {
  const categories = useCategories();
  const toggle = useUpdateCategory();
  const [notice, setNotice] = useState("");

  function setActive(category: CategoryOut, isActive: boolean) {
    toggle.mutate(
      { categoryId: category.id, changes: { is_active: isActive } },
      {
        onSuccess: (saved) =>
          setNotice(`${saved.name} is ${saved.is_active ? "active again" : "inactive"}.`),
      },
    );
  }

  const sorted = [...(categories.data ?? [])].sort(
    (a, b) => Number(b.is_active) - Number(a.is_active) || a.name.localeCompare(b.name),
  );

  return (
    <section aria-labelledby="categories-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="categories-heading" className="text-lg font-semibold">
            Categories
          </h2>
          <p className="text-sm text-muted-foreground">
            Used to sort tickets. Deactivate one to stop offering it; its tickets keep it.
          </p>
        </div>
        <CategoryDialog onSaved={setNotice} />
      </div>
      <p role="status" className="sr-only">
        {notice}
      </p>
      {toggle.isError && (
        <FormError error={toggle.error} fallback="The category could not be changed." />
      )}
      {categories.isPending ? (
        <RowsSkeleton label="Loading categories" />
      ) : categories.isError ? (
        <ErrorState
          error={categories.error}
          title="Could not load categories"
          onRetry={() => void categories.refetch()}
        />
      ) : sorted.length === 0 ? (
        <EmptyState title="No categories yet">
          Add one so tickets can be sorted by topic.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <Table aria-label="Categories">
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead className="hidden sm:table-cell">Key</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sorted.map((category) => {
                const busy = toggle.isPending && toggle.variables?.categoryId === category.id;
                return (
                  <TableRow key={category.id} data-testid="category-row" data-key={category.key}>
                    <TableCell className="max-w-64 truncate font-medium">{category.name}</TableCell>
                    <TableCell className="hidden font-mono text-xs text-muted-foreground sm:table-cell">
                      {category.key}
                    </TableCell>
                    <TableCell>
                      <Badge variant={category.is_active ? "success" : "secondary"}>
                        {category.is_active ? "Active" : "Inactive"}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap justify-end gap-2">
                        <CategoryDialog category={category} onSaved={setNotice} />
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy}
                          aria-label={`${category.is_active ? "Deactivate" : "Reactivate"} ${category.name}`}
                          onClick={() => setActive(category, !category.is_active)}
                        >
                          {busy ? "Saving…" : category.is_active ? "Deactivate" : "Reactivate"}
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}
