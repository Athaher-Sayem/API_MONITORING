import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, CheckCircle2, Clock, Gauge, RefreshCw, Siren } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { formatDateTime, formatDuration, timeAgo } from "../lib/format";
import type { Incident } from "../lib/types";
import { Badge, Button, Card, EmptyState, ErrorState, MethodBadge, PageHeader, Select, SeverityBadge, Skeleton, StatusBadge } from "../components/ui";

interface IncidentSummary {
  total: number;
  ongoing: number;
  acknowledged: number;
  resolved: number;
  mttr_minutes: number;
  incident_frequency_per_day: number;
}

export function IncidentsPage() {
  const { project } = useApp();
  const [status, setStatus] = useState("all");
  const [severity, setSeverity] = useState("all");
  const summaryQuery = useQuery({
    queryKey: ["incidents", "summary", project?.id],
    queryFn: () => api<IncidentSummary>(`/projects/${project!.id}/incidents/summary`),
    enabled: Boolean(project),
  });
  const incidentsQuery = useQuery({
    queryKey: ["incidents", project?.id, status, severity],
    queryFn: () => {
      const params = new URLSearchParams({ status, page_size: "100" });
      if (severity !== "all") params.set("severity", severity);
      return api<{ items: Incident[]; total: number }>(`/projects/${project!.id}/incidents?${params.toString()}`);
    },
    enabled: Boolean(project),
  });
  if (!project) return null;
  const summary = summaryQuery.data;
  const incidents = incidentsQuery.data?.items ?? [];
  const openCount = summary ? summary.ongoing + summary.acknowledged : 0;

  return (
    <div>
      <PageHeader
        title="Incidents"
        description="Grouped outages, degradation, recovery state, and MTTR across your API."
        actions={<Button size="sm" variant="secondary" loading={incidentsQuery.isFetching} onClick={() => { void incidentsQuery.refetch(); void summaryQuery.refetch(); }}><RefreshCw size={13} /> Refresh</Button>}
      />

      <div className="mb-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[
          { label: "Open incidents", value: String(openCount), icon: Siren, tone: openCount ? "text-danger" : "text-success", sub: `${summary?.ongoing ?? 0} ongoing · ${summary?.acknowledged ?? 0} acknowledged` },
          { label: "Mean time to resolve", value: summary ? formatDuration(Math.round(summary.mttr_minutes * 60)) : "—", icon: Clock, tone: "text-primary", sub: "Across resolved incidents" },
          { label: "Incident frequency", value: summary ? summary.incident_frequency_per_day.toFixed(2) : "—", icon: Gauge, tone: "text-foreground", sub: "Incidents per day (30d)" },
          { label: "Resolved", value: String(summary?.resolved ?? 0), icon: CheckCircle2, tone: "text-success", sub: `${summary?.total ?? 0} total incidents` },
        ].map(({ label, value, icon: Icon, tone, sub }) => (
          <Card key={label} className="p-4">
            <div className="flex items-start justify-between"><div><p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted">{label}</p><p className={`mt-1.5 text-2xl font-semibold tracking-tight tabular ${tone}`}>{value}</p></div><span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-elevated text-primary"><Icon size={15} /></span></div>
            <p className="mt-2 text-[11px] text-muted">{sub}</p>
          </Card>
        ))}
      </div>

      <Card className="mb-4 flex flex-wrap items-center gap-2 p-3">
        <Select aria-label="Filter incidents by status" value={status} onChange={(event) => setStatus(event.target.value)} className="h-8 w-auto bg-background/60 text-xs">
          <option value="all">All statuses</option><option value="open">Open (ongoing + acknowledged)</option><option value="ongoing">Ongoing</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved</option>
        </Select>
        <Select aria-label="Filter incidents by severity" value={severity} onChange={(event) => setSeverity(event.target.value)} className="h-8 w-auto bg-background/60 text-xs">
          <option value="all">All severities</option><option value="critical">Critical</option><option value="warning">Warning</option><option value="info">Info</option>
        </Select>
        <span className="ml-auto text-xs text-muted">{incidentsQuery.data?.total ?? 0} incidents</span>
      </Card>

      {incidentsQuery.isLoading ? (
        <div className="space-y-2">{Array.from({ length: 4 }).map((_, index) => <Skeleton key={index} className="h-20" />)}</div>
      ) : incidentsQuery.isError ? (
        <ErrorState message={errorMessage(incidentsQuery.error)} onRetry={() => void incidentsQuery.refetch()} />
      ) : incidents.length === 0 ? (
        <Card><EmptyState icon={<CheckCircle2 size={19} />} title="No incidents match these filters" description="When endpoints fail consecutively or breach latency thresholds, incidents are created automatically and appear here." /></Card>
      ) : (
        <div className="space-y-2.5">
          {incidents.map((incident) => (
            <Link key={incident.id} to={`/incidents/${incident.id}`} className="group block rounded-xl border border-border bg-surface p-4 shadow-[var(--shadow-card)] transition-colors hover:border-border-strong">
              <div className="flex flex-wrap items-start gap-3">
                <span className={`mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border ${incident.status === "resolved" ? "border-success/25 bg-success/10 text-success" : incident.severity === "critical" ? "border-danger/25 bg-danger/10 text-danger" : "border-warning/25 bg-warning/10 text-warning"}`}>
                  {incident.status === "resolved" ? <CheckCircle2 size={15} /> : <AlertTriangle size={15} />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-semibold text-foreground group-hover:text-primary">{incident.title}</p>
                    {incident.is_group && <Badge tone="primary">Service group · {incident.endpoint_count} endpoints</Badge>}
                    <StatusBadge status={incident.status} />
                    <SeverityBadge severity={incident.severity} />
                    {incident.is_muted && <Badge tone="neutral">Muted</Badge>}
                  </div>
                  <p className="mt-1 line-clamp-1 text-xs text-muted">{incident.description || "No description"}</p>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    {incident.endpoints.slice(0, 4).map((endpoint) => (
                      <span key={endpoint.endpoint_id} className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background/50 px-1.5 py-0.5"><MethodBadge method={endpoint.method} className="min-w-0 px-1 py-0" /><span className="mono text-[11px] text-muted">{endpoint.path}</span></span>
                    ))}
                    {incident.endpoint_count > 4 && <span className="text-[11px] text-muted">+{incident.endpoint_count - 4} more</span>}
                  </div>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1 text-right text-[11px] text-muted">
                  <span className="inline-flex items-center gap-1 font-medium text-foreground">{formatDuration(incident.duration_seconds)} <ArrowRight size={12} className="text-muted transition-transform group-hover:translate-x-0.5" /></span>
                  <span>Started {timeAgo(incident.started_at)}</span>
                  <span>{formatDateTime(incident.started_at)}</span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
