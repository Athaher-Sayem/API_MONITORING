import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  Gauge,
  Globe2,
  Radio,
  RefreshCw,
  ServerCrash,
  Timer,
  TrendingUp,
  Zap,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip as ChartTooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { cn, formatDuration, formatMs, formatNumber, formatPercent, formatShortDate, formatTime, statusLabel, timeAgo } from "../lib/format";
import type { Incident, MetricPoint, ProjectOverview } from "../lib/types";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, MethodBadge, PageHeader, Skeleton, Sparkline, StatusDot } from "../components/ui";

const DONUT_COLORS: Record<string, string> = {
  "2xx": "#22c55e",
  "3xx": "#38bdf8",
  "4xx": "#f59e0b",
  "5xx": "#ef4444",
  timeout: "#8b5cf6",
  network_error: "#64748b",
};

function ChartTooltipStyle() {
  return {
    contentStyle: {
      background: "var(--surface)",
      border: "1px solid var(--border)",
      borderRadius: 10,
      fontSize: 12,
      color: "var(--foreground)",
      boxShadow: "var(--shadow-card)",
    },
    labelStyle: { color: "var(--muted)", marginBottom: 4 },
    itemStyle: { color: "var(--foreground)" },
  };
}

function KpiCard({
  label,
  value,
  sub,
  icon,
  delta,
  deltaGoodWhenUp = true,
  spark,
  sparkColor,
}: {
  label: string;
  value: string;
  sub?: string;
  icon: React.ReactNode;
  delta?: number | null;
  deltaGoodWhenUp?: boolean;
  spark?: number[];
  sparkColor?: string;
}) {
  const hasDelta = delta !== null && delta !== undefined;
  const up = hasDelta && (delta as number) >= 0;
  const positive = up === deltaGoodWhenUp;
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted">{label}</p>
          <p className="mt-1.5 text-[1.45rem] font-semibold leading-none tracking-tight tabular text-foreground">{value}</p>
        </div>
        <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-border bg-elevated text-primary">{icon}</span>
      </div>
      <div className="mt-3 flex items-end justify-between gap-3">
        <div className="min-w-0">
          {hasDelta ? (
            <span className={cn("inline-flex items-center gap-1 text-[11px] font-medium", positive ? "text-success" : "text-danger")}>
              {up ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}
              {Math.abs(delta as number).toFixed(1)}{label === "Overall uptime" || label === "Error rate" ? " pp" : "%"}
            </span>
          ) : (
            <span className="text-[11px] text-muted">vs previous period</span>
          )}
          {sub && <p className="mt-0.5 truncate text-[11px] text-muted">{sub}</p>}
        </div>
        {spark && spark.length > 0 && (
          <div className="w-20 shrink-0">
            <Sparkline data={spark} color={sparkColor || "var(--primary)"} height={28} />
          </div>
        )}
      </div>
    </Card>
  );
}

interface LiveEvent {
  id: string;
  at: string;
  method?: string;
  path?: string;
  health?: string;
  latency_ms?: number;
  status?: number | null;
  success?: boolean;
}

function useLiveActivity(projectId: string | undefined) {
  const [events, setEvents] = useState<LiveEvent[]>([]);
  useEffect(() => {
    if (!projectId || typeof EventSource === "undefined") return;
    const source = new EventSource(`/api/v1/events?project_id=${projectId}`);
    source.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data) as Record<string, unknown>;
        if (data.type !== "check.completed") return;
        setEvents((items) =>
          [
            {
              id: String(data.result_id || `${Date.now()}-${Math.random()}`),
              at: String(data.at || new Date().toISOString()),
              method: String(data.method || "GET"),
              path: String(data.path || String(data.endpoint_id || "").slice(0, 8)),
              health: String(data.health || "unknown"),
              latency_ms: Number(data.latency_ms || 0),
              status: data.status as number | null,
              success: Boolean(data.success),
            },
            ...items,
          ].slice(0, 8),
        );
      } catch {
        // ignore malformed events
      }
    };
    return () => source.close();
  }, [projectId]);
  return events;
}

function StatusBanner({ status, counts }: { status: string; counts: ProjectOverview["status_counts"] }) {
  const config =
    status === "major_outage"
      ? { icon: ServerCrash, title: "Major outage", text: `${counts.down} endpoint${counts.down === 1 ? "" : "s"} currently down. Check open incidents for details.`, tone: "danger" }
      : status === "partial_degradation"
        ? { icon: AlertTriangle, title: "Partial degradation", text: `${counts.degraded} degraded endpoint${counts.degraded === 1 ? "" : "s"} — service is mostly healthy, but investigate performance.`, tone: "warning" }
        : { icon: CheckCircle2, title: "All systems operational", text: `${counts.healthy} healthy endpoint${counts.healthy === 1 ? "" : "s"}${counts.paused ? ` · ${counts.paused} paused` : ""}.`, tone: "success" };
  const Icon = config.icon;
  const classes =
    config.tone === "danger"
      ? "border-danger/30 bg-danger/10 text-danger"
      : config.tone === "warning"
        ? "border-warning/30 bg-warning/10 text-warning"
        : "border-success/30 bg-success/10 text-success";
  return (
    <div className={cn("flex items-center gap-3 rounded-xl border px-4 py-3.5", classes)}>
      <Icon size={20} className="shrink-0" />
      <div className="min-w-0">
        <p className="text-sm font-semibold">{config.title}</p>
        <p className="text-xs opacity-80">{config.text}</p>
      </div>
      <Link to="/incidents" className="ml-auto shrink-0 rounded-lg border border-current/25 bg-surface/40 px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-surface">
        View incidents
      </Link>
    </div>
  );
}

export function OverviewPage() {
  const { project, rangeQuery, timeRange } = useApp();
  const [visibleSeries, setVisibleSeries] = useState({ p50: true, p95: true, p99: true });
  const liveEvents = useLiveActivity(project?.id);

  const overviewQuery = useQuery({
    queryKey: ["overview", project?.id, rangeQuery],
    queryFn: () => api<ProjectOverview>(`/projects/${project!.id}/overview?${rangeQuery}`),
    enabled: Boolean(project),
  });

  const incidentsQuery = useQuery({
    queryKey: ["incidents", "overview", project?.id],
    queryFn: () => api<{ items: Incident[] }>(`/projects/${project!.id}/incidents?page_size=8`),
    enabled: Boolean(project),
  });

  const now = useMemo(() => Date.now(), [rangeQuery]);
  const ninetyStart = useMemo(() => new Date(now - 89 * 86400_000).toISOString(), [now]);
  const ninetyEnd = useMemo(() => new Date(now + 60_000).toISOString(), [now]);
  const stripQuery = useQuery({
    queryKey: ["overview", "strip", project?.id],
    queryFn: () =>
      api<{ series: MetricPoint[] }>(
        `/projects/${project!.id}/metrics/timeseries?range=custom&start=${encodeURIComponent(ninetyStart)}&end=${encodeURIComponent(ninetyEnd)}&resolution=1d`,
      ),
    enabled: Boolean(project),
  });

  if (!project) return null;
  if (overviewQuery.isLoading) {
    return (
      <div>
        <PageHeader title="Overview" description="Live health, latency and incident posture for your API." />
        <div className="mb-5"><Skeleton className="h-16 w-full" /></div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
          {Array.from({ length: 6 }).map((_, index) => <Skeleton key={index} className="h-[118px]" />)}
        </div>
        <div className="mt-4 grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-[320px] lg:col-span-2" />
          <Skeleton className="h-[320px]" />
        </div>
      </div>
    );
  }
  if (overviewQuery.isError) {
    return <ErrorState message={errorMessage(overviewQuery.error)} onRetry={() => void overviewQuery.refetch()} />;
  }
  const data = overviewQuery.data!;
  const summary = data.summary;
  const series = data.series;
  const incidents = incidentsQuery.data?.items ?? [];
  const rangeStart = new Date(data.range.start).getTime();
  const rangeEnd = new Date(data.range.end).getTime();
  const overlayIncidents = incidents.filter((incident) => {
    const start = new Date(incident.started_at).getTime();
    const end = incident.ended_at ? new Date(incident.ended_at).getTime() : Date.now();
    return end >= rangeStart && start <= rangeEnd;
  });
  const hasData = summary.count > 0;
  const donutData = Object.entries(data.status_distribution)
    .filter(([, value]) => value > 0)
    .map(([name, value]) => ({ name, value }));
  const stripBuckets = (stripQuery.data?.series ?? []).filter((point) => point.count > 0);
  const activeEndpoints = data.endpoints.filter((endpoint) => !endpoint.is_paused);
  const failing = data.most_failing;
  const maxSlow = Math.max(1, ...data.slowest.map((row) => row.avg_ms));
  const counts = data.status_counts;
  const showEmpty = !hasData && counts.paused === counts.total && counts.total > 0;

  return (
    <div>
      <PageHeader
        title="Overview"
        description={`${project.name} · ${timeRange === "custom" ? "custom range" : `last ${timeRange}`} · refreshed ${timeAgo(new Date().toISOString())}`}
        actions={
          <Button size="sm" variant="secondary" onClick={() => void overviewQuery.refetch()} loading={overviewQuery.isFetching}>
            <RefreshCw size={13} /> Refresh
          </Button>
        }
      />

      {showEmpty && (
        <Card className="mb-5 border-primary/25 bg-primary/5 p-4">
          <div className="flex flex-wrap items-center gap-3">
            <Zap size={18} className="text-primary" />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-foreground">Your catalog is ready, but no active checks have run yet</p>
              <p className="text-xs text-muted">GET and HEAD endpoints start automatically. Open an endpoint and click “Run check now” or wait for the next scheduler pass.</p>
            </div>
            <Link to="/endpoints"><Button size="sm" variant="secondary">Open endpoints</Button></Link>
          </div>
        </Card>
      )}

      <div className="space-y-4">
        <StatusBanner status={data.status} counts={counts} />

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
          <KpiCard label="Overall uptime" value={hasData ? formatPercent(summary.uptime_percent) : "—"} icon={<Globe2 size={15} />} delta={hasData ? data.deltas.uptime_percent : null} deltaGoodWhenUp spark={series.map((p) => (p.count ? (p.success_count / p.count) * 100 : 0))} sparkColor="#22c55e" sub={hasData ? `${summary.success_count} successful` : "No check data"} />
          <KpiCard label="Avg response time" value={hasData ? formatMs(summary.avg_ms) : "—"} icon={<Timer size={15} />} delta={hasData ? data.deltas.avg_ms : null} deltaGoodWhenUp={false} spark={series.map((p) => p.avg_ms)} sub="Across all endpoints" />
          <KpiCard label="p95 latency" value={hasData ? formatMs(summary.p95_ms) : "—"} icon={<Gauge size={15} />} delta={hasData ? data.deltas.p95_ms : null} deltaGoodWhenUp={false} spark={series.map((p) => p.p95_ms)} sparkColor="#f59e0b" sub="95th percentile" />
          <KpiCard label="Total requests" value={formatNumber(summary.count)} icon={<Activity size={15} />} delta={hasData ? data.deltas.count : null} spark={series.map((p) => p.count)} sub={`${activeEndpoints.length} active endpoints`} />
          <KpiCard label="Error rate" value={hasData ? formatPercent(summary.error_rate, 3) : "—"} icon={<TrendingUp size={15} />} delta={hasData ? data.deltas.error_rate : null} deltaGoodWhenUp={false} spark={series.map((p) => (p.count ? (p.error_count / p.count) * 100 : 0))} sparkColor="#ef4444" sub={`${summary.error_count} failed checks`} />
          <KpiCard label="Open incidents" value={String(data.open_incidents)} icon={<AlertTriangle size={15} />} delta={undefined} sub={data.open_incidents ? "Needs attention" : "Nothing open"} />
        </div>

        <div className="grid gap-4 xl:grid-cols-3">
          <Card className="xl:col-span-2">
            <CardHeader
              title="Response time"
              description="p50, p95 and p99 latency with incident windows highlighted."
              action={
                <div className="flex items-center gap-1">
                  {(["p50", "p95", "p99"] as const).map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setVisibleSeries((state) => ({ ...state, [key]: !state[key] }))}
                      className={cn(
                        "rounded-md border px-2 py-1 text-[11px] font-medium transition-colors",
                        visibleSeries[key] ? "border-border-strong bg-elevated text-foreground" : "border-transparent text-muted hover:text-foreground",
                      )}
                    >
                      {key}
                    </button>
                  ))}
                </div>
              }
            />
            <div className="h-[270px] px-3 pb-4">
              {series.length === 0 ? (
                <EmptyState title="No latency data in this range" description="Once checks run, response-time trends appear here." />
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={series} margin={{ top: 8, right: 12, left: -14, bottom: 0 }}>
                    <defs>
                      <linearGradient id="p95Fill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="var(--primary)" stopOpacity={0.28} />
                        <stop offset="100%" stopColor="var(--primary)" stopOpacity={0.02} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                    <XAxis dataKey="timestamp" tickFormatter={(value: string) => formatTime(value)} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} minTickGap={24} />
                    <YAxis tickFormatter={(value: number) => `${value}ms`} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} width={58} />
                    <ChartTooltip {...ChartTooltipStyle()} labelFormatter={(value) => formatShortDate(String(value)) + " " + formatTime(String(value))} formatter={(value) => formatMs(Number(value))} />
                    {overlayIncidents.map((incident) => (
                      <ReferenceArea key={incident.id} x1={incident.started_at} x2={incident.ended_at || series[series.length - 1]?.timestamp} fill="#ef4444" fillOpacity={0.07} strokeOpacity={0} />
                    ))}
                    {visibleSeries.p50 && <Area type="monotone" dataKey="p50_ms" name="p50" stroke="#22c55e" strokeWidth={1.6} fill="transparent" dot={false} isAnimationActive={false} />}
                    {visibleSeries.p95 && <Area type="monotone" dataKey="p95_ms" name="p95" stroke="var(--primary)" strokeWidth={2} fill="url(#p95Fill)" dot={false} isAnimationActive={false} />}
                    {visibleSeries.p99 && <Area type="monotone" dataKey="p99_ms" name="p99" stroke="#f59e0b" strokeWidth={1.4} strokeDasharray="4 4" fill="transparent" dot={false} isAnimationActive={false} />}
                  </AreaChart>
                </ResponsiveContainer>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader title="Status-code distribution" description="Response classes across the selected range." />
            <div className="px-4 pb-5">
              {donutData.length === 0 ? (
                <EmptyState title="No responses yet" description="Status-class mix appears after checks complete." className="py-8" />
              ) : (
                <div className="flex items-center gap-4">
                  <div className="relative h-[180px] w-[180px] shrink-0">
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie data={donutData} dataKey="value" nameKey="name" innerRadius={52} outerRadius={78} paddingAngle={2} stroke="none">
                          {donutData.map((entry) => <Cell key={entry.name} fill={DONUT_COLORS[entry.name] || "#64748b"} />)}
                        </Pie>
                        <ChartTooltip {...ChartTooltipStyle()} formatter={(value) => formatNumber(Number(value))} />
                      </PieChart>
                    </ResponsiveContainer>
                    <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                      <span className="text-xl font-semibold tabular">{formatNumber(summary.count)}</span>
                      <span className="text-[10px] uppercase tracking-wider text-muted">responses</span>
                    </div>
                  </div>
                  <ul className="min-w-0 flex-1 space-y-2">
                    {Object.entries(data.status_distribution).map(([name, value]) => (
                      <li key={name} className="flex items-center gap-2 text-xs">
                        <span className="h-2 w-2 rounded-full" style={{ background: DONUT_COLORS[name] }} />
                        <span className="text-muted">{name === "network_error" ? "Network" : name === "timeout" ? "Timeout" : name}</span>
                        <span className="ml-auto font-medium tabular">{formatNumber(value)}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </Card>
        </div>

        <div className="grid gap-4 xl:grid-cols-3">
          <Card className="xl:col-span-2">
            <CardHeader title="Requests over time" description="Stacked by HTTP status class, timeout, and network failures." />
            <div className="h-[230px] px-3 pb-4">
              {series.length === 0 ? (
                <EmptyState title="No requests recorded" className="py-8" />
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={series} margin={{ top: 8, right: 12, left: -18, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                    <XAxis dataKey="timestamp" tickFormatter={(value: string) => formatTime(value)} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} minTickGap={24} />
                    <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} width={42} />
                    <ChartTooltip {...ChartTooltipStyle()} labelFormatter={(value) => formatShortDate(String(value)) + " " + formatTime(String(value))} />
                    <Bar dataKey="status_2xx" name="2xx" stackId="s" fill="#22c55e" isAnimationActive={false} />
                    <Bar dataKey="status_3xx" name="3xx" stackId="s" fill="#38bdf8" isAnimationActive={false} />
                    <Bar dataKey="status_4xx" name="4xx" stackId="s" fill="#f59e0b" isAnimationActive={false} />
                    <Bar dataKey="status_5xx" name="5xx" stackId="s" fill="#ef4444" isAnimationActive={false} />
                    <Bar dataKey="timeout_count" name="Timeout" stackId="s" fill="#8b5cf6" isAnimationActive={false} />
                    <Bar dataKey="network_error_count" name="Network" stackId="s" fill="#64748b" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader title="90-day uptime" description="Each segment is one day; hover for details." />
            <div className="px-5 pb-5">
              {stripBuckets.length === 0 ? (
                <EmptyState title="No 90-day history yet" description="Daily uptime segments build as checks run." className="py-6" />
              ) : (
                <>
                  <div className="flex h-10 items-end gap-[2px]">
                    {Array.from({ length: 90 }).map((_, index) => {
                      const date = new Date(now - (89 - index) * 86400_000);
                      const key = date.toISOString().slice(0, 10);
                      const point = stripBuckets.find((item) => item.timestamp?.slice(0, 10) === key);
                      const uptime = point ? (point.success_count / Math.max(1, point.count)) * 100 : null;
                      const color = uptime === null ? "bg-border/70" : uptime >= 99.5 ? "bg-success" : uptime >= 95 ? "bg-warning" : "bg-danger";
                      return (
                        <span
                          key={index}
                          title={uptime === null ? `${key}: no data` : `${key}: ${uptime.toFixed(2)}% uptime`}
                          className={cn("min-w-[2px] flex-1 rounded-[2px]", color)}
                          style={{ height: uptime === null ? "35%" : uptime >= 99.5 ? "100%" : uptime >= 95 ? "72%" : "45%" }}
                        />
                      );
                    })}
                  </div>
                  <div className="mt-2 flex justify-between text-[10px] text-muted"><span>90 days ago</span><span>Today</span></div>
                  <div className="mt-4 grid grid-cols-3 gap-2 text-center">
                    <div className="rounded-lg border border-border bg-background/50 p-2.5"><p className="text-sm font-semibold tabular text-success">{counts.healthy}</p><p className="text-[10px] uppercase tracking-wider text-muted">Healthy</p></div>
                    <div className="rounded-lg border border-border bg-background/50 p-2.5"><p className="text-sm font-semibold tabular text-warning">{counts.degraded}</p><p className="text-[10px] uppercase tracking-wider text-muted">Degraded</p></div>
                    <div className="rounded-lg border border-border bg-background/50 p-2.5"><p className="text-sm font-semibold tabular text-danger">{counts.down}</p><p className="text-[10px] uppercase tracking-wider text-muted">Down</p></div>
                  </div>
                </>
              )}
            </div>
          </Card>
        </div>

        <div className="grid gap-4 xl:grid-cols-3">
          <Card>
            <CardHeader title="Slowest endpoints" description="Ranked by average latency." />
            <div className="px-5 pb-4">
              {data.slowest.length === 0 ? (
                <EmptyState title="No latency data yet" className="py-6" />
              ) : (
                <ul className="space-y-3">
                  {data.slowest.map((row) => (
                    <li key={row.endpoint_id}>
                      <Link to={`/endpoints/${row.endpoint_id}`} className="group block rounded-lg p-1 transition-colors hover:bg-elevated">
                        <div className="flex items-center gap-2">
                          <MethodBadge method={row.method} />
                          <span className="mono truncate text-xs text-foreground group-hover:text-primary">{row.path}</span>
                          <span className="ml-auto shrink-0 text-xs font-medium tabular">{formatMs(row.avg_ms)}</span>
                        </div>
                        <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-elevated">
                          <div className="h-full rounded-full bg-warning/80" style={{ width: `${Math.max(4, (row.avg_ms / maxSlow) * 100)}%` }} />
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader title="Most failing endpoints" description="Ranked by error rate in this range." />
            <div className="px-5 pb-4">
              {failing.length === 0 ? (
                <EmptyState title="No failing endpoints" description="Every monitored endpoint stayed within expected results." className="py-6" />
              ) : (
                <ul className="space-y-3">
                  {failing.map((row) => (
                    <li key={row.endpoint_id}>
                      <Link to={`/endpoints/${row.endpoint_id}`} className="group block rounded-lg p-1 transition-colors hover:bg-elevated">
                        <div className="flex items-center gap-2">
                          <MethodBadge method={row.method} />
                          <span className="mono truncate text-xs text-foreground group-hover:text-primary">{row.path}</span>
                          <span className="ml-auto shrink-0 text-xs font-medium tabular text-danger">{formatPercent(row.error_rate, 1)}</span>
                        </div>
                        <div className="mt-1.5 flex items-center gap-2">
                          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-elevated">
                            <div className="h-full rounded-full bg-danger/80" style={{ width: `${Math.max(4, row.error_rate)}%` }} />
                          </div>
                          <span className="text-[10px] text-muted">{row.error_count} failed</span>
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Recent incidents"
              action={<Link to="/incidents" className="text-xs font-medium text-primary hover:underline">View all</Link>}
            />
            <div className="px-4 pb-4">
              {incidentsQuery.isLoading ? (
                <div className="space-y-2 p-2">{Array.from({ length: 3 }).map((_, index) => <Skeleton key={index} className="h-12" />)}</div>
              ) : incidents.length === 0 ? (
                <EmptyState icon={<CheckCircle2 size={18} />} title="No incidents yet" description="When something breaks, incidents and alerts show up here." className="py-6" />
              ) : (
                <ul className="space-y-1.5">
                  {incidents.slice(0, 5).map((incident) => (
                    <li key={incident.id}>
                      <Link to={`/incidents/${incident.id}`} className="flex items-start gap-2.5 rounded-lg px-2 py-2 transition-colors hover:bg-elevated">
                        <StatusDot status={incident.status} pulse />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-medium text-foreground">{incident.title}</p>
                          <p className="mt-0.5 text-[11px] text-muted">
                            {timeAgo(incident.started_at)} · {formatDuration(incident.duration_seconds)} · {statusLabel(incident.status)}
                          </p>
                        </div>
                        <Badge tone={incident.severity === "critical" ? "danger" : incident.severity === "warning" ? "warning" : "info"}>{incident.severity}</Badge>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Card>
        </div>

        <Card>
          <CardHeader
            title={<span className="inline-flex items-center gap-2"><Radio size={14} className="text-primary" /> Live activity</span>}
            description="Real-time check results arrive over Server-Sent Events."
            action={<span className="inline-flex items-center gap-1.5 text-[11px] text-muted"><Clock size={12} /> {liveEvents.length ? `${liveEvents.length} recent` : "Listening"}</span>}
          />
          <div className="px-5 pb-4">
            {liveEvents.length === 0 ? (
              <p className="rounded-lg border border-dashed border-border px-3 py-4 text-xs text-muted">
                Waiting for live check events. Active endpoints stream their results here as the scheduler runs them.
              </p>
            ) : (
              <ul className="grid gap-2 sm:grid-cols-2">
                {liveEvents.map((event) => (
                  <li key={event.id} className="flex items-center gap-2.5 rounded-lg border border-border bg-background/50 px-3 py-2 text-xs">
                    <StatusDot status={event.health || (event.success ? "healthy" : "down")} pulse />
                    <span className="mono truncate text-foreground">{event.path}</span>
                    <span className={cn("ml-auto font-medium tabular", event.success ? "text-success" : "text-danger")}>{event.status ?? "ERR"}</span>
                    <span className="tabular text-muted">{formatMs(event.latency_ms)}</span>
                    <span className="text-[10px] text-muted">{formatTime(event.at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
