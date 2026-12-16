import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpDown,
  Bookmark,
  Check,
  ChevronRight,
  FolderTree,
  GitPullRequest,
  List,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { cn, formatMs, formatPercent, statusCodeTone, timeAgo } from "../lib/format";
import type { Endpoint, ProjectOverview, ScanDiff, ScanRun } from "../lib/types";
import { useToast } from "../components/Toast";
import {
  Badge,
  Button,
  Card,
  ConfidenceBadge,
  Dialog,
  DialogContent,
  EmptyState,
  ErrorState,
  Field,
  Input,
  MethodBadge,
  PageHeader,
  Select,
  Skeleton,
  StatusBadge,
  Textarea,
} from "../components/ui";

interface Filters {
  search: string;
  method: string;
  status: string;
  service: string;
  confidence: string;
  view: "table" | "tree";
}

const DEFAULT_FILTERS: Filters = { search: "", method: "all", status: "all", service: "all", confidence: "all", view: "table" };

interface SavedView {
  id: string;
  name: string;
  page: string;
  config: Partial<Filters>;
}

interface OverviewEndpoint extends Endpoint {
  count?: number;
  avg_ms?: number;
  p95_ms?: number;
  uptime_percent?: number;
  error_rate?: number;
}

function diffLabel(diff: ScanDiff): string {
  const data = (diff.after || diff.before || {}) as Record<string, unknown>;
  return `${String(data.method || "?")} ${String(data.path || "")}`;
}

export function EndpointsPage() {
  const { project } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [filters, setFilters] = useState<Filters>(DEFAULT_FILTERS);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [sortBy, setSortBy] = useState<"path" | "method" | "uptime" | "latency">("path");
  const [addOpen, setAddOpen] = useState(false);
  const [saveViewOpen, setSaveViewOpen] = useState(false);
  const [viewName, setViewName] = useState("");
  const [scan, setScan] = useState<ScanRun | null>(null);
  const [scanOpen, setScanOpen] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [writeConfirmOpen, setWriteConfirmOpen] = useState(false);
  const [writeAcknowledged, setWriteAcknowledged] = useState(false);

  // Manual add form
  const [newMethod, setNewMethod] = useState("GET");
  const [newPath, setNewPath] = useState("");
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [newGroup, setNewGroup] = useState("manual");

  const endpointsQuery = useQuery({
    queryKey: ["endpoints", project?.id, "all"],
    queryFn: () => api<{ items: Endpoint[]; total: number }>(`/projects/${project!.id}/endpoints?page_size=500&sort=path`),
    enabled: Boolean(project),
  });
  const overviewQuery = useQuery({
    queryKey: ["overview", project?.id, "endpoints-24h"],
    queryFn: () => api<ProjectOverview>(`/projects/${project!.id}/overview?range=24h`),
    enabled: Boolean(project),
  });
  const viewsQuery = useQuery({
    queryKey: ["saved-views", project?.id],
    queryFn: () => api<{ items: SavedView[] }>(`/projects/${project!.id}/saved-views?page=endpoints`),
    enabled: Boolean(project),
  });

  const metricsById = useMemo(() => {
    const map = new Map<string, EndpointOverviewRowLike>();
    for (const row of overviewQuery.data?.endpoints ?? []) map.set(row.endpoint_id, row);
    return map;
  }, [overviewQuery.data]);

  const services = useMemo(() => Array.from(new Set((endpointsQuery.data?.items ?? []).map((e) => e.service_name || ""))).filter(Boolean), [endpointsQuery.data]);
  const filtered = useMemo(() => {
    const items: OverviewEndpoint[] = (endpointsQuery.data?.items ?? []).map((endpoint) => ({ ...endpoint, ...(metricsById.get(endpoint.id) || {}) }));
    const query = filters.search.trim().toLowerCase();
    let result = items.filter((endpoint) => {
      if (query && !`${endpoint.method} ${endpoint.path} ${endpoint.name || ""} ${endpoint.description || ""} ${endpoint.service_name || ""}`.toLowerCase().includes(query)) return false;
      if (filters.method !== "all" && endpoint.method !== filters.method) return false;
      if (filters.service !== "all" && endpoint.service_name !== filters.service) return false;
      if (filters.confidence !== "all" && endpoint.confidence !== filters.confidence) return false;
      if (filters.status === "active" && endpoint.is_paused) return false;
      if (filters.status === "paused" && !endpoint.is_paused) return false;
      if (["healthy", "degraded", "down", "unknown"].includes(filters.status) && (endpoint.is_paused || endpoint.status !== filters.status)) return false;
      return true;
    });
    result = [...result].sort((a, b) => {
      if (sortBy === "method") return a.method.localeCompare(b.method) || a.path.localeCompare(b.path);
      if (sortBy === "uptime") return (a.uptime_percent ?? 100) - (b.uptime_percent ?? 100);
      if (sortBy === "latency") return (b.avg_ms ?? 0) - (a.avg_ms ?? 0);
      return a.path.localeCompare(b.path);
    });
    return result;
  }, [endpointsQuery.data, metricsById, filters, sortBy]);

  const activeFilterCount = [filters.search, filters.method !== "all", filters.status !== "all", filters.service !== "all", filters.confidence !== "all"].filter(Boolean).length;

  function toggleSelected(id: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setSelected((current) => (current.size === filtered.length ? new Set() : new Set(filtered.map((e) => e.id))));
  }

  async function refreshAll() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["endpoints", project?.id] }),
      queryClient.invalidateQueries({ queryKey: ["overview", project?.id] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
    ]);
  }

  async function bulkAction(action: "pause" | "resume" | "delete", safetyAcknowledged = false) {
    if (!project || selected.size === 0) return;
    if (action === "delete" && !window.confirm(`Remove ${selected.size} endpoint(s) from monitoring? Historical data stays available.`)) return;
    setBusyAction(action);
    try {
      await api(`/projects/${project.id}/endpoints/bulk`, {
        method: "POST",
        body: { action, endpoint_ids: Array.from(selected), safety_acknowledged: safetyAcknowledged },
      });
      toast.success(action === "delete" ? "Endpoints removed" : action === "pause" ? "Endpoints paused" : "Endpoints resumed", `${selected.size} endpoint(s) updated.`);
      setSelected(new Set());
      setWriteConfirmOpen(false);
      setWriteAcknowledged(false);
      await refreshAll();
    } catch (err) {
      toast.error("Bulk action failed", errorMessage(err));
    } finally {
      setBusyAction(null);
    }
  }

  function requestResume() {
    const items = (endpointsQuery.data?.items ?? []).filter((endpoint) => selected.has(endpoint.id));
    const hasWrite = items.some((endpoint) => !["GET", "HEAD"].includes(endpoint.method));
    if (hasWrite) {
      setWriteAcknowledged(false);
      setWriteConfirmOpen(true);
    } else {
      void bulkAction("resume");
    }
  }

  async function createEndpoint(event: FormEvent) {
    event.preventDefault();
    if (!project) return;
    setBusyAction("create");
    try {
      await api(`/projects/${project.id}/endpoints`, {
        method: "POST",
        body: { method: newMethod, path: newPath.trim(), name: newName.trim() || null, description: newDescription.trim() || null, group_name: newGroup.trim() || "manual" },
      });
      toast.success("Endpoint added", `${newMethod} ${newPath} is now in the catalog.`);
      setAddOpen(false);
      setNewPath("");
      setNewName("");
      setNewDescription("");
      await refreshAll();
    } catch (err) {
      toast.error("Could not add endpoint", errorMessage(err));
    } finally {
      setBusyAction(null);
    }
  }

  async function saveView(event: FormEvent) {
    event.preventDefault();
    if (!project || !viewName.trim()) return;
    setBusyAction("save-view");
    try {
      await api(`/projects/${project.id}/saved-views`, { method: "POST", body: { name: viewName.trim(), page: "endpoints", config: filters } });
      setViewName("");
      setSaveViewOpen(false);
      await queryClient.invalidateQueries({ queryKey: ["saved-views", project.id] });
      toast.success("View saved");
    } catch (err) {
      toast.error("Could not save view", errorMessage(err));
    } finally {
      setBusyAction(null);
    }
  }

  async function deleteView(id: string) {
    if (!project) return;
    await api(`/projects/${project.id}/saved-views/${id}`, { method: "DELETE" });
    await queryClient.invalidateQueries({ queryKey: ["saved-views", project.id] });
  }

  async function rescan() {
    if (!project) return;
    if (!project.repo_url) {
      toast.error("No repository URL", "Add a repository URL in Settings or upload a ZIP from the project settings.");
      return;
    }
    setScanning(true);
    setScan(null);
    setScanOpen(true);
    try {
      const result = await api<ScanRun>(`/projects/${project.id}/scans`, { method: "POST", body: { source_ref: project.repo_url, branch: project.default_branch || undefined } });
      setScan(result);
      await refreshAll();
    } catch (err) {
      toast.error("Scan failed", errorMessage(err));
      setScanOpen(false);
    } finally {
      setScanning(false);
    }
  }

  async function reviewDiff(diff: ScanDiff, decision: "approve" | "reject") {
    if (!scan) return;
    setBusyAction(diff.id);
    try {
      await api(`/scans/${scan.id}/diffs/${diff.id}/${decision}`, { method: "POST" });
      setScan((current) => (current ? { ...current, diffs: current.diffs.map((item) => (item.id === diff.id ? { ...item, status: decision === "approve" ? "approved" : "rejected" } : item)) } : current));
      await refreshAll();
    } catch (err) {
      toast.error("Review failed", errorMessage(err));
    } finally {
      setBusyAction(null);
    }
  }

  async function bulkReview(decision: "approve" | "reject") {
    if (!scan) return;
    setBusyAction(`bulk-${decision}`);
    try {
      await api(`/scans/${scan.id}/${decision}`, { method: "POST", body: {} });
      setScan((current) => current ? { ...current, diffs: current.diffs.map((d) => (d.status === "pending" ? { ...d, status: decision === "approve" ? "approved" : "rejected" } : d)) } : current);
      await refreshAll();
      toast.success(decision === "approve" ? "Catalog updated" : "Changes rejected");
    } catch (err) {
      toast.error("Review failed", errorMessage(err));
    } finally {
      setBusyAction(null);
    }
  }

  if (!project) return null;
  const pendingDiffs = (scan?.diffs ?? []).filter((diff) => diff.status === "pending");

  return (
    <div>
      <PageHeader
        title="Endpoints"
        description={`${endpointsQuery.data?.total ?? 0} endpoints in the API catalog · write methods stay paused until acknowledged.`}
        actions={
          <>
            <Button size="sm" variant="secondary" onClick={() => setAddOpen(true)}><Plus size={14} /> Add endpoint</Button>
            <Button size="sm" variant="primary" onClick={() => void rescan()} loading={scanning}><GitPullRequest size={14} /> Rescan repository</Button>
          </>
        }
      />

      {viewsQuery.data && viewsQuery.data.items.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-muted"><Bookmark size={12} /> Saved views</span>
          {viewsQuery.data.items.map((view) => (
            <span key={view.id} className="inline-flex items-center gap-1 rounded-full border border-border bg-surface pl-2.5 pr-1 py-0.5 text-xs">
              <button type="button" className="font-medium text-foreground hover:text-primary" onClick={() => setFilters({ ...DEFAULT_FILTERS, ...view.config })}>{view.name}</button>
              <button type="button" onClick={() => void deleteView(view.id)} className="rounded-full p-1 text-muted hover:bg-elevated hover:text-danger" aria-label={`Delete saved view ${view.name}`}><X size={11} /></button>
            </span>
          ))}
        </div>
      )}

      <Card className="mb-4 p-3.5">
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[210px] flex-1">
              <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
              <Input value={filters.search} onChange={(event) => setFilters({ ...filters, search: event.target.value })} placeholder="Search path, name, description…" className="h-8 pl-8 text-xs" />
            </div>
            <Select aria-label="Filter by method" value={filters.method} onChange={(event) => setFilters({ ...filters, method: event.target.value })} className="h-8 w-auto bg-background/60 text-xs">
              {["all", "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"].map((method) => <option key={method} value={method}>{method === "all" ? "All methods" : method}</option>)}
            </Select>
            <Select aria-label="Filter by status" value={filters.status} onChange={(event) => setFilters({ ...filters, status: event.target.value })} className="h-8 w-auto bg-background/60 text-xs">
              <option value="all">All statuses</option><option value="active">Active (unpaused)</option><option value="paused">Paused</option><option value="healthy">Healthy</option><option value="degraded">Degraded</option><option value="down">Down</option><option value="unknown">No data</option>
            </Select>
            <Select aria-label="Filter by service" value={filters.service} onChange={(event) => setFilters({ ...filters, service: event.target.value })} className="h-8 w-auto bg-background/60 text-xs">
              <option value="all">All services</option>{services.map((service) => <option key={service} value={service}>{service}</option>)}
            </Select>
            <Select aria-label="Filter by confidence" value={filters.confidence} onChange={(event) => setFilters({ ...filters, confidence: event.target.value })} className="h-8 w-auto bg-background/60 text-xs">
              <option value="all">All confidence</option><option value="high">High confidence</option><option value="medium">Medium confidence</option><option value="low">Low confidence</option>
            </Select>
            <Select aria-label="Sort endpoints" value={sortBy} onChange={(event) => setSortBy(event.target.value as typeof sortBy)} className="h-8 w-auto bg-background/60 text-xs">
              <option value="path">Sort: path</option><option value="method">Sort: method</option><option value="uptime">Sort: uptime (low first)</option><option value="latency">Sort: latency (high first)</option>
            </Select>
            <div className="inline-flex rounded-lg border border-border bg-background/60 p-0.5">
              <button type="button" onClick={() => setFilters({ ...filters, view: "table" })} className={cn("inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs", filters.view === "table" ? "bg-surface text-foreground shadow-sm" : "text-muted")}><List size={13} /> Table</button>
              <button type="button" onClick={() => setFilters({ ...filters, view: "tree" })} className={cn("inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs", filters.view === "tree" ? "bg-surface text-foreground shadow-sm" : "text-muted")}><FolderTree size={13} /> Tree</button>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
            <span>Showing <span className="font-medium text-foreground">{filtered.length}</span> of {endpointsQuery.data?.total ?? 0}</span>
            {activeFilterCount > 0 && <button type="button" className="text-primary hover:underline" onClick={() => setFilters({ ...DEFAULT_FILTERS, view: filters.view })}>Clear {activeFilterCount} filter{activeFilterCount === 1 ? "" : "s"}</button>}
            <span className="ml-auto flex items-center gap-2">
              <Button size="sm" variant="ghost" onClick={() => setSaveViewOpen(true)}><Bookmark size={13} /> Save view</Button>
              <Button size="sm" variant="ghost" onClick={() => void refreshAll()}><RefreshCw size={13} /> Refresh</Button>
            </span>
          </div>
        </div>
      </Card>

      {selected.size > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-primary/25 bg-primary/5 px-3.5 py-2.5">
          <span className="text-xs font-medium text-foreground">{selected.size} selected</span>
          <Button size="sm" variant="secondary" onClick={() => void bulkAction("pause")} loading={busyAction === "pause"}><Pause size={13} /> Pause</Button>
          <Button size="sm" variant="secondary" onClick={requestResume} loading={busyAction === "resume"}><Play size={13} /> Resume</Button>
          <Button size="sm" variant="danger" onClick={() => void bulkAction("delete")} loading={busyAction === "delete"}><Trash2 size={13} /> Delete</Button>
          <button type="button" className="ml-auto text-xs text-muted hover:text-foreground" onClick={() => setSelected(new Set())}>Clear selection</button>
        </div>
      )}

      {endpointsQuery.isLoading ? (
        <Card className="space-y-2 p-4">{Array.from({ length: 7 }).map((_, index) => <Skeleton key={index} className="h-11" />)}</Card>
      ) : endpointsQuery.isError ? (
        <ErrorState message={errorMessage(endpointsQuery.error)} onRetry={() => void endpointsQuery.refetch()} />
      ) : (endpointsQuery.data?.items.length ?? 0) === 0 ? (
        <Card><EmptyState icon={<FolderTree size={18} />} title="No endpoints in the catalog yet" description="Rescan the repository or add an endpoint manually to start monitoring." action={<div className="flex gap-2"><Button variant="primary" onClick={() => void rescan()}><GitPullRequest size={14} /> Rescan repository</Button><Button onClick={() => setAddOpen(true)}><Plus size={14} /> Add endpoint</Button></div>} /></Card>
      ) : filtered.length === 0 ? (
        <Card><EmptyState icon={<Search size={18} />} title="No endpoints match these filters" description="Try clearing filters or searching for a different path." action={<Button size="sm" onClick={() => setFilters({ ...DEFAULT_FILTERS, view: filters.view })}>Clear filters</Button>} /></Card>
      ) : filters.view === "tree" ? (
        <div className="space-y-4">
          {Object.entries(
            filtered.reduce<Record<string, Record<string, OverviewEndpoint[]>>>((acc, endpoint) => {
              const service = endpoint.service_name || "Default service";
              const group = endpoint.group_name || "root";
              acc[service] = acc[service] || {};
              acc[service][group] = acc[service][group] || [];
              acc[service][group].push(endpoint);
              return acc;
            }, {}),
          ).map(([service, groups]) => (
            <Card key={service} className="overflow-hidden">
              <div className="flex items-center gap-2 border-b border-border bg-elevated/50 px-4 py-3"><FolderTree size={15} className="text-primary" /><span className="text-sm font-semibold">{service}</span><span className="ml-auto text-xs text-muted">{Object.values(groups).flat().length} endpoints</span></div>
              <div className="divide-y divide-border">
                {Object.entries(groups).map(([group, items]) => (
                  <details key={group} open className="group">
                    <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5 text-xs font-medium text-muted hover:bg-elevated/40"><ChevronRight size={13} className="transition-transform group-open:rotate-90" /> {group} <span className="ml-auto">{items.length}</span></summary>
                    <ul className="divide-y divide-border border-t border-border">
                      {items.map((endpoint) => (
                        <li key={endpoint.id} className="flex flex-wrap items-center gap-2.5 bg-surface px-8 py-2.5 text-xs">
                          <input type="checkbox" checked={selected.has(endpoint.id)} onChange={() => toggleSelected(endpoint.id)} aria-label={`Select ${endpoint.method} ${endpoint.path}`} className="h-3.5 w-3.5 accent-[var(--primary)]" />
                          <MethodBadge method={endpoint.method} />
                          <Link to={`/endpoints/${endpoint.id}`} className="mono min-w-0 flex-1 truncate text-foreground hover:text-primary">{endpoint.path}</Link>
                          <StatusBadge status={endpoint.status} />
                          <span className="w-16 text-right tabular text-muted">{endpoint.count ? formatMs(endpoint.avg_ms) : "—"}</span>
                          <ConfidenceBadge confidence={endpoint.confidence} />
                        </li>
                      ))}
                    </ul>
                  </details>
                ))}
              </div>
            </Card>
          ))}
        </div>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[980px] text-left text-xs">
              <thead className="border-b border-border bg-elevated/50 text-[11px] uppercase tracking-wider text-muted">
                <tr>
                  <th className="w-9 px-3 py-2.5"><input type="checkbox" checked={selected.size > 0 && selected.size === filtered.length} onChange={toggleAll} aria-label="Select all visible endpoints" className="h-3.5 w-3.5 accent-[var(--primary)]" /></th>
                  <th className="px-3 py-2.5 font-medium"><button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setSortBy(sortBy === "method" ? "path" : "method")}>Endpoint <ArrowUpDown size={11} /></button></th>
                  <th className="px-3 py-2.5 font-medium">Service / group</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 font-medium">Last code</th>
                  <th className="px-3 py-2.5 font-medium">Avg / p95 (24h)</th>
                  <th className="px-3 py-2.5 font-medium">Uptime 24h</th>
                  <th className="px-3 py-2.5 font-medium">Confidence</th>
                  <th className="px-3 py-2.5 font-medium">Last checked</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {filtered.map((endpoint) => (
                  <tr key={endpoint.id} className={cn("transition-colors hover:bg-elevated/40", selected.has(endpoint.id) && "bg-primary/5")}>
                    <td className="px-3 py-2.5"><input type="checkbox" checked={selected.has(endpoint.id)} onChange={() => toggleSelected(endpoint.id)} aria-label={`Select ${endpoint.method} ${endpoint.path}`} className="h-3.5 w-3.5 accent-[var(--primary)]" /></td>
                    <td className="max-w-[360px] px-3 py-2.5">
                      <div className="flex items-center gap-2.5">
                        <MethodBadge method={endpoint.method} />
                        <div className="min-w-0">
                          <Link to={`/endpoints/${endpoint.id}`} className="mono block truncate text-xs font-medium text-foreground hover:text-primary">{endpoint.path}</Link>
                          <div className="mt-0.5 flex items-center gap-1.5">
                            {endpoint.name && <span className="truncate text-[11px] text-muted">{endpoint.name}</span>}
                            <Badge tone="neutral" className="text-[9px]">{endpoint.source_origin}</Badge>
                            {endpoint.is_manual && <Badge tone="info" className="text-[9px]">manual</Badge>}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-muted"><span className="block max-w-[150px] truncate">{endpoint.service_name}</span><span className="block text-[11px] text-muted/80">{endpoint.group_name || "root"}</span></td>
                    <td className="px-3 py-2.5"><StatusBadge status={endpoint.status} /></td>
                    <td className={cn("px-3 py-2.5 font-mono font-medium tabular", statusCodeTone(endpoint.last_status_code))}>{endpoint.last_status_code ?? "—"}</td>
                    <td className="px-3 py-2.5 tabular text-foreground">{endpoint.count ? <>{formatMs(endpoint.avg_ms)} <span className="text-muted">/ {formatMs(endpoint.p95_ms)}</span></> : <span className="text-muted">—</span>}</td>
                    <td className="px-3 py-2.5 tabular"><span className={cn(endpoint.uptime_percent !== undefined && endpoint.uptime_percent < 99 ? "text-warning" : "text-foreground")}>{endpoint.count ? formatPercent(endpoint.uptime_percent) : "—"}</span></td>
                    <td className="px-3 py-2.5"><ConfidenceBadge confidence={endpoint.confidence} /></td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-muted">{endpoint.last_checked_at ? timeAgo(endpoint.last_checked_at) : "Never"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* Add endpoint dialog */}
      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent title="Add an endpoint manually" description="Useful for endpoints behind gateways or routes static analysis cannot see.">
          <form onSubmit={createEndpoint} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-[120px_1fr]">
              <Field label="Method"><Select value={newMethod} onChange={(event) => setNewMethod(event.target.value)}>{["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"].map((method) => <option key={method}>{method}</option>)}</Select></Field>
              <Field label="Path"><Input value={newPath} onChange={(event) => setNewPath(event.target.value)} placeholder="/api/v1/health" required /></Field>
            </div>
            <Field label="Display name" hint="Optional"><Input value={newName} onChange={(event) => setNewName(event.target.value)} placeholder="Health check" /></Field>
            <Field label="Description" hint="Optional"><Textarea rows={2} value={newDescription} onChange={(event) => setNewDescription(event.target.value)} /></Field>
            <Field label="Group"><Input value={newGroup} onChange={(event) => setNewGroup(event.target.value)} /></Field>
            {!["GET", "HEAD"].includes(newMethod) && <p className="rounded-lg border border-warning/25 bg-warning/10 px-3 py-2 text-xs leading-relaxed text-warning">Write methods are added paused. You will need to explicitly acknowledge side effects before enabling checks.</p>}
            <div className="flex justify-end gap-2"><Button onClick={() => setAddOpen(false)}>Cancel</Button><Button type="submit" variant="primary" loading={busyAction === "create"}>Add endpoint</Button></div>
          </form>
        </DialogContent>
      </Dialog>

      {/* Save view dialog */}
      <Dialog open={saveViewOpen} onOpenChange={setSaveViewOpen}>
        <DialogContent title="Save current filters" description="Saved views restore search, filters, and table/tree mode in one click.">
          <form onSubmit={saveView} className="space-y-4">
            <Field label="View name"><Input value={viewName} onChange={(event) => setViewName(event.target.value)} placeholder="Failing writes" required autoFocus /></Field>
            <div className="flex justify-end gap-2"><Button onClick={() => setSaveViewOpen(false)}>Cancel</Button><Button type="submit" variant="primary" loading={busyAction === "save-view"}>Save view</Button></div>
          </form>
        </DialogContent>
      </Dialog>

      {/* Write endpoint resume safety dialog */}
      <Dialog open={writeConfirmOpen} onOpenChange={setWriteConfirmOpen}>
        <DialogContent title="Enable active checks for write requests?" description="POST, PUT, PATCH and DELETE requests can modify or delete production data when monitored actively.">
          <div className="space-y-4">
            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-warning/30 bg-warning/10 p-3 text-xs leading-relaxed text-foreground">
              <input type="checkbox" checked={writeAcknowledged} onChange={(event) => setWriteAcknowledged(event.target.checked)} className="mt-0.5 h-4 w-4 accent-[var(--warning)]" />
              <span>I understand these requests have side effects and confirm that it is safe to call these endpoints on a schedule.</span>
            </label>
            <div className="flex justify-end gap-2"><Button onClick={() => setWriteConfirmOpen(false)}>Cancel</Button><Button variant="primary" disabled={!writeAcknowledged} loading={busyAction === "resume"} onClick={() => void bulkAction("resume", true)}>Enable write checks</Button></div>
          </div>
        </DialogContent>
      </Dialog>

      {/* Scan review dialog */}
      <Dialog open={scanOpen} onOpenChange={(open) => { if (!scanning) setScanOpen(open); }}>
        <DialogContent title="Repository scan" description="New, changed, and removed endpoints stay pending until you approve them." wide>
          {scanning || !scan ? (
            <div className="flex flex-col items-center gap-3 py-10 text-sm text-muted"><RefreshCw size={20} className="animate-spin text-primary" /> Scanning repository statically…</div>
          ) : (
            <div className="space-y-4">
              <div className="grid gap-2 sm:grid-cols-3">
                <div className="rounded-lg border border-border bg-background/50 p-3"><p className="text-[10px] uppercase tracking-wider text-muted">Discovered</p><p className="mt-1 text-lg font-semibold tabular">{scan.endpoint_count}</p></div>
                <div className="rounded-lg border border-border bg-background/50 p-3"><p className="text-[10px] uppercase tracking-wider text-muted">Stack</p><p className="mt-1 truncate text-sm font-medium">{scan.stack.join(", ") || "Unknown"}</p></div>
                <div className="rounded-lg border border-border bg-background/50 p-3"><p className="text-[10px] uppercase tracking-wider text-muted">Pending changes</p><p className="mt-1 text-lg font-semibold tabular">{pendingDiffs.length}</p></div>
              </div>
              {scan.warnings.length > 0 && <div className="rounded-lg border border-warning/25 bg-warning/10 px-3 py-2 text-xs text-warning">{scan.warnings.slice(0, 3).map((warning) => <p key={warning}>{warning}</p>)}</div>}
              {scan.error && <div className="rounded-lg border border-danger/25 bg-danger/10 px-3 py-2 text-xs text-danger">{scan.error}</div>}
              {scan.diffs.length === 0 ? (
                <EmptyState icon={<Check size={18} />} title="Catalog is up to date" description="No new, changed, or removed endpoints were found in this scan." className="py-6" />
              ) : (
                <>
                  <div className="max-h-[320px] space-y-2 overflow-y-auto pr-1">
                    {scan.diffs.map((diff) => {
                      const data = (diff.after || diff.before || {}) as Record<string, unknown>;
                      return (
                        <div key={diff.id} className="flex flex-wrap items-center gap-2.5 rounded-lg border border-border bg-background/50 px-3 py-2.5">
                          <Badge tone={diff.change_type === "added" ? "success" : diff.change_type === "removed" ? "danger" : "warning"}>{diff.change_type}</Badge>
                          <MethodBadge method={String(data.method || "GET")} />
                          <span className="mono min-w-0 flex-1 truncate text-xs">{diffLabel(diff)}</span>
                          {diff.status !== "pending" ? (
                            <Badge tone={diff.status === "approved" ? "success" : "neutral"}>{diff.status}</Badge>
                          ) : (
                            <div className="flex gap-1.5">
                              <Button size="sm" variant="secondary" loading={busyAction === diff.id} onClick={() => void reviewDiff(diff, "approve")}>Approve</Button>
                              <Button size="sm" variant="ghost" onClick={() => void reviewDiff(diff, "reject")}>Reject</Button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                  {pendingDiffs.length > 0 && (
                    <div className="flex justify-end gap-2 border-t border-border pt-3">
                      <Button size="sm" variant="ghost" loading={busyAction === "bulk-reject"} onClick={() => void bulkReview("reject")}>Reject all</Button>
                      <Button size="sm" variant="primary" loading={busyAction === "bulk-approve"} onClick={() => void bulkReview("approve")}>Approve all ({pendingDiffs.length})</Button>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

interface EndpointOverviewRowLike {
  endpoint_id: string;
  count?: number;
  avg_ms?: number;
  p95_ms?: number;
  uptime_percent?: number;
  error_rate?: number;
}
