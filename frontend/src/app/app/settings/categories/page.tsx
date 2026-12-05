import type { Metadata } from "next";

import { CategoriesPage } from "@/components/settings/categories-page";
import { RequirePermission } from "@/components/shell/require-permission";

export const metadata: Metadata = { title: "Categories" };

export default function AppCategorySettingsPage() {
  return (
    <RequirePermission permissions={["settings.manage"]}>
      <CategoriesPage />
    </RequirePermission>
  );
}
