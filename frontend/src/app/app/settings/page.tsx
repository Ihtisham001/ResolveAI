import type { Metadata } from "next";

import { SettingsHome } from "@/components/settings/settings-home";

export const metadata: Metadata = { title: "Settings" };

export default function AppSettingsPage() {
  return <SettingsHome />;
}
