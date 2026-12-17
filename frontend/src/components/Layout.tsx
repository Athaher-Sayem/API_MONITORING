import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Command } from "cmdk";
import {
  Activity,
  Bell,
  BellRing,
  CalendarClock,
  ChevronsLeft,
  ChevronsRight,
  FileBarChart,
  LayoutDashboard,
  LogOut,
  Menu,
  RadioTower,
  Radar,
  Search,
  Settings,
  Siren,
  UserRound,
  Waypoints,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { useApp } from "../lib/app-context";
import { timeAgo } from "../lib/format";
import type { Endpoint } from "../lib/types";
import { useAuth } from "../auth/AuthProvider";
import { Logo } from "./Logo";
import { ThemeToggle } from "./ThemeToggle";
import { Badge, Dialog, DialogContent, Input, MethodBadge, Select } from "./ui";
import { cn } from "../lib/format";

const NAV_ITEMS = [
  { to: "/overview", label: "Overview", icon: LayoutDashboard },
  { to: "/endpoints", label: "Endpoints", icon: Waypoints },
  { to: "/discovery", label: "Discovery", icon: Radar },
  { to: "/incidents", label: "Incidents", icon: Siren },
  { to: "/real-traffic", label: "Real Traffic", icon: RadioTower },
  { to: "/alerts", label: "Alerts", icon: BellRing },
  { to: "/maintenance", label: "Maintenance", icon: CalendarClock },
  { to: "/reports", label: "Reports", icon: FileBarChart },
  { to: "/settings", label: "Settings", icon: Settings },
];

const RANGE_OPTIONS = [
  { value: "15m", label: "Last 15 minutes" },
  { value: "1h", label: "Last hour" },
  { value: "6h", label: "Last 6 hours" },
  { value: "24h", label: "Last 24 hours" },
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
  { value: "custom", label: "Custom range" },
];

export function Layout() {
  const {
    project,
    projects,
    setSelectedProjectId,
    timeRange,
    setTimeRange,
    customStart,
    setCustomStart,
    customEnd,
    setCustomEnd,
    refreshSeconds,
    setRefreshSeconds,
    commandOpen,
    setCommandOpen,
    sidebarCollapsed,
    setSidebarCollapsed,
    branding,
  } = useApp();
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [live, setLive] = useState<"live" | "reconnecting">("reconnecting");
  const invalidateTimer = useRef<number | null>(null);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!project || typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/v1/events?project_id=${project.id}`);
    setLive("reconnecting");
    source.onopen = () => setLive("live");
    source.onerror = () => setLive("reconnecting");
    source.onmessage = (event) => {
      setLive("live");
      if (event.data.includes('"type":"connected"')) return;
      if (invalidateTimer.current) window.clearTimeout(invalidateTimer.current);
      invalidateTimer.current = window.setTimeout(() => {
        void queryClient.invalidateQueries();
      }, 700);
    };
    return () => {
      source.close();
      if (invalidateTimer.current) window.clearTimeout(invalidateTimer.current);
    };
  }, [project, queryClient]);

  const paletteQuery = useQuery({
    queryKey: ["endpoints", "palette", project?.id],
    queryFn: () => api<{ items: Endpoint[] }>(`/projects/${project!.id}/endpoints?page_size=200&sort=path`),
    enabled: commandOpen && Boolean(project),
  });

  function go(path: string) {
    setCommandOpen(false);
    setMobileOpen(false);
    navigate(path);
  }

  const sidebar = (
    <div className="flex h-full flex-col">
      <div className={cn("flex h-14 items-center border-b border-border px-4", sidebarCollapsed ? "justify-center px-2" : "justify-between")}>
        {sidebarCollapsed ? (
          <Logo size="sm" productName="" />
        ) : (
          <Logo size="sm" productName={branding.product_name} />
        )}
        <button
          type="button"
          onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
          className={cn("hidden rounded-lg p-1.5 text-muted hover:bg-elevated hover:text-foreground lg:inline-flex", sidebarCollapsed && "hidden")}
          aria-label="Collapse sidebar"
        >
          <ChevronsLeft size={15} />
        </button>
      </div>

      {!sidebarCollapsed && (
        <div className="border-b border-border px-3 py-3">
          <label htmlFor="project-switcher" className="mb-1.5 block px-1 text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">
            Project
          </label>
          <Select
            id="project-switcher"
            value={project?.id ?? ""}
            onChange={(event) => setSelectedProjectId(event.target.value)}
            className="h-8 bg-surface text-xs font-medium"
          >
            {projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </Select>
        </div>
      )}
      {sidebarCollapsed && (
        <div className="flex justify-center border-b border-border py-2">
          <button
            type="button"
            onClick={() => setSidebarCollapsed(false)}
            className="rounded-lg p-1.5 text-muted hover:bg-elevated hover:text-foreground"
            aria-label="Expand sidebar"
            title={project?.name}
          >
            <ChevronsRight size={15} />
          </button>
        </div>
      )}

      <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-3" aria-label="Primary">
        {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            title={sidebarCollapsed ? label : undefined}
            className={({ isActive }) =>
              cn(
                "group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors",
                sidebarCollapsed && "justify-center px-2",
                isActive
                  ? "bg-primary/10 text-foreground shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--primary)_22%,transparent)]"
                  : "text-muted hover:bg-elevated hover:text-foreground",
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon size={16} className={isActive ? "text-primary" : "text-muted group-hover:text-foreground"} aria-hidden="true" />
                {!sidebarCollapsed && <span>{label}</span>}
                {!sidebarCollapsed && label === "Incidents" && (project?.open_incident_count ?? 0) > 0 && (
                  <span className="ml-auto rounded-full bg-danger/15 px-1.5 py-0.5 text-[10px] font-semibold text-danger">
                    {project?.open_incident_count}
                  </span>
                )}
              </>
            )}
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-border p-3">
        {!sidebarCollapsed ? (
          <button
            type="button"
            onClick={() => go("/settings")}
            className="flex w-full items-center gap-2.5 rounded-lg border border-border bg-background/50 px-2.5 py-2 text-left transition-colors hover:border-border-strong"
          >
            <Badge tone={branding.license_status === "active" ? "success" : "primary"}>
              {branding.license_status === "active" ? "Licensed" : "Trial"}
            </Badge>
            <span className="truncate text-[11px] text-muted">Self-hosted</span>
          </button>
        ) : (
          <div className="flex justify-center">
            <Badge tone={branding.license_status === "active" ? "success" : "primary"}>{(branding.license_status === "active" ? "L" : "T")}</Badge>
          </div>
        )}
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Desktop sidebar */}
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-30 hidden border-r border-border bg-surface/70 backdrop-blur-xl transition-[width] lg:block",
          sidebarCollapsed ? "w-[68px]" : "w-60",
        )}
      >
        {sidebar}
      </aside>

      {/* Mobile sidebar */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button type="button" aria-label="Close navigation" className="absolute inset-0 bg-[var(--overlay)]" onClick={() => setMobileOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-border bg-surface shadow-2xl">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-4 rounded-lg p-1.5 text-muted hover:bg-elevated hover:text-foreground"
              aria-label="Close navigation"
            >
              <X size={16} />
            </button>
            {sidebar}
          </aside>
        </div>
      )}

      <div className={cn("flex min-h-screen flex-col transition-[padding] lg:pl-60", sidebarCollapsed && "lg:pl-[68px]")}>
        <header className="sticky top-0 z-20 border-b border-border bg-surface/80 backdrop-blur-xl">
          <div className="flex h-14 items-center gap-2 px-4 sm:px-6">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted hover:bg-elevated hover:text-foreground lg:hidden"
              aria-label="Open navigation"
            >
              <Menu size={17} />
            </button>
            <button
              type="button"
              onClick={() => setCommandOpen(true)}
              className="group flex h-8 min-w-0 flex-1 items-center gap-2 rounded-lg border border-border bg-background/60 px-2.5 text-xs text-muted transition-colors hover:border-border-strong hover:text-foreground sm:max-w-[340px]"
            >
              <Search size={14} aria-hidden="true" />
              <span className="truncate">Search endpoints, incidents, settings…</span>
              <kbd className="ml-auto hidden rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] font-medium text-muted sm:inline">⌘K</kbd>
            </button>

            <div className="ml-auto flex items-center gap-1.5">
              <Select
                aria-label="Time range"
                value={timeRange}
                onChange={(event) => setTimeRange(event.target.value as typeof timeRange)}
                className="hidden h-8 w-[148px] bg-background/60 text-xs sm:block"
              >
                {RANGE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
              <Select
                aria-label="Auto refresh"
                value={String(refreshSeconds)}
                onChange={(event) => setRefreshSeconds(Number(event.target.value))}
                className="hidden h-8 w-[112px] bg-background/60 text-xs md:block"
              >
                <option value="0">Auto-refresh off</option>
                <option value="15">Every 15s</option>
                <option value="30">Every 30s</option>
                <option value="60">Every minute</option>
                <option value="300">Every 5 min</option>
              </Select>
              <span
                className="hidden items-center gap-1.5 rounded-lg border border-border bg-background/60 px-2 py-1.5 text-[11px] font-medium text-muted xl:inline-flex"
                title={live === "live" ? "Live updates connected" : "Reconnecting to live updates"}
              >
                <span className={cn("inline-block h-1.5 w-1.5 rounded-full", live === "live" ? "live-dot bg-success text-success" : "bg-warning")} />
                {live === "live" ? "Live" : "Reconnecting"}
              </span>
              <ThemeToggle compact />
              <NavLink
                to="/incidents"
                className="relative inline-flex h-8 w-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-elevated hover:text-foreground"
                aria-label={`Incidents, ${project?.open_incident_count ?? 0} open`}
                title="Open incidents"
              >
                <Bell size={15} aria-hidden="true" />
                {(project?.open_incident_count ?? 0) > 0 && (
                  <span className="absolute -right-0.5 -top-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-danger px-1 text-[9px] font-bold text-white">
                    {project?.open_incident_count}
                  </span>
                )}
              </NavLink>

              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button
                    type="button"
                    className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-border bg-elevated text-xs font-semibold text-foreground transition-colors hover:border-border-strong"
                    aria-label="User menu"
                  >
                    {user?.name?.slice(0, 1).toUpperCase() || <UserRound size={14} />}
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="end"
                    sideOffset={6}
                    className="z-50 min-w-[210px] rounded-xl border border-border bg-surface p-1.5 shadow-2xl"
                  >
                    <div className="px-2.5 py-2">
                      <p className="truncate text-sm font-medium text-foreground">{user?.name}</p>
                      <p className="truncate text-xs text-muted">{user?.email}</p>
                      <Badge tone="neutral" className="mt-1.5">
                        {user?.role}
                      </Badge>
                    </div>
                    <DropdownMenu.Separator className="my-1 h-px bg-border" />
                    <DropdownMenu.Item
                      onSelect={() => go("/settings")}
                      className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-foreground outline-none data-[highlighted]:bg-elevated"
                    >
                      <Settings size={14} /> Account & settings
                    </DropdownMenu.Item>
                    <DropdownMenu.Item
                      onSelect={() => void logout()}
                      className="flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-danger outline-none data-[highlighted]:bg-danger/10"
                    >
                      <LogOut size={14} /> Sign out
                    </DropdownMenu.Item>
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            </div>
          </div>
          {timeRange === "custom" && (
            <div className="flex flex-wrap items-center gap-2 border-t border-border px-4 py-2 sm:px-6">
              <span className="text-[11px] font-medium uppercase tracking-wider text-muted">Custom range</span>
              <Input
                type="datetime-local"
                aria-label="Range start"
                value={customStart}
                onChange={(event) => setCustomStart(event.target.value)}
                className="h-8 w-auto text-xs"
              />
              <span className="text-xs text-muted">to</span>
              <Input
                type="datetime-local"
                aria-label="Range end"
                value={customEnd}
                onChange={(event) => setCustomEnd(event.target.value)}
                className="h-8 w-auto text-xs"
              />
              {(!customStart || !customEnd) && <span className="text-xs text-warning">Pick both dates to apply the custom range.</span>}
            </div>
          )}
        </header>

        <main className="mx-auto w-full max-w-[1600px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <Outlet />
        </main>
      </div>

      <Dialog open={commandOpen} onOpenChange={setCommandOpen}>
        <DialogContent title="Command palette" description="Jump to a page, endpoint, or incident." className="p-4">
          <Command className="flex flex-col">
            <Command.Input
              autoFocus
              placeholder="Type a command or search…"
              className="h-10 w-full rounded-lg border border-border bg-background/60 px-3 text-sm text-foreground outline-none placeholder:text-muted/60 focus:border-primary"
            />
            <Command.List className="mt-2 max-h-[380px] overflow-y-auto py-1 [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[10px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-[0.12em] [&_[cmdk-group-heading]]:text-muted">
              <Command.Empty className="py-8 text-center text-sm text-muted">No matching commands or endpoints.</Command.Empty>
              <Command.Group heading="Navigate">
                {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
                  <Command.Item
                    key={to}
                    value={`page ${label}`}
                    onSelect={() => go(to)}
                    className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-2 text-sm text-foreground outline-none data-[selected=true]:bg-elevated"
                  >
                    <Icon size={15} className="text-muted" />
                    {label}
                  </Command.Item>
                ))}
              </Command.Group>
              {(paletteQuery.data?.items?.length ?? 0) > 0 && (
                <Command.Group heading="Endpoints">
                  {paletteQuery.data!.items.map((endpoint) => (
                    <Command.Item
                      key={endpoint.id}
                      value={`endpoint ${endpoint.method} ${endpoint.path} ${endpoint.service_name || ""}`}
                      onSelect={() => go(`/endpoints/${endpoint.id}`)}
                      className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-2 text-sm text-foreground outline-none data-[selected=true]:bg-elevated"
                    >
                      <MethodBadge method={endpoint.method} />
                      <span className="mono truncate text-xs">{endpoint.path}</span>
                      <span className="ml-auto shrink-0 text-[11px] text-muted">{endpoint.service_name}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
              )}
              <Command.Group heading="Account">
                <Command.Item value="sign out" onSelect={() => void logout()} className="flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-2 text-sm text-danger outline-none data-[selected=true]:bg-danger/10">
                  <LogOut size={15} /> Sign out
                </Command.Item>
              </Command.Group>
            </Command.List>
          </Command>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export function LiveDot() {
  return <Activity size={12} className="text-success" aria-hidden="true" />;
}

export function lastUpdatedLabel(value: string | null | undefined): string {
  return timeAgo(value);
}
