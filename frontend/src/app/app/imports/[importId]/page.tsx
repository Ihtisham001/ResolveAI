"use client";

import { useParams } from "next/navigation";

import { ImportPage } from "@/components/imports/import-page";
import { RequirePermission } from "@/components/shell/require-permission";

// The id is checked before any request; the API answers 404 for another organisation's import.
export default function AppImportPage() {
  const { importId } = useParams<{ importId: string }>();
  return (
    <RequirePermission permissions={["imports.manage"]}>
      <ImportPage key={importId} importId={importId} />
    </RequirePermission>
  );
}
