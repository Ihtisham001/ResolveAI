import Link from "next/link";

import { ThemeToggle } from "@/components/theme-toggle";
import { buttonVariants } from "@/components/ui/button";

// Minimal home page: links to the auth pages (P2-T7.5). The product landing page comes later.
export default function Home() {
  return (
    <>
      <header className="flex items-center justify-between border-b px-6 py-3">
        <span className="font-semibold tracking-tight">ResolveAI</span>
        <ThemeToggle />
      </header>
      <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center gap-4 px-6 py-16">
        <h1 className="text-2xl font-semibold tracking-tight">ResolveAI</h1>
        <p className="text-muted-foreground">AI-assisted customer support platform.</p>
        <nav className="flex gap-3">
          <Link className={buttonVariants()} href="/login">
            Log in
          </Link>
          <Link className={buttonVariants({ variant: "outline" })} href="/signup">
            Create an organisation
          </Link>
        </nav>
        <p className="text-sm text-muted-foreground">
          API requests from this app go to <code className="font-mono text-foreground">/api/*</code>{" "}
          on this origin and are proxied to the backend.
        </p>
      </main>
    </>
  );
}
