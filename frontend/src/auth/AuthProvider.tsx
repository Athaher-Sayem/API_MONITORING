import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, onUnauthorized, setCsrfToken, type User } from "../lib/api";

interface AuthState {
  user: User | null;
  needsSetup: boolean;
  loading: boolean;
  setup: (input: { name: string; email: string; password: string }) => Promise<void>;
  login: (input: { email: string; password: string }) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const setupStatus = await api<{ needs_setup: boolean; demo_mode?: boolean }>("/auth/setup-status", { auth: false });
      if (setupStatus.needs_setup) {
        setNeedsSetup(true);
        setUser(null);
        return;
      }
      setNeedsSetup(false);
      const me = setupStatus.demo_mode
        ? await api<{ user: User; csrf_token: string }>("/auth/demo-login", { method: "POST", body: {}, auth: false })
        : await api<{ user: User; csrf_token: string }>("/auth/me");
      setCsrfToken(me.csrf_token);
      setUser(me.user);
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    onUnauthorized(() => {
      setUser(null);
      setCsrfToken(null);
    });
    void refresh();
    return () => onUnauthorized(null);
  }, [refresh]);

  const setup = useCallback(async (input: { name: string; email: string; password: string }) => {
    const data = await api<{ user: User; csrf_token: string }>("/auth/setup", {
      method: "POST",
      body: input,
      auth: false,
    });
    setCsrfToken(data.csrf_token);
    setNeedsSetup(false);
    setUser(data.user);
  }, []);

  const login = useCallback(async (input: { email: string; password: string }) => {
    const data = await api<{ user: User; csrf_token: string }>("/auth/login", {
      method: "POST",
      body: input,
      auth: false,
    });
    setCsrfToken(data.csrf_token);
    setUser(data.user);
  }, []);

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      setCsrfToken(null);
      setUser(null);
      setNeedsSetup(false);
    }
  }, []);

  const value = useMemo<AuthState>(
    () => ({ user, needsSetup, loading, setup, login, logout, refresh }),
    [user, needsSetup, loading, setup, login, logout, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}
