import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type Branding } from "./api";
import type { Project } from "./types";

export type TimeRange = "15m" | "1h" | "6h" | "24h" | "7d" | "30d" | "custom";

interface AppContextValue {
  projects: Project[];
  project: Project | null;
  selectedProjectId: string | null;
  setSelectedProjectId: (id: string) => void;
  refreshProjects: () => Promise<unknown>;
  loadingProjects: boolean;
  timeRange: TimeRange;
  setTimeRange: (range: TimeRange) => void;
  customStart: string;
  setCustomStart: (value: string) => void;
  customEnd: string;
  setCustomEnd: (value: string) => void;
  rangeQuery: string;
  refreshSeconds: number;
  setRefreshSeconds: (seconds: number) => void;
  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (collapsed: boolean) => void;
  branding: Branding;
}

const DEFAULT_BRANDING: Branding = {
  product_name: "APIMon",
  tagline: "Self-hosted API observability",
  accent: "#6366F1",
  accent_2: "#8B5CF6",
  powered_by: true,
  logo_url: null,
  favicon_url: null,
};

const AppContext = createContext<AppContextValue | null>(null);

function stored(key: string, fallback: string): string {
  try {
    return window.localStorage.getItem(key) || fallback;
  } catch {
    return fallback;
  }
}

function store(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // ignore storage failures
  }
}

export function rangeQueryFor(range: TimeRange, customStart: string, customEnd: string): string {
  if (range === "custom" && customStart && customEnd) {
    const start = new Date(customStart);
    const end = new Date(customEnd);
    if (!Number.isNaN(start.getTime()) && !Number.isNaN(end.getTime()) && end > start) {
      return `range=custom&start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}`;
    }
    return "range=24h";
  }
  return `range=${range === "custom" ? "24h" : range}`;
}

export function AppProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [selectedProjectId, setSelectedProjectIdState] = useState<string | null>(() => stored("apimon-project", "") || null);
  const [timeRange, setTimeRangeState] = useState<TimeRange>(() => stored("apimon-range", "24h") as TimeRange);
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [refreshSeconds, setRefreshSecondsState] = useState<number>(() => Number(stored("apimon-refresh", "0")) || 0);
  const [commandOpen, setCommandOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsedState] = useState(() => stored("apimon-sidebar", "0") === "1");

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<{ items: Project[]; total: number }>("/projects"),
    refetchInterval: 60_000,
  });
  const brandingQuery = useQuery({
    queryKey: ["branding"],
    queryFn: () => api<Branding>("/branding", { auth: false }),
    staleTime: 60_000,
  });

  const projects = useMemo(() => projectsQuery.data?.items ?? [], [projectsQuery.data]);
  const project = useMemo(
    () => projects.find((item) => item.id === selectedProjectId) ?? projects[0] ?? null,
    [projects, selectedProjectId],
  );

  useEffect(() => {
    if (project && project.id !== selectedProjectId) {
      setSelectedProjectIdState(project.id);
    }
  }, [project, selectedProjectId]);

  useEffect(() => {
    if (!brandingQuery.data) return;
    const root = document.documentElement;
    if (brandingQuery.data.accent) root.style.setProperty("--primary", brandingQuery.data.accent);
    if (brandingQuery.data.accent_2) root.style.setProperty("--primary-2", brandingQuery.data.accent_2);
  }, [brandingQuery.data]);

  useEffect(() => {
    if (refreshSeconds <= 0 || !project) return;
    const timer = window.setInterval(() => {
      void queryClient.invalidateQueries();
    }, refreshSeconds * 1000);
    return () => window.clearInterval(timer);
  }, [refreshSeconds, project, queryClient]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandOpen((open) => !open);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const setSelectedProjectId = useCallback((id: string) => {
    setSelectedProjectIdState(id);
    store("apimon-project", id);
    setCommandOpen(false);
  }, []);
  const setTimeRange = useCallback((range: TimeRange) => {
    setTimeRangeState(range);
    store("apimon-range", range);
  }, []);
  const setRefreshSeconds = useCallback((seconds: number) => {
    setRefreshSecondsState(seconds);
    store("apimon-refresh", String(seconds));
  }, []);
  const setSidebarCollapsed = useCallback((collapsed: boolean) => {
    setSidebarCollapsedState(collapsed);
    store("apimon-sidebar", collapsed ? "1" : "0");
  }, []);
  const refreshProjects = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ["projects"] });
  }, [queryClient]);

  const value = useMemo<AppContextValue>(
    () => ({
      projects,
      project,
      selectedProjectId: project?.id ?? null,
      setSelectedProjectId,
      refreshProjects,
      loadingProjects: projectsQuery.isLoading,
      timeRange,
      setTimeRange,
      customStart,
      setCustomStart,
      customEnd,
      setCustomEnd,
      rangeQuery: rangeQueryFor(timeRange, customStart, customEnd),
      refreshSeconds,
      setRefreshSeconds,
      commandOpen,
      setCommandOpen,
      sidebarCollapsed,
      setSidebarCollapsed,
      branding: brandingQuery.data ?? DEFAULT_BRANDING,
    }),
    [
      projects,
      project,
      setSelectedProjectId,
      refreshProjects,
      projectsQuery.isLoading,
      timeRange,
      setTimeRange,
      customStart,
      customEnd,
      refreshSeconds,
      setRefreshSeconds,
      commandOpen,
      sidebarCollapsed,
      setSidebarCollapsed,
      brandingQuery.data,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const context = useContext(AppContext);
  if (!context) throw new Error("useApp must be used inside AppProvider");
  return context;
}
