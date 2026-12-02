import { StaffApp } from "@/components/shell/app-shell";

// Every /app page is guarded and wrapped in the staff shell (P2-T7.6).
export default function StaffLayout({ children }: LayoutProps<"/app">) {
  return <StaffApp>{children}</StaffApp>;
}
