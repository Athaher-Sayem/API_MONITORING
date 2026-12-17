import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Globe,
  History,
  Loader2,
  Radar,
  ShieldCheck,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useToast } from "../components/Toast";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  ConfidenceBadge,
  CopyButton,
  EmptyState,
  ErrorState,
  Field,
  Input,
  MethodBadge,
  PageHeader,
  Select,
  Skeleton,
  Switch,
} from "../components/ui";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import {
  approvalLabel,
  baselineTone,
  canAutoActivate,
  changeLabel,
  changeTone,
  defaultSelectedCandidateIds,
  isPendingSelectable,
  needsAuthSetup,
  sourceLabel,
  sourceTone,
} from "../lib/discovery";
import { formatMs, timeAgo } from "../lib/format";
import type {
  DiscoveryApplyResponse,
  DiscoveryCandidate,
  DiscoveryMode,
  DiscoveryRun,
  DiscoverySettings,
} from "../lib/types";

type ChangeFilter = "all" | "added" | "changed" | "removed" | "unchanged";

const FILTERS: Array<{ value: ChangeFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "added", label: "New" },
  { value: "changed", label: "Changed" },
  { value: "removed", label: "Removed" },
  { value: "unchanged", label: "In catalog" },
];

const RUN_STATUS_TONE: Record<string, "success" | "warning" | "danger" | "info" | "neutral" | "primary"> = {
  queued: "neutral",
  running: "primary",
  completed: "success",
  failed: "danger",
  cancelled: "neutral",
};

export function DiscoveryPage() {
  const { project, refreshProjects } = useApp();
  const projectId = project?.id;
  const queryClient = useQueryClient();
  const toast = useToast();

  const [url, setUrl] = useState("");
  const [mode, setMode] = useState<DiscoveryMode>("auto");
  const [starting, setStarting] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [savingScope, setSavingScope] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<ChangeFilter>("all");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const initializedRunRef = useRef<string | null>(null);

  useEffect(() => {
    setUrl(project?.base_url ? `${project.base_url.replace(/\/$/, "")}/` : "");
    setSelectedRunId(null);
    setSelectedIds(new Set());
    setExpandedId(null);
    setFilter("all");
    initializedRunRef.current = null;
  }, [project?.id]);

  const settingsQuery = useQuery({
    queryKey: ["discovery-settings", projectId],
    queryFn: () => api<DiscoverySettings>(`/projects/${projectId}/discovery/settings`),
    enabled: Boolean(projectId),
  });
  const runsQuery = useQuery({
    queryKey: ["discovery-runs", projectId],
    queryFn: () => api<{ items: DiscoveryRun[]; total: number }>(`/projects/${projectId}/discovery/runs?page_size=20`),
    enabled: Boolean(projectId),
    refetchInterval: (query) => {
      const items = (query.state.data as { items?: DiscoveryRun[] } | undefined)?.items ?? [];
      return items.some((run) => run.status === "queued" || run.status === "running") ? 2000 : false;
    },
  });
  const activeRunId = selectedRunId ?? runsQuery.data?.items[0]?.id ?? null;
  const runQuery = useQuery({
    queryKey: ["discovery-run", activeRunId],
    queryFn: () => api<DiscoveryRun>(`/discovery/runs/${activeRunId}`),
    enabled: Boolean(activeRunId),
    refetchInterval: (query) => {
      const data = query.state.data as DiscoveryRun | undefined;
      return data && (data.status === "queued" || data.status === "running") ? 1200 : false;
    },
  });

  const detail = runQuery.data;
  const settings = settingsQuery.data;
  const authConfigured = Boolean(project && project.auth_type !== "none" && project.auth_configured);
  const candidates = detail?.candidates ?? [];
  const terminal = detail ? ["completed", "failed", "cancelled"].includes(detail.status) : false;

  useEffect(() => {
    const status = detail?.status;
    const runId = detail?.id;
    if (!runId || !projectId) return;
    if (status === "completed" || status === "failed" || status === "cancelled") {
      void queryClient.invalidateQueries({ queryKey: ["discovery-runs", projectId] });
      void refreshProjects();
    }
  }, [detail?.status, detail?.id, projectId, queryClient, refreshProjects]);

  useEffect(() => {
    if (!detail || detail.status !== "completed") return;
    if (initializedRunRef.current === detail.id) return;
    initializedRunRef.current = detail.id;
    setSelectedIds(defaultSelectedCandidateIds(detail.candidates ?? [], authConfigured));
  }, [detail, authConfigured]);

  const byChange = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const item of candidates) counts[item.change_type] = (counts[item.change_type] || 0) + 1;
    return counts;
  }, [candidates]);
  const visibleCandidates = useMemo(
    () => (filter === "all" ? candidates : candidates.filter((item) => item.change_type === filter)),
    [candidates, filter],
  );
  const pendingVisible = visibleCandidates.filter(isPendingSelectable);
  const allVisibleSelected = pendingVisible.length > 0 && pendingVisible.every((item) => selectedIds.has(item.id));

  async function startDiscovery(event: FormEvent) {
    event.preventDefault();
    if (!projectId) return;
    if (!url.trim()) {
      toast.error("Website URL required", "Enter the website or API host you want APIMon to discover.");
      return;
    }
    setStarting(true);
    try {
      const run = await api<DiscoveryRun>(`/projects/${projectId}/discovery/url`, {
        method: "POST",
        body: { url: url.trim(), mode },
      });
      initializedRunRef.current = null;
      setSelectedIds(new Set());
      setSelectedRunId(run.id);
      setFilter("all");
      setExpandedId(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["discovery-runs", projectId] }),
        queryClient.invalidateQueries({ queryKey: ["discovery-settings", projectId] }),
        refreshProjects(),
      ]);
      toast.info("Discovery started", "Fetching pages, specs, JavaScript bundles and safe baselines.");
    } catch (err) {
      toast.error("Could not start discovery", errorMessage(err));
    } finally {
      setStarting(false);
    }
  }

  async function verifyDomain() {
    if (!projectId) return;
    setVerifying(true);
    try {
      const result = await api<DiscoverySettings>(`/projects/${projectId}/discovery/verify-domain`, { method: "POST" });
      queryClient.setQueryData(["discovery-settings", projectId], result);
      if (result.verified) {
        toast.success("Domain verified", "Browser capture, baseline probing and monitoring are now unlocked.");
      } else {
        toast.error("Verification marker not found", "Add one of the markers below, then verify again.");
      }
    } catch (err) {
      toast.error("Could not verify domain", errorMessage(err));
    } finally {
      setVerifying(false);
    }
  }

  async function updateScope(patch: Partial<{ allow_subdomains: boolean; schedule_enabled: boolean; interval_hours: number }>) {
    if (!projectId) return;
    setSavingScope(true);
    try {
      const result = await api<DiscoverySettings>(`/projects/${projectId}/discovery/settings`, { method: "PUT", body: patch });
      queryClient.setQueryData(["discovery-settings", projectId], result);
    } catch (err) {
      toast.error("Could not save discovery settings", errorMessage(err));
    } finally {
      setSavingScope(false);
    }
  }

  async function cancelRun() {
    if (!detail) return;
    try {
      await api(`/discovery/runs/${detail.id}/cancel`, { method: "POST" });
      toast.info("Discovery cancelled");
      await queryClient.invalidateQueries({ queryKey: ["discovery-run", detail.id] });
    } catch (err) {
      toast.error("Could not cancel discovery", errorMessage(err));
    }
  }

  async function applySelected() {
    if (!detail || selectedIds.size === 0) return;
    setApplying(true);
    try {
      const result = await api<DiscoveryApplyResponse>(`/discovery/runs/${detail.id}/apply`, {
        method: "POST",
        body: { candidate_ids: Array.from(selectedIds), activate: true },
      });
      const parts = [
        `${result.added} added`,
        `${result.activated} activated`,
        result.needs_auth ? `${result.needs_auth} need auth` : null,
        result.paused ? `${result.paused} paused` : null,
        result.removed ? `${result.removed} removed` : null,
      ].filter(Boolean);
      toast.success("Selection applied", parts.join(" · "));
      initializedRunRef.current = detail.id;
      setSelectedIds(new Set());
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["discovery-run", detail.id] }),
        queryClient.invalidateQueries({ queryKey: ["discovery-runs", projectId] }),
        queryClient.invalidateQueries({ queryKey: ["endpoints"] }),
        refreshProjects(),
      ]);
    } catch (err) {
      toast.error("Could not apply selection", errorMessage(err));
    } finally {
      setApplying(false);
    }
  }

  async function rejectSelected() {
    if (!detail || selectedIds.size === 0) return;
    setRejecting(true);
    try {
      await api(`/discovery/runs/${detail.id}/reject`, {
        method: "POST",
        body: { candidate_ids: Array.from(selectedIds) },
      });
      toast.info("Selection ignored", "Ignored endpoints will not be added to the catalog.");
      initializedRunRef.current = detail.id;
      setSelectedIds(new Set());
      await queryClient.invalidateQueries({ queryKey: ["discovery-run", detail.id] });
    } catch (err) {
      toast.error("Could not ignore selection", errorMessage(err));
    } finally {
      setRejecting(false);
    }
  }

  function toggleCandidate(id: string) {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleVisible() {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      for (const item of pendingVisible) {
        if (allVisibleSelected) next.delete(item.id);
        else next.add(item.id);
      }
      return next;
    });
  }

  function selectSafeDefaults() {
    setSelectedIds(defaultSelectedCandidateIds(candidates, authConfigured));
  }

  if (!project) return null;
  const stats = (detail?.stats ?? {}) as Record<string, number | Record<string, number> | unknown>;
  const byConfidence = (detail?.candidate_counts?.by_confidence ?? (stats.by_confidence as Record<string, number> | undefined) ?? {}) as Record<string, number>;
  const counts = detail?.candidate_counts;
  const progress = detail?.progress ?? { stage: detail?.status ?? "queued", percent: 0, message: "" };
  const instructions = settings?.verification_instructions;
  const scopeVerified = Boolean(settings?.verified ?? detail?.scope?.verified);
  const ranUnverified = detail?.stats?.scope_verified === false;

  return (
    <div>
      <PageHeader
        title="Discovery"
        description="Give APIMon a website URL. It finds the public API surface from OpenAPI specs, pages, forms, JavaScript bundles and an optional sandboxed browser — then lets you review and start monitoring in one click."
        actions={
          settings ? (
            settings.needs_scope ? (
              <Badge tone="neutral">No scope yet</Badge>
            ) : (
              <Badge tone={settings.verified ? "success" : "warning"}>
                <ShieldCheck size={12} /> {settings.verified ? "Domain verified" : "Verification needed"}
              </Badge>
            )
          ) : null
        }
      />

      <div className="space-y-4">
        <Card>
          <CardHeader
            title="Discover APIs from a website URL"
            description="Static discovery is passive. Browser capture and safe GET/HEAD baseline probes run only after domain ownership is verified."
            action={
              settings ? (
                <span className="text-[11px] text-muted">
                  {settings.browser_available ? "Headless browser available" : "Browser unavailable — static fallback active"}
                </span>
              ) : null
            }
          />
          <form onSubmit={startDiscovery} className="grid gap-3 px-5 pb-5 lg:grid-cols-[1fr_250px_auto] lg:items-end">
            <Field label="Website URL" hint="Scope defaults to this host (and its www/bare variant). Private and loopback addresses stay blocked by the SSRF guard.">
              <div className="relative">
                <Globe size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
                <Input value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://your-site.com" className="pl-9" autoFocus />
              </div>
            </Field>
            <Field label="Scan mode">
              <Select value={mode} onChange={(event) => setMode(event.target.value as DiscoveryMode)}>
                <option value="auto">Auto — browser + static</option>
                <option value="static">Static + JavaScript bundles</option>
                <option value="browser">Browser deep scan</option>
              </Select>
            </Field>
            <Button type="submit" variant="primary" loading={starting} className="h-9">
              <Radar size={15} /> Discover APIs
            </Button>
          </form>
        </Card>

        {settings && !settings.verified && !settings.needs_scope && instructions && (
          <Card className="border-warning/30">
            <CardHeader
              title="Verify domain ownership to unlock probing and monitoring"
              description="Add one of these lightweight markers to your site, then verify. Discovery without verification remains passive, with no baseline probes, browser pass or activation."
              action={
                <Button size="sm" variant="primary" loading={verifying} onClick={() => void verifyDomain()}>
                  <ShieldCheck size={13} /> Verify now
                </Button>
              }
            />
            <div className="grid gap-3 px-5 pb-5 lg:grid-cols-3">
              {[
                { title: "HTML meta tag (homepage)", body: instructions.html_meta.tag, hint: `Place inside the <head> of ${settings.primary_host}/` },
                { title: "Verification file", body: `${instructions.file.path}\n\n${instructions.file.content}`, hint: "Serve as text/plain at your domain root." },
                { title: "DNS TXT record", body: `${instructions.dns_txt.name}\n\nTXT "${instructions.dns_txt.value}"`, hint: "Propagation can take a few minutes." },
              ].map((item) => (
                <div key={item.title} className="rounded-xl border border-border bg-background/50 p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs font-semibold text-foreground">{item.title}</p>
                    <CopyButton value={item.body.split("\n\n").pop() || item.body} label="Copy" />
                  </div>
                  <pre className="mono mt-2 max-h-28 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-border bg-surface p-2 text-[11px] leading-relaxed text-foreground">{item.body}</pre>
                  <p className="mt-1.5 text-[11px] text-muted">{item.hint}</p>
                </div>
              ))}
            </div>
          </Card>
        )}

        {settings?.verified && instructions && (
          <Card>
            <CardHeader
              title="Scope & continuous discovery"
              description={`Verified via ${(settings.verification_method || "manual").replace(/_/g, " ")}. Hosts: ${settings.hosts.join(", ") || settings.primary_host}.`}
              action={savingScope ? <Loader2 size={14} className="animate-spin text-muted" /> : null}
            />
            <div className="flex flex-wrap items-center gap-x-8 gap-y-3 px-5 pb-5">
              <label className="flex items-center gap-2.5 text-xs text-foreground">
                <Switch checked={settings.allow_subdomains} onCheckedChange={(checked) => void updateScope({ allow_subdomains: checked })} label="Allow subdomains" />
                Include subdomains in scope
              </label>
              <label className="flex items-center gap-2.5 text-xs text-foreground">
                <Switch checked={settings.schedule.enabled} onCheckedChange={(checked) => void updateScope({ schedule_enabled: checked })} label="Scheduled re-scans" />
                Re-scan automatically
              </label>
              {settings.schedule.enabled && (
                <label className="flex items-center gap-2 text-xs text-muted">
                  every
                  <Select
                    value={String(settings.schedule.interval_hours)}
                    onChange={(event) => void updateScope({ interval_hours: Number(event.target.value) })}
                    className="h-8 w-[118px] text-xs"
                    aria-label="Re-scan interval"
                  >
                    <option value="6">6 hours</option>
                    <option value="12">12 hours</option>
                    <option value="24">24 hours</option>
                    <option value="72">3 days</option>
                    <option value="168">7 days</option>
                  </Select>
                </label>
              )}
            </div>
          </Card>
        )}

        {activeRunId && runQuery.isLoading && !detail ? (
          <div className="space-y-3">
            <Skeleton className="h-28 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : null}

        {detail && (
          <>
            {(detail.status === "queued" || detail.status === "running") && (
              <Card className="p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
                      <Loader2 size={17} className="animate-spin" />
                    </span>
                    <div>
                      <p className="text-sm font-medium text-foreground">{progress.message || "Running discovery"}</p>
                      <p className="mt-0.5 text-xs text-muted">{detail.start_url} · stage {progress.stage} · {progress.percent}%</p>
                    </div>
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => void cancelRun()}>Cancel scan</Button>
                </div>
                <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-border">
                  <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${Math.max(4, progress.percent)}%` }} />
                </div>
                <p className="mt-3 text-[11px] text-muted">Discovering pages, specs, JavaScript bundles, clustered endpoints and safe GET/HEAD baselines. You can leave this page — the scan continues on the server.</p>
              </Card>
            )}

            {detail.status === "failed" && (
              <Card>
                <ErrorState message={detail.error || "Discovery failed before completing."} />
              </Card>
            )}

            {detail.status === "cancelled" && (
              <Card className="p-5 text-sm text-muted">This discovery run was cancelled before finishing. Start a new scan above to try again.</Card>
            )}

            {detail.status === "completed" && (
              <>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
                  {[
                    { label: "Discovered", value: detail.discovered_count, sub: `${String((stats.mode_used as string) || detail.mode)} pass` },
                    { label: "High confidence", value: byConfidence.high ?? 0, sub: `${byConfidence.medium ?? 0} medium · ${byConfidence.low ?? 0} low` },
                    { label: "New", value: counts?.by_change.added ?? byChange.added ?? 0, sub: `${counts?.by_change.changed ?? byChange.changed ?? 0} changed · ${counts?.by_change.removed ?? byChange.removed ?? 0} removed` },
                    { label: "Needs auth", value: counts?.needs_auth ?? candidates.filter((item) => item.auth_required).length, sub: authConfigured ? "Project auth configured" : "Add auth or keep paused" },
                    { label: "Soft-404 flagged", value: counts?.soft_404 ?? candidates.filter((item) => item.soft_404).length, sub: `${String((stats.pages_fetched as number) ?? 0)} pages · ${String((stats.bundles_analyzed as number) ?? 0)} bundles` },
                  ].map((tile) => (
                    <Card key={tile.label} className="p-4">
                      <p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted">{tile.label}</p>
                      <p className="mt-1.5 text-2xl font-semibold tabular tracking-tight text-foreground">{tile.value}</p>
                      <p className="mt-1 text-[11px] text-muted">{tile.sub}</p>
                    </Card>
                  ))}
                </div>

                {detail.warnings.length > 0 && (
                  <div className="rounded-xl border border-warning/25 bg-warning/10 px-4 py-3 text-xs text-warning">
                    <div className="flex items-center gap-2 font-medium"><AlertTriangle size={14} /> Scan notes</div>
                    <ul className="mt-1.5 space-y-1 pl-5">
                      {detail.warnings.slice(0, 5).map((warning) => <li key={warning} className="list-disc">{warning}</li>)}
                    </ul>
                  </div>
                )}

                {(ranUnverified || (detail.scope && !detail.scope.verified)) && (
                  <div className="rounded-xl border border-primary/25 bg-primary/5 px-4 py-3 text-xs text-foreground">
                    This scan ran before domain verification: baseline probes and browser capture were skipped. Verify the domain above, then run a new scan to unlock full discovery and activation.
                  </div>
                )}

                <Card>
                  <CardHeader
                    title="Review discovered APIs"
                    description="Tick endpoints to add to the catalog. Safe GET/HEAD endpoints start checking automatically; write methods stay paused until explicitly acknowledged in the endpoint settings."
                    action={
                      <div className="flex flex-wrap items-center gap-2">
                        <Button size="sm" variant="ghost" onClick={selectSafeDefaults}>Select safe GET/HEAD</Button>
                        <Button size="sm" variant="secondary" loading={rejecting} disabled={selectedIds.size === 0 || applying} onClick={() => void rejectSelected()}>
                          Ignore selected
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          loading={applying}
                          disabled={selectedIds.size === 0 || rejecting || !scopeVerified}
                          title={!scopeVerified ? "Verify domain ownership above before activating monitoring" : undefined}
                          onClick={() => void applySelected()}
                        >
                          Apply &amp; monitor {selectedIds.size > 0 ? `(${selectedIds.size})` : ""}
                        </Button>
                      </div>
                    }
                  />
                  {!scopeVerified && (
                    <p className="px-5 pb-3 text-[11px] text-warning">Verify domain ownership above to unlock applying this selection. You can keep reviewing evidence and baseline results meanwhile.</p>
                  )}
                  <div className="flex flex-wrap items-center gap-2 px-5 pb-3">
                    {FILTERS.map((item) => {
                      const count = item.value === "all" ? candidates.length : byChange[item.value] ?? 0;
                      return (
                        <button
                          key={item.value}
                          type="button"
                          onClick={() => setFilter(item.value)}
                          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors ${filter === item.value ? "border-primary/30 bg-primary/10 text-foreground" : "border-border bg-background/50 text-muted hover:text-foreground"}`}
                        >
                          {item.label}
                          <span className="tabular text-[10px] text-muted">{count}</span>
                        </button>
                      );
                    })}
                    <span className="ml-auto text-[11px] text-muted">Started {timeAgo(detail.created_at)} · {detail.start_url}</span>
                  </div>

                  {visibleCandidates.length === 0 ? (
                    <EmptyState
                      icon={<Radar size={18} />}
                      title={candidates.length === 0 ? "No API endpoints were discovered" : "No candidates in this filter"}
                      description={candidates.length === 0 ? "Try verifying the domain for browser capture, check that the site is reachable from this server, or add endpoints manually." : "Switch filters to review other discovered endpoints."}
                      className="py-10"
                    />
                  ) : (
                    <div className="overflow-x-auto border-t border-border">
                      <table className="w-full min-w-[920px] text-left text-xs">
                        <thead className="bg-elevated text-[11px] uppercase tracking-wider text-muted">
                          <tr>
                            <th className="w-9 px-3 py-2.5">
                              {pendingVisible.length > 0 && (
                                <input
                                  type="checkbox"
                                  aria-label="Select all visible candidates"
                                  checked={allVisibleSelected}
                                  onChange={toggleVisible}
                                  className="h-3.5 w-3.5 accent-[var(--primary)]"
                                />
                              )}
                            </th>
                            <th className="px-3 py-2.5 font-medium">Endpoint</th>
                            <th className="px-3 py-2.5 font-medium">Evidence</th>
                            <th className="px-3 py-2.5 font-medium">Confidence</th>
                            <th className="px-3 py-2.5 font-medium">Baseline</th>
                            <th className="px-3 py-2.5 font-medium">Change</th>
                            <th className="px-3 py-2.5 font-medium">State</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                          {visibleCandidates.map((candidate) => (
                            <CandidateRows
                              key={candidate.id}
                              candidate={candidate}
                              selected={selectedIds.has(candidate.id)}
                              authConfigured={authConfigured}
                              expanded={expandedId === candidate.id}
                              onToggle={() => toggleCandidate(candidate.id)}
                              onExpand={() => setExpandedId(expandedId === candidate.id ? null : candidate.id)}
                            />
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </Card>
              </>
            )}
          </>
        )}

        <Card>
          <CardHeader title="Run history" description="Every URL discovery is kept as a diff so you can review new, changed and removed endpoints." action={<History size={15} className="text-muted" />} />
          <div className="px-5 pb-5">
            {runsQuery.isLoading ? (
              <Skeleton className="h-20 w-full" />
            ) : runsQuery.isError ? (
              <ErrorState message={errorMessage(runsQuery.error)} onRetry={() => void runsQuery.refetch()} className="py-6" />
            ) : (runsQuery.data?.items.length ?? 0) === 0 ? (
              <EmptyState icon={<Radar size={18} />} title="No discovery runs yet" description="Paste a website URL in the form above to find its public API surface." className="py-6" />
            ) : (
              <ul className="space-y-2">
                {runsQuery.data?.items.map((run) => {
                  const changes = (run.stats?.changes ?? {}) as Record<string, number>;
                  return (
                    <li key={run.id}>
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedRunId(run.id);
                          setFilter("all");
                          setExpandedId(null);
                          setSelectedIds(new Set());
                          initializedRunRef.current = null;
                        }}
                        className={`flex w-full flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-left transition-colors ${activeRunId === run.id ? "border-primary/30 bg-primary/5" : "border-border bg-background/40 hover:border-border-strong"}`}
                      >
                        <div className="min-w-0">
                          <p className="mono truncate text-xs text-foreground">{run.start_url}</p>
                          <p className="mt-0.5 text-[11px] text-muted">
                            {timeAgo(run.created_at)} · {run.discovered_count} endpoints · {changes.added ?? 0} new · {changes.changed ?? 0} changed · {changes.removed ?? 0} removed
                          </p>
                        </div>
                        <div className="flex items-center gap-1.5">
                          {terminal && run.status === "completed" && <Badge tone="neutral">{String(run.stats?.mode_used ?? run.mode)}</Badge>}
                          <Badge tone={RUN_STATUS_TONE[run.status] || "neutral"}>{run.status}</Badge>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}

function CandidateRows({
  candidate,
  selected,
  authConfigured,
  expanded,
  onToggle,
  onExpand,
}: {
  candidate: DiscoveryCandidate;
  selected: boolean;
  authConfigured: boolean;
  expanded: boolean;
  onToggle: () => void;
  onExpand: () => void;
}) {
  const selectable = isPendingSelectable(candidate);
  const approval = approvalLabel(candidate.approval_status);
  const authMissing = needsAuthSetup(candidate, authConfigured);
  const baseline = candidate.baseline;
  const autoActivates = canAutoActivate(candidate, authConfigured);
  return (
    <>
      <tr className={selected ? "bg-primary/[0.04]" : "bg-surface"}>
        <td className="px-3 py-3 align-top">
          {selectable ? (
            <input
              type="checkbox"
              checked={selected}
              onChange={onToggle}
              aria-label={`Select ${candidate.method} ${candidate.path}`}
              className="mt-0.5 h-3.5 w-3.5 accent-[var(--primary)]"
            />
          ) : (
            <span className="mt-1 block h-1.5 w-1.5 rounded-full bg-border-strong" aria-hidden="true" />
          )}
        </td>
        <td className="px-3 py-3 align-top">
          <div className="flex flex-wrap items-center gap-2">
            <MethodBadge method={candidate.method} />
            <span className="mono break-all text-[12px] text-foreground">{candidate.path}</span>
          </div>
          {candidate.description && <p className="mt-1 max-w-[420px] text-[11px] leading-relaxed text-muted">{candidate.description}</p>}
          {candidate.parameters.length > 0 && (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {candidate.parameters.slice(0, 6).map((parameter) => (
                <span key={`${parameter.in}-${parameter.name}`} className="mono rounded border border-border bg-elevated px-1 py-0.5 text-[10px] text-muted" title={`${parameter.in || "query"} parameter${parameter.required ? " (required)" : ""}`}>
                  {parameter.in === "path" ? ":" : parameter.in === "body" ? "body." : "?"}{parameter.name}
                </span>
              ))}
              {candidate.parameters.length > 6 && <span className="text-[10px] text-muted">+{candidate.parameters.length - 6}</span>}
            </div>
          )}
        </td>
        <td className="px-3 py-3 align-top">
          <div className="flex max-w-[210px] flex-wrap gap-1">
            {candidate.sources.map((source) => (
              <Badge key={source} tone={sourceTone(source)}>{sourceLabel(source)}</Badge>
            ))}
          </div>
        </td>
        <td className="px-3 py-3 align-top">
          <ConfidenceBadge confidence={candidate.confidence} />
        </td>
        <td className="px-3 py-3 align-top">
          {baseline && baseline.status_code ? (
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone={baselineTone(candidate)}>HTTP {baseline.status_code}</Badge>
                {typeof baseline.latency_ms === "number" && <span className="text-[11px] text-muted">{formatMs(baseline.latency_ms)}</span>}
              </div>
              {candidate.soft_404 && <p className="text-[10px] text-warning">Soft-404 suspected — stays paused</p>}
              {baseline.error && <p className="text-[10px] text-danger">{baseline.error}</p>}
            </div>
          ) : baseline?.error ? (
            <span className="text-[11px] text-danger">{baseline.error}</span>
          ) : (
            <span className="text-[11px] text-muted">Not probed</span>
          )}
        </td>
        <td className="px-3 py-3 align-top">
          <Badge tone={changeTone(candidate.change_type)}>{changeLabel(candidate.change_type)}</Badge>
        </td>
        <td className="px-3 py-3 align-top">
          <div className="flex flex-col items-start gap-1">
            {approval && <Badge tone={candidate.approval_status === "rejected" ? "neutral" : candidate.approval_status === "approved" ? "success" : "neutral"}>{approval}</Badge>}
            {candidate.approval_status === "pending" && (
              <>
                {authMissing && <Badge tone="warning">Needs auth</Badge>}
                {!candidate.safe_method && <Badge tone="neutral">Write · paused</Badge>}
                {candidate.safe_method && autoActivates && <Badge tone="success">Will activate</Badge>}
              </>
            )}
            <button type="button" onClick={onExpand} className="mt-0.5 inline-flex items-center gap-1 text-[11px] text-muted hover:text-foreground" aria-expanded={expanded}>
              {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />} Evidence
            </button>
          </div>
        </td>
      </tr>
      {expanded && (
        <tr className="bg-background/40">
          <td />
          <td colSpan={6} className="px-3 py-3">
            <div className="grid gap-3 lg:grid-cols-2">
              <div>
                <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">Evidence</p>
                {candidate.evidence.length === 0 ? (
                  <p className="text-[11px] text-muted">No evidence entries.</p>
                ) : (
                  <ul className="space-y-1.5">
                    {candidate.evidence.map((entry, index) => (
                      <li key={`${entry.source_type}-${index}`} className="rounded-lg border border-border bg-surface p-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone={sourceTone(entry.source_type)}>{sourceLabel(entry.source_type)}</Badge>
                          {typeof entry.status_code === "number" && <span className="mono text-[10px] text-muted">HTTP {entry.status_code}</span>}
                          {entry.line && <span className="text-[10px] text-muted">line {entry.line}</span>}
                        </div>
                        {entry.snippet && <pre className="mono mt-1.5 whitespace-pre-wrap break-all text-[10px] leading-relaxed text-foreground">{entry.snippet}</pre>}
                        {entry.source_url && <p className="mono mt-1 truncate text-[10px] text-muted" title={entry.source_url}>{entry.source_url}</p>}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">Baseline & response shape</p>
                {baseline ? (
                  <div className="rounded-lg border border-border bg-surface p-2.5 text-[11px] text-muted">
                    <p>
                      {baseline.source === "browser" ? "Observed in browser" : "Safe probe"} · status <span className="mono text-foreground">{baseline.status_code ?? "—"}</span>
                      {baseline.content_type ? ` · ${baseline.content_type}` : ""}
                      {typeof baseline.latency_ms === "number" ? ` · ${formatMs(baseline.latency_ms)}` : ""}
                    </p>
                    {baseline.expected_status && baseline.expected_status.length > 0 && (
                      <p className="mt-1">Learned expected status: <span className="mono text-foreground">{baseline.expected_status.join(", ")}</span></p>
                    )}
                    {baseline.note && <p className="mt-1 text-warning">{baseline.note}</p>}
                    {baseline.schema && (
                      <pre className="mono mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border bg-background/60 p-2 text-[10px] text-foreground">{JSON.stringify(baseline.schema, null, 2)}</pre>
                    )}
                  </div>
                ) : (
                  <p className="text-[11px] text-muted">Write methods are never probed automatically, so there is no baseline response yet.</p>
                )}
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
