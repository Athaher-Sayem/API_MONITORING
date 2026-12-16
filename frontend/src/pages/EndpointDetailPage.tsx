import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  Pause,
  Play,
  Plus,
  Save,
  ShieldAlert,
  Trash2,
  Zap,
} from "lucide-react";
import { Fragment, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from "recharts";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { cn, formatBytes, formatDateTime, formatDuration, formatMs, formatNumber, formatPercent, formatShortDate, formatTime, statusCodeTone } from "../lib/format";
import type { AlertRule, CheckResult, Endpoint, Incident, MetricPoint, MetricSummary } from "../lib/types";
import { useToast } from "../components/Toast";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  ConfidenceBadge,
  Dialog,
  DialogContent,
  EmptyState,
  ErrorState,
  Field,
  Input,
  MethodBadge,
  Select,
  Skeleton,
  StatusBadge,
  Switch,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from "../components/ui";

interface MetricsResponse {
  range: { start: string; end: string; resolution: string };
  resolution: string;
  summary: MetricSummary;
  series: MetricPoint[];
}

interface HistoryResponse {
  items: CheckResult[];
  total: number;
  page: number;
  page_size: number;
}

interface AssertionRow {
  type: "contains" | "json_path_equals";
  value: string;
  path: string;
}

const chartTooltip = {
  contentStyle: { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 10, fontSize: 12, color: "var(--foreground)" },
  labelStyle: { color: "var(--muted)", marginBottom: 4 },
};

function MiniStat({ label, value, warning = false }: { label: string; value: string; warning?: boolean }) {
  return (
    <div className="rounded-xl border border-border bg-surface px-4 py-3">
      <p className="text-[10px] font-medium uppercase tracking-[0.1em] text-muted">{label}</p>
      <p className={cn("mt-1 text-lg font-semibold tabular tracking-tight", warning ? "text-warning" : "text-foreground")}>{value}</p>
    </div>
  );
}

function TimingWaterfall({ result }: { result: CheckResult }) {
  const parts = [
    { label: "DNS", value: result.timings.dns_ms ?? 0, color: "bg-sky-500" },
    { label: "Connect", value: result.timings.connect_ms ?? 0, color: "bg-indigo-500" },
    { label: "TLS", value: result.timings.tls_ms ?? 0, color: "bg-violet-500" },
    { label: "TTFB", value: result.timings.ttfb_ms ?? 0, color: "bg-amber-500" },
    { label: "Transfer", value: result.timings.transfer_ms ?? 0, color: "bg-emerald-500" },
  ];
  const max = Math.max(1, ...parts.map((part) => part.value), result.total_ms);
  return (
    <div className="space-y-1.5">
      {parts.map((part) => (
        <div key={part.label} className="flex items-center gap-2 text-[11px]">
          <span className="w-16 shrink-0 text-muted">{part.label}</span>
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-elevated">
            <div className={cn("h-full rounded-full", part.color)} style={{ width: `${Math.max(part.value > 0 ? 2 : 0, (part.value / max) * 100)}%` }} />
          </div>
          <span className="w-16 shrink-0 text-right tabular text-foreground">{formatMs(part.value)}</span>
        </div>
      ))}
    </div>
  );
}

export function EndpointDetailPage() {
  const { endpointId } = useParams<{ endpointId: string }>();
  const { project, rangeQuery, timeRange } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState("overview");
  const [runLoading, setRunLoading] = useState(false);
  const [historyStatus, setHistoryStatus] = useState("all");
  const [historySource, setHistorySource] = useState("");
  const [historyPage, setHistoryPage] = useState(1);
  const [expandedRow, setExpandedRow] = useState<string | null>(null);
  const [resumeDialogOpen, setResumeDialogOpen] = useState(false);
  const [resumeAcknowledged, setResumeAcknowledged] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [savingAssertions, setSavingAssertions] = useState(false);

  // Configuration form state
  const [path, setPath] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [urlOverride, setUrlOverride] = useState("");
  const [interval, setIntervalValue] = useState("60");
  const [timeout, setTimeoutValue] = useState("10");
  const [expectedStatus, setExpectedStatus] = useState("200");
  const [maxLatency, setMaxLatency] = useState("");
  const [followRedirects, setFollowRedirects] = useState(false);
  const [region, setRegion] = useState("default");
  const [queryParams, setQueryParams] = useState("{}");
  const [headersJson, setHeadersJson] = useState("");
  const [bodyTemplate, setBodyTemplate] = useState("");
  const [paused, setPaused] = useState(false);
  const [assertions, setAssertions] = useState<AssertionRow[]>([]);

  const endpointQuery = useQuery({
    queryKey: ["endpoint", endpointId],
    queryFn: () => api<Endpoint>(`/endpoints/${endpointId}`),
    enabled: Boolean(endpointId),
  });
  const metricsQuery = useQuery({
    queryKey: ["endpoint-metrics", endpointId, rangeQuery],
    queryFn: () => api<MetricsResponse>(`/endpoints/${endpointId}/metrics?${rangeQuery}`),
    enabled: Boolean(endpointId),
  });
  const historyQuery = useQuery({
    queryKey: ["endpoint-results", endpointId, rangeQuery, historyStatus, historySource, historyPage],
    queryFn: () => {
      const params = new URLSearchParams({ range: new URLSearchParams(rangeQuery).get("range") || "24h", status: historyStatus, page: String(historyPage), page_size: "50" });
      const start = new URLSearchParams(rangeQuery).get("start");
      const end = new URLSearchParams(rangeQuery).get("end");
      if (start && end) { params.set("start", start); params.set("end", end); }
      if (historySource) params.set("source", historySource);
      return api<HistoryResponse>(`/endpoints/${endpointId}/results?${params.toString()}`);
    },
    enabled: Boolean(endpointId),
  });
  const incidentsQuery = useQuery({
    queryKey: ["incidents", "endpoint", project?.id],
    queryFn: () => api<{ items: Incident[] }>(`/projects/${project!.id}/incidents?page_size=100`),
    enabled: Boolean(project) && tab === "incidents",
  });
  const rulesQuery = useQuery({
    queryKey: ["alert-rules", project?.id],
    queryFn: () => api<{ items: AlertRule[] }>(`/projects/${project!.id}/alert-rules`),
    enabled: Boolean(project) && tab === "rules",
  });

  const endpoint = endpointQuery.data;
  const summary = metricsQuery.data?.summary;
  const series = metricsQuery.data?.series ?? [];
  const history = historyQuery.data;

  useEffect(() => {
    if (!endpoint) return;
    setPath(endpoint.path);
    setName(endpoint.name || "");
    setDescription(endpoint.description || "");
    setUrlOverride(endpoint.url_override || "");
    setIntervalValue(String(endpoint.interval_s));
    setTimeoutValue(String(endpoint.timeout_s));
    setExpectedStatus(endpoint.expected_status.join(", "));
    setMaxLatency(endpoint.max_latency_ms ? String(endpoint.max_latency_ms) : "");
    setFollowRedirects(endpoint.follow_redirects);
    setRegion(endpoint.region_label || "default");
    setQueryParams(JSON.stringify(endpoint.query_params || {}, null, 2));
    setBodyTemplate(endpoint.body_template || "");
    setPaused(endpoint.is_paused);
    setAssertions(
      (endpoint.assertions || []).map((item) => ({
        type: item.type === "json_path_equals" ? "json_path_equals" : "contains",
        value: typeof item.value === "string" ? item.value : JSON.stringify(item.value ?? ""),
        path: String(item.path || ""),
      })),
    );
  }, [endpoint]);

  const endpointIncidents = useMemo(
    () => (incidentsQuery.data?.items ?? []).filter((incident) => incident.endpoints.some((item) => item.endpoint_id === endpointId)),
    [incidentsQuery.data, endpointId],
  );
  const relevantRules = useMemo(
    () =>
      (rulesQuery.data?.items ?? []).filter(
        (rule) =>
          rule.scope_type === "project" ||
          (rule.scope_type === "endpoint" && rule.scope_id === endpointId) ||
          (rule.scope_type === "service" && rule.scope_id === endpoint?.service_id) ||
          (rule.scope_type === "group" && rule.scope_id === endpoint?.group_id),
      ),
    [rulesQuery.data, endpointId, endpoint],
  );

  async function refreshAll() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["endpoint", endpointId] }),
      queryClient.invalidateQueries({ queryKey: ["endpoint-metrics", endpointId] }),
      queryClient.invalidateQueries({ queryKey: ["endpoint-results", endpointId] }),
      queryClient.invalidateQueries({ queryKey: ["overview", project?.id] }),
      queryClient.invalidateQueries({ queryKey: ["endpoints", project?.id] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
    ]);
  }

  async function runNow() {
    if (!endpointId) return;
    setRunLoading(true);
    try {
      const result = await api<{ success: boolean; status_code: number | null; total_ms: number; error_type: string | null }>(`/endpoints/${endpointId}/run`, { method: "POST" });
      if (result.success) toast.success("Check completed", `HTTP ${result.status_code ?? "—"} in ${formatMs(result.total_ms)}`);
      else toast.error("Check failed", result.error_type ? `${result.error_type}${result.status_code ? ` · HTTP ${result.status_code}` : ""}` : "The endpoint returned an unexpected result.");
      await refreshAll();
    } catch (err) {
      toast.error("Could not run check", errorMessage(err));
    } finally {
      setRunLoading(false);
    }
  }

  async function setPauseState(nextPaused: boolean, safetyAcknowledged = false) {
    if (!endpointId) return;
    try {
      await api(`/endpoints/${endpointId}`, { method: "PATCH", body: { is_paused: nextPaused, ...(safetyAcknowledged ? { safety_acknowledged: true } : {}) } });
      toast.success(nextPaused ? "Endpoint paused" : "Endpoint resumed");
      setResumeDialogOpen(false);
      setResumeAcknowledged(false);
      await refreshAll();
    } catch (err) {
      toast.error("Could not update endpoint", errorMessage(err));
    }
  }

  function handlePauseToggle() {
    if (!endpoint) return;
    if (paused) {
      if (!["GET", "HEAD"].includes(endpoint.method)) {
        setResumeAcknowledged(false);
        setResumeDialogOpen(true);
      } else void setPauseState(false);
    } else void setPauseState(true);
  }

  async function saveConfig(event: FormEvent) {
    event.preventDefault();
    if (!endpointId || !endpoint) return;
    let parsedQuery: Record<string, unknown>;
    try {
      parsedQuery = JSON.parse(queryParams || "{}");
    } catch {
      toast.error("Invalid query params JSON");
      return;
    }
    let parsedHeaders: Record<string, string> | undefined;
    if (headersJson.trim()) {
      try {
        parsedHeaders = JSON.parse(headersJson) as Record<string, string>;
      } catch {
        toast.error("Invalid headers JSON");
        return;
      }
    }
    const statuses = expectedStatus.split(",").map((item) => Number(item.trim())).filter((value) => Number.isFinite(value));
    if (statuses.length === 0) {
      toast.error("Expected status codes required", "Enter one or more comma-separated HTTP status codes.");
      return;
    }
    const wantsUnpause = !paused;
    if (wantsUnpause && !["GET", "HEAD"].includes(endpoint.method) && !endpoint.safety_acknowledged) {
      setResumeAcknowledged(false);
      setResumeDialogOpen(true);
      return;
    }
    setSavingConfig(true);
    try {
      const body: Record<string, unknown> = {
        path: path.trim(),
        name: name.trim() || null,
        description: description.trim() || null,
        url_override: urlOverride.trim() || null,
        interval_s: Number(interval) || 60,
        timeout_s: Number(timeout) || 10,
        expected_status: statuses,
        max_latency_ms: maxLatency.trim() ? Number(maxLatency) : null,
        follow_redirects: followRedirects,
        region_label: region.trim() || "default",
        query_params: parsedQuery,
        body_template: bodyTemplate || null,
        is_paused: paused,
      };
      if (parsedHeaders !== undefined) body.headers = parsedHeaders;
      await api(`/endpoints/${endpointId}`, { method: "PATCH", body });
      toast.success("Configuration saved");
      await refreshAll();
    } catch (err) {
      toast.error("Could not save configuration", errorMessage(err));
    } finally {
      setSavingConfig(false);
    }
  }

  async function saveAssertions() {
    if (!endpointId) return;
    setSavingAssertions(true);
    try {
      const payload = assertions
        .filter((row) => row.value.trim() || row.path.trim())
        .map((row) => {
          if (row.type === "json_path_equals") {
            let value: unknown = row.value;
            try { value = JSON.parse(row.value); } catch { value = row.value; }
            return { type: row.type, path: row.path.trim(), value };
          }
          return { type: row.type, value: row.value };
        });
      await api(`/endpoints/${endpointId}`, { method: "PATCH", body: { assertions: payload } });
      toast.success("Assertions saved", `${payload.length} assertion(s) will run on every active check.`);
      await refreshAll();
    } catch (err) {
      toast.error("Could not save assertions", errorMessage(err));
    } finally {
      setSavingAssertions(false);
    }
  }

  if (endpointQuery.isLoading) {
    return <div className="space-y-4"><Skeleton className="h-8 w-40" /><Skeleton className="h-20 w-full" /><div className="grid gap-3 sm:grid-cols-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-24" />)}</div><Skeleton className="h-80 w-full" /></div>;
  }
  if (endpointQuery.isError || !endpoint) {
    return <ErrorState message={endpointQuery.isError ? errorMessage(endpointQuery.error) : "Endpoint not found"} onRetry={() => void endpointQuery.refetch()} />;
  }
  const csvHref = `/api/v1/endpoints/${endpoint.id}/results.csv?${rangeQuery}${historySource ? `&source=${historySource}` : ""}&status=${historyStatus}`;

  return (
    <div>
      <Link to="/endpoints" className="mb-3 inline-flex items-center gap-1.5 text-xs text-muted hover:text-foreground"><ArrowLeft size={13} /> Back to endpoints</Link>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <MethodBadge method={endpoint.method} />
            <h1 className="mono break-all text-xl font-semibold tracking-tight text-foreground sm:text-2xl">{endpoint.path}</h1>
            <StatusBadge status={endpoint.status} />
            {summary?.anomaly && <Badge tone="warning"><AlertTriangle size={11} /> Latency anomaly</Badge>}
          </div>
          <p className="mt-1.5 text-[13px] text-muted">{endpoint.name || endpoint.description || "No description"} · {endpoint.service_name} / {endpoint.group_name || "root"} · <ConfidenceBadge confidence={endpoint.confidence} /></p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="primary" onClick={() => void runNow()} loading={runLoading}><Zap size={13} /> Run check now</Button>
          <Button size="sm" variant="secondary" onClick={handlePauseToggle}>{paused ? <Play size={13} /> : <Pause size={13} />}{paused ? "Resume" : "Pause"}</Button>
        </div>
      </div>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          {[
            ["overview", "Overview"], ["history", "Request History"], ["config", "Configuration"], ["assertions", "Assertions"], ["incidents", "Incidents"], ["rules", "Alert Rules"], ["source", "Source"],
          ].map(([value, label]) => <TabsTrigger key={value} value={value}>{label}</TabsTrigger>)}
        </TabsList>

        <TabsContent value="overview" className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3 xl:grid-cols-6">
            <MiniStat label="Uptime" value={summary && summary.count ? formatPercent(summary.uptime_percent) : "—"} />
            <MiniStat label="Avg latency" value={summary && summary.count ? formatMs(summary.avg_ms) : "—"} />
            <MiniStat label="p95 latency" value={summary && summary.count ? formatMs(summary.p95_ms) : "—"} />
            <MiniStat label="Apdex score" value={summary && summary.count ? summary.apdex.toFixed(3) : "—"} />
            <MiniStat label="Requests" value={formatNumber(summary?.count ?? 0)} />
            <MiniStat label="Error rate" value={summary && summary.count ? formatPercent(summary.error_rate, 3) : "—"} warning={Boolean(summary && summary.error_rate > 1)} />
          </div>
          <div className="grid gap-4 xl:grid-cols-3">
            <Card className="xl:col-span-2">
              <CardHeader title="Latency over time" description={`p50, p95, p99 · ${timeRange === "custom" ? "custom range" : `last ${timeRange}`} · ${metricsQuery.data?.resolution ?? ""} buckets`} />
              <div className="h-[280px] px-3 pb-4">
                {metricsQuery.isLoading ? <Skeleton className="h-full w-full" /> : metricsQuery.isError ? <ErrorState message={errorMessage(metricsQuery.error)} onRetry={() => void metricsQuery.refetch()} /> : series.length === 0 ? <EmptyState title="No metrics in this range" description="Run a check or wait for the scheduler to collect latency data." /> : (
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={series} margin={{ top: 8, right: 12, left: -14, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                      <XAxis dataKey="timestamp" tickFormatter={(value: string) => (timeRange === "7d" || timeRange === "30d" ? formatShortDate(value) : formatTime(value))} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} minTickGap={28} />
                      <YAxis tickFormatter={(value: number) => `${value}ms`} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} width={58} />
                      <ChartTooltip {...chartTooltip} labelFormatter={(value) => formatDateTime(String(value))} formatter={(value) => formatMs(Number(value))} />
                      <Area type="monotone" dataKey="p50_ms" name="p50" stroke="#22c55e" strokeWidth={1.6} fill="transparent" isAnimationActive={false} />
                      <Area type="monotone" dataKey="p95_ms" name="p95" stroke="var(--primary)" strokeWidth={2} fillOpacity={0.12} fill="var(--primary)" isAnimationActive={false} />
                      <Area type="monotone" dataKey="p99_ms" name="p99" stroke="#f59e0b" strokeWidth={1.4} strokeDasharray="4 4" fill="transparent" isAnimationActive={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>
            <Card>
              <CardHeader title="Requests by status class" />
              <div className="h-[280px] px-3 pb-4">
                {series.length === 0 ? <EmptyState title="No requests yet" /> : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={series} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                      <XAxis dataKey="timestamp" tickFormatter={(value: string) => (timeRange === "7d" || timeRange === "30d" ? formatShortDate(value) : formatTime(value))} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} minTickGap={28} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} width={40} />
                      <ChartTooltip {...chartTooltip} labelFormatter={(value) => formatDateTime(String(value))} />
                      <Bar dataKey="status_2xx" name="2xx" stackId="a" fill="#22c55e" isAnimationActive={false} />
                      <Bar dataKey="status_3xx" name="3xx" stackId="a" fill="#38bdf8" isAnimationActive={false} />
                      <Bar dataKey="status_4xx" name="4xx" stackId="a" fill="#f59e0b" isAnimationActive={false} />
                      <Bar dataKey="status_5xx" name="5xx" stackId="a" fill="#ef4444" isAnimationActive={false} />
                      <Bar dataKey="timeout_count" name="Timeout" stackId="a" fill="#8b5cf6" isAnimationActive={false} />
                      <Bar dataKey="network_error_count" name="Network" stackId="a" fill="#64748b" isAnimationActive={false} />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>
          </div>
          <Card>
            <CardHeader title="Recent checks" action={<Button size="sm" variant="ghost" onClick={() => setTab("history")}>View full history <ChevronRight size={13} /></Button>} />
            <div className="px-5 pb-4">
              {historyQuery.data?.items.length ? (
                <ul className="space-y-1.5">
                  {historyQuery.data.items.slice(0, 5).map((item) => (
                    <li key={item.id} className="flex flex-wrap items-center gap-2.5 rounded-lg border border-border bg-background/40 px-3 py-2 text-xs">
                      <span className={cn("mono w-9 font-semibold tabular", statusCodeTone(item.status_code))}>{item.status_code ?? "ERR"}</span>
                      <span className="tabular">{formatMs(item.total_ms)}</span>
                      <span className="text-muted">{item.error_type || "success"}</span>
                      <span className="ml-auto text-muted">{formatDateTime(item.checked_at)}</span>
                    </li>
                  ))}
                </ul>
              ) : <p className="text-xs text-muted">No check history in this range.</p>}
            </div>
          </Card>
        </TabsContent>

        <TabsContent value="history" className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label="Filter results by outcome" value={historyStatus} onChange={(event) => { setHistoryStatus(event.target.value); setHistoryPage(1); }} className="h-8 w-auto bg-surface text-xs"><option value="all">All outcomes</option><option value="errors">Errors only</option><option value="success">Successful only</option></Select>
            <Select aria-label="Filter results by source" value={historySource} onChange={(event) => { setHistorySource(event.target.value); setHistoryPage(1); }} className="h-8 w-auto bg-surface text-xs"><option value="">All sources</option><option value="active">Active checks</option><option value="real_traffic">Real traffic</option></Select>
            <span className="text-xs text-muted">{history?.total ?? 0} results</span>
            <a href={csvHref} className="ml-auto inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-surface px-2.5 text-xs font-medium text-foreground hover:border-border-strong"><Download size={13} /> Export CSV</a>
          </div>
          <Card className="overflow-hidden">
            {historyQuery.isLoading ? <div className="space-y-2 p-4">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-9" />)}</div> : historyQuery.isError ? <ErrorState message={errorMessage(historyQuery.error)} onRetry={() => void historyQuery.refetch()} /> : !history || history.items.length === 0 ? <EmptyState icon={<Clock size={18} />} title="No request history" description="Run a check or wait for monitoring data to arrive for this range." /> : (
              <div className="max-h-[620px] overflow-auto">
                <table className="w-full min-w-[800px] text-left text-xs">
                  <thead className="sticky top-0 z-10 border-b border-border bg-elevated text-[11px] uppercase tracking-wider text-muted">
                    <tr><th className="w-8 px-3 py-2.5" /><th className="px-3 py-2.5 font-medium">Time</th><th className="px-3 py-2.5 font-medium">Source</th><th className="px-3 py-2.5 font-medium">Status</th><th className="px-3 py-2.5 font-medium">Duration</th><th className="px-3 py-2.5 font-medium">Result</th><th className="px-3 py-2.5 font-medium">Size</th></tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {history.items.map((item) => (
                      <Fragment key={item.id}>
                        <tr className="cursor-pointer hover:bg-elevated/40" onClick={() => setExpandedRow(expandedRow === item.id ? null : item.id)}>
                          <td className="px-3 py-2.5 text-muted">{expandedRow === item.id ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</td>
                          <td className="whitespace-nowrap px-3 py-2.5 text-muted">{formatDateTime(item.checked_at)} {item.in_maintenance && <Badge tone="info" className="ml-1">maintenance</Badge>}</td>
                          <td className="px-3 py-2.5"><Badge tone={item.source === "real_traffic" ? "info" : "neutral"}>{item.source === "real_traffic" ? "Real traffic" : "Active"}</Badge></td>
                          <td className={cn("mono px-3 py-2.5 font-semibold tabular", statusCodeTone(item.status_code))}>{item.status_code ?? "ERR"}</td>
                          <td className="px-3 py-2.5 tabular">{formatMs(item.total_ms)}</td>
                          <td className="max-w-[280px] truncate px-3 py-2.5 text-muted">{item.error_type ? <span className="text-danger">{item.error_type}</span> : <span className="text-success">Success</span>}{item.error_message ? ` · ${item.error_message}` : ""}</td>
                          <td className="px-3 py-2.5 tabular text-muted">{formatBytes(item.response_size)}</td>
                        </tr>
                        {expandedRow === item.id && (
                          <tr className="bg-background/40">
                            <td />
                            <td colSpan={6} className="px-3 py-4">
                              <div className="grid gap-4 lg:grid-cols-3">
                                <div><p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Timing waterfall</p><TimingWaterfall result={item} /></div>
                                <div><p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Sanitized response headers</p><pre className="mono max-h-40 overflow-auto rounded-lg border border-border bg-surface p-2.5 text-[11px] leading-relaxed text-muted">{Object.keys(item.response_headers || {}).length ? Object.entries(item.response_headers).map(([k, v]) => `${k}: ${v}`).join("\n") : "No headers captured"}</pre></div>
                                <div><p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Response snippet</p><pre className="mono max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-border bg-surface p-2.5 text-[11px] leading-relaxed text-muted">{item.body_snippet || "Body snippet is captured only on failures."}</pre></div>
                              </div>
                              {item.assertion_failures.length > 0 && <div className="mt-3 rounded-lg border border-danger/25 bg-danger/10 px-3 py-2 text-xs text-danger">{item.assertion_failures.map((failure) => <p key={failure}>{failure}</p>)}</div>}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {history && history.total > history.page_size && (
              <div className="flex items-center justify-between border-t border-border px-4 py-3 text-xs text-muted">
                <span>Page {history.page} of {Math.max(1, Math.ceil(history.total / history.page_size))}</span>
                <div className="flex gap-2"><Button size="sm" variant="ghost" disabled={history.page <= 1} onClick={() => setHistoryPage((p) => Math.max(1, p - 1))}>Previous</Button><Button size="sm" variant="ghost" disabled={history.page * history.page_size >= history.total} onClick={() => setHistoryPage((p) => p + 1)}>Next</Button></div>
              </div>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="config">
          <Card className="p-5">
            <form onSubmit={saveConfig} className="space-y-5">
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Method" hint="Changing to or from a write method keeps safety acknowledgement rules in force."><Input value={endpoint.method} disabled /></Field>
                <Field label="Path"><Input value={path} onChange={(event) => setPath(event.target.value)} /></Field>
                <Field label="Display name"><Input value={name} onChange={(event) => setName(event.target.value)} /></Field>
                <Field label="Region label" hint="For future multi-location checks."><Input value={region} onChange={(event) => setRegion(event.target.value)} /></Field>
                <Field label="Description" className="sm:col-span-2"><Textarea rows={2} value={description} onChange={(event) => setDescription(event.target.value)} /></Field>
                <Field label="URL override" hint="Optional. Use a full URL or a path starting with / to replace the derived base URL + path." className="sm:col-span-2"><Input value={urlOverride} onChange={(event) => setUrlOverride(event.target.value)} placeholder="https://api.example.com/v1/health" /></Field>
              </div>
              <div className="border-t border-border pt-4">
                <p className="mb-3 text-sm font-semibold">Check schedule & assertions</p>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Field label="Interval (seconds)" hint="30s, 60s, 300s, 900s or custom"><Input type="number" min={5} value={interval} onChange={(event) => setIntervalValue(event.target.value)} /></Field>
                  <Field label="Timeout (seconds)"><Input type="number" step="0.5" min={0.5} max={120} value={timeout} onChange={(event) => setTimeoutValue(event.target.value)} /></Field>
                  <Field label="Expected status codes" hint="Comma-separated, e.g. 200, 201, 204"><Input value={expectedStatus} onChange={(event) => setExpectedStatus(event.target.value)} /></Field>
                  <Field label="Max latency (ms)" hint="Optional. Breach degrades the endpoint."><Input type="number" min={1} value={maxLatency} onChange={(event) => setMaxLatency(event.target.value)} placeholder="e.g. 800" /></Field>
                </div>
                <div className="mt-4 flex flex-wrap items-center gap-6">
                  <label className="flex items-center gap-2.5 text-sm"><Switch checked={followRedirects} onCheckedChange={setFollowRedirects} label="Follow redirects" /> Follow redirects <span className="text-xs text-muted">(every hop is SSRF-checked)</span></label>
                  <label className="flex items-center gap-2.5 text-sm"><Switch checked={!paused} onCheckedChange={(checked) => setPaused(!checked)} label="Active checks enabled" /> Active checks enabled</label>
                </div>
              </div>
              <div className="grid gap-4 border-t border-border pt-4 lg:grid-cols-2">
                <Field label="Query parameters (JSON object)" hint='Example: {"limit": 10, "expand": "items"}'><Textarea rows={4} className="mono text-xs" value={queryParams} onChange={(event) => setQueryParams(event.target.value)} /></Field>
                <Field label="Request headers (JSON object)" hint={endpoint.headers_configured ? "Headers are configured. Enter a new JSON object to replace them; leave blank to keep existing headers." : "Optional headers sent with every check. Stored encrypted."}><Textarea rows={4} className="mono text-xs" value={headersJson} onChange={(event) => setHeadersJson(event.target.value)} placeholder='{"X-Client": "APIMon"}' /></Field>
                <Field label="Body template" hint="Optional. Supports {{timestamp}}, {{iso_date}}, {{uuid}}. Write methods require safety acknowledgement to activate." className="lg:col-span-2"><Textarea rows={3} className="mono text-xs" value={bodyTemplate} onChange={(event) => setBodyTemplate(event.target.value)} /></Field>
              </div>
              <div className="flex items-center justify-end gap-2 border-t border-border pt-4">
                <Button onClick={() => setTab("overview")}>Cancel</Button>
                <Button type="submit" variant="primary" loading={savingConfig}><Save size={14} /> Save configuration</Button>
              </div>
            </form>
          </Card>
        </TabsContent>

        <TabsContent value="assertions">
          <Card className="p-5">
            <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
              <div><p className="text-sm font-semibold">Body assertions</p><p className="mt-1 text-xs leading-relaxed text-muted">Checks pass when the status code is expected and every assertion succeeds. JSON path supports dots and list indexes, e.g. <span className="mono">data.items.0.id</span>.</p></div>
              <Button size="sm" onClick={() => setAssertions((rows) => [...rows, { type: "contains", value: "", path: "" }])}><Plus size={13} /> Add assertion</Button>
            </div>
            {assertions.length === 0 ? (
              <EmptyState title="No body assertions configured" description="Add a “contains” check for text or compare a JSON path against an expected value." action={<Button size="sm" onClick={() => setAssertions([{ type: "contains", value: "", path: "" }])}><Plus size={13} /> Add first assertion</Button>} />
            ) : (
              <div className="space-y-2.5">
                {assertions.map((row, index) => (
                  <div key={index} className="grid gap-2.5 rounded-xl border border-border bg-background/40 p-3 sm:grid-cols-[180px_1fr_1fr_36px]">
                    <Select aria-label="Assertion type" value={row.type} onChange={(event) => setAssertions((rows) => rows.map((item, i) => (i === index ? { ...item, type: event.target.value as AssertionRow["type"] } : item)))}>
                      <option value="contains">Body contains text</option><option value="json_path_equals">JSON path equals value</option>
                    </Select>
                    {row.type === "json_path_equals" ? (
                      <>
                        <Input aria-label="JSON path" placeholder="data.status" value={row.path} onChange={(event) => setAssertions((rows) => rows.map((item, i) => (i === index ? { ...item, path: event.target.value } : item)))} />
                        <Input aria-label="Expected value" placeholder='Expected value, e.g. "healthy" or 200' value={row.value} onChange={(event) => setAssertions((rows) => rows.map((item, i) => (i === index ? { ...item, value: event.target.value } : item)))} />
                      </>
                    ) : (
                      <Input aria-label="Text to find" placeholder="Text that must appear in the response body" value={row.value} onChange={(event) => setAssertions((rows) => rows.map((item, i) => (i === index ? { ...item, value: event.target.value } : item)))} className="sm:col-span-2" />
                    )}
                    <Button size="icon" variant="ghost" aria-label="Remove assertion" onClick={() => setAssertions((rows) => rows.filter((_, i) => i !== index))}><Trash2 size={14} className="text-danger" /></Button>
                  </div>
                ))}
              </div>
            )}
            <div className="mt-4 flex justify-end"><Button variant="primary" loading={savingAssertions} onClick={() => void saveAssertions()}><Save size={14} /> Save assertions</Button></div>
          </Card>
        </TabsContent>

        <TabsContent value="incidents">
          <Card>
            {incidentsQuery.isLoading ? <div className="space-y-2 p-4">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div> : endpointIncidents.length === 0 ? <EmptyState title="No incidents for this endpoint" description="Incidents open here after consecutive failures or sustained degradation." /> : (
              <ul className="divide-y divide-border">
                {endpointIncidents.map((incident) => (
                  <li key={incident.id}><Link to={`/incidents/${incident.id}`} className="flex flex-wrap items-center gap-3 px-5 py-3.5 transition-colors hover:bg-elevated/40"><StatusBadge status={incident.status} /><Badge tone={incident.severity === "critical" ? "danger" : incident.severity === "warning" ? "warning" : "info"}>{incident.severity}</Badge><span className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">{incident.title}</span><span className="text-xs text-muted">{formatDateTime(incident.started_at)} · {formatDuration(incident.duration_seconds)}</span></Link></li>
                ))}
              </ul>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="rules">
          <Card>
            <CardHeader title="Alert rules that apply to this endpoint" description="Project, service, group and endpoint-scoped rules are shown." action={<Link to="/alerts"><Button size="sm" variant="ghost">Manage in Alerts <ChevronRight size={13} /></Button></Link>} />
            {rulesQuery.isLoading ? <div className="space-y-2 p-4">{Array.from({ length: 2 }).map((_, i) => <Skeleton key={i} className="h-12" />)}</div> : relevantRules.length === 0 ? <EmptyState title="No rules cover this endpoint" description="Create a down, latency, or error-rate rule from the Alerts page." /> : (
              <ul className="divide-y divide-border border-t border-border">
                {relevantRules.map((rule) => (
                  <li key={rule.id} className="flex flex-wrap items-center gap-3 px-5 py-3.5 text-sm"><Badge tone={rule.severity === "critical" ? "danger" : rule.severity === "warning" ? "warning" : "info"}>{rule.severity}</Badge><span className="font-medium text-foreground">{rule.name}</span><span className="text-xs text-muted">{rule.rule_type.replace(/_/g, " ")} · scope: {rule.scope_type}</span><Badge tone={rule.is_enabled ? "success" : "neutral"} className="ml-auto">{rule.is_enabled ? "Enabled" : "Disabled"}</Badge></li>
                ))}
              </ul>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="source">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader title="Discovery source" description="Static analysis only — repository code is never executed." />
              <dl className="space-y-3 px-5 pb-5 text-sm">
                {[["Framework", endpoint.framework || "—"], ["Source origin", endpoint.source_origin], ["Source file", endpoint.source_file ? `${endpoint.source_file}${endpoint.source_line ? `:${endpoint.source_line}` : ""}` : "Manually added"], ["Confidence", endpoint.confidence], ["Auth required (best guess)", endpoint.auth_required === null ? "Unknown" : endpoint.auth_required ? "Yes" : "No"]].map(([label, value]) => (
                  <div key={label} className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-3 last:border-0 last:pb-0"><dt className="text-xs text-muted">{label}</dt><dd className="mono max-w-[70%] break-all text-right text-xs text-foreground">{value}</dd></div>
                ))}
              </dl>
            </Card>
            <Card>
              <CardHeader title="Related database tables" description="Heuristically matched from migrations, ORM models, and path tokens." />
              <div className="flex flex-wrap gap-2 px-5 pb-5">{endpoint.related_tables.length ? endpoint.related_tables.map((table) => <Badge key={table} tone="primary" className="mono">{table}</Badge>) : <p className="text-xs text-muted">No related tables were inferred for this endpoint.</p>}</div>
              <div className="border-t border-border px-5 py-4">
                <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted">Tags</p>
                <div className="flex flex-wrap gap-2">{endpoint.tags.length ? endpoint.tags.map((tag) => <Badge key={tag}>{tag}</Badge>) : <span className="text-xs text-muted">No tags</span>}</div>
              </div>
            </Card>
            <Card className="lg:col-span-2">
              <CardHeader title="Parameters" description="Extracted from API specifications and source metadata." />
              <div className="overflow-x-auto px-5 pb-5">
                {endpoint.parameters.length === 0 ? <p className="text-xs text-muted">No parameters were extracted for this endpoint.</p> : (
                  <table className="w-full text-left text-xs"><thead className="border-b border-border text-[11px] uppercase tracking-wider text-muted"><tr><th className="py-2 pr-4 font-medium">Name</th><th className="py-2 pr-4 font-medium">Location</th><th className="py-2 pr-4 font-medium">Type</th><th className="py-2 font-medium">Required</th></tr></thead><tbody className="divide-y divide-border">{endpoint.parameters.map((param, index) => <tr key={`${param.name}-${index}`}><td className="mono py-2 pr-4">{param.name}</td><td className="py-2 pr-4 text-muted">{param.in || "—"}</td><td className="py-2 pr-4 text-muted">{param.type || "—"}</td><td className="py-2 text-muted">{param.required ? "Yes" : "No"}</td></tr>)}</tbody></table>
                )}
              </div>
            </Card>
          </div>
        </TabsContent>
      </Tabs>

      <Dialog open={resumeDialogOpen} onOpenChange={setResumeDialogOpen}>
        <DialogContent title="Enable active checks for a write request?" description="This endpoint uses a method that can change or delete data when called.">
          <div className="space-y-4">
            <div className="flex items-start gap-2.5 rounded-lg border border-warning/30 bg-warning/10 p-3 text-xs leading-relaxed"><ShieldAlert size={16} className="mt-0.5 shrink-0 text-warning" /><span>Only enable this if the request is safe to run repeatedly on a schedule (for example a dedicated test record or idempotent operation).</span></div>
            <label className="flex cursor-pointer items-start gap-2.5 text-xs leading-relaxed"><input type="checkbox" checked={resumeAcknowledged} onChange={(event) => setResumeAcknowledged(event.target.checked)} className="mt-0.5 h-4 w-4 accent-[var(--warning)]" /><span>I understand the side effects and confirm it is safe to call {endpoint.method} {endpoint.path}.</span></label>
            <div className="flex justify-end gap-2"><Button onClick={() => setResumeDialogOpen(false)}>Cancel</Button><Button variant="primary" disabled={!resumeAcknowledged} onClick={() => { setPaused(false); void setPauseState(false, true); }}><Play size={13} /> Enable checks</Button></div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
