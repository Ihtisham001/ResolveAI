import { ThemeToggle } from "@/components/theme-toggle";

// Placeholder home page for the frontend skeleton (P1-T5). Real screens are designed in P3-T1
// (wireframes first) and built from Phase 2 onwards.
export default function Home() {
  return (
    <>
      <header className="flex items-center justify-between border-b px-6 py-3">
        <span className="font-semibold tracking-tight">ResolveAI</span>
        <ThemeToggle />
      </header>
      <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center gap-4 px-6 py-16">
        <h1 className="text-2xl font-semibold tracking-tight">ResolveAI</h1>
        <p className="text-muted-foreground">
          AI-assisted customer support platform. This is the frontend skeleton: no product screens
          exist yet.
        </p>
        <p className="text-sm text-muted-foreground">
          API requests from this app go to <code className="font-mono text-foreground">/api/*</code>{" "}
          on this origin and are proxied to the backend.
        </p>
      </main>
    </>
  );
}
