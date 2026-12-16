import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Loader2, LogOut } from "lucide-react";
import { useState } from "react";
import { AuthProvider, useAuth } from "./auth/AuthProvider";
import { Logo } from "./components/Logo";
import { ThemeToggle } from "./components/ThemeToggle";
import { AuthPage } from "./pages/AuthPage";

function AuthenticatedHome() {
  const { user, logout } = useAuth();
  return (
    <div className="min-h-screen bg-background">
      <header className="flex h-14 items-center justify-between border-b border-border bg-surface/80 px-5 backdrop-blur">
        <Logo />
        <div className="flex items-center gap-2">
          <ThemeToggle compact />
          <button
            type="button"
            onClick={() => void logout()}
            className="inline-flex h-8 items-center gap-2 rounded-lg px-2.5 text-xs font-medium text-muted transition-colors hover:bg-elevated hover:text-foreground"
          >
            <LogOut size={14} aria-hidden="true" />
            Sign out
          </button>
        </div>
      </header>
      <main className="mx-auto flex max-w-3xl flex-col items-start gap-4 px-6 py-16">
        <span className="rounded-full border border-success/30 bg-success/10 px-3 py-1 text-xs font-medium text-success">Workspace ready</span>
        <h1 className="text-3xl font-semibold tracking-tight">Welcome, {user?.name}</h1>
        <p className="max-w-xl text-sm leading-relaxed text-muted">
          Your APIMon server is running. The full monitoring workspace is available from the dashboard navigation.
        </p>
        <div className="mt-2 flex gap-3">
          <a
            href="/api/docs"
            className="inline-flex h-9 items-center rounded-lg border border-border bg-surface px-3.5 text-sm font-medium transition-colors hover:border-border-strong"
          >
            Open API docs
          </a>
        </div>
      </main>
    </div>
  );
}

function AuthGate() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background text-muted">
        <Loader2 size={20} className="animate-spin" aria-label="Loading APIMon" />
      </div>
    );
  }
  return user ? <AuthenticatedHome /> : <AuthPage />;
}

export default function App() {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 15_000 },
        },
      }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <AuthGate />
      </AuthProvider>
    </QueryClientProvider>
  );
}
