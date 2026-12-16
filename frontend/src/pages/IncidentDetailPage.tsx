import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, BellOff, Check, CheckCircle2, Clock, Copy, MessageSquarePlus, VolumeX } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from "recharts";
import { api, errorMessage } from "../lib/api";
import { formatDateTime, formatDuration, formatMs, formatShortDate, formatTime, statusLabel, timeAgo } from "../lib/format";
import type { IncidentDetail, MetricPoint } from "../lib/types";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, MethodBadge, SeverityBadge, Skeleton, StatusBadge, Textarea } from "../components/ui";

interface IncidentMetrics {
  series: MetricPoint[];
  resolution: string;
}

const EVENT_TONES: Record<string, string> = {
  detected: "bg-danger",
  degraded: "bg-warning",
  escalated: "bg-danger",
  acknowledged: "bg-info",
  recovered: "bg-success",
  resolved: "bg-success",
  note: "bg-primary",
  muted: "bg-neutral",
  failure: "bg-danger",
  grouped: "bg-primary",
  group_updated: "bg-primary",
};

export function IncidentDetailPage() {
  const { incidentId } = useParams<{ incidentId: string }>();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [action, setAction] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [copied, setCopied] = useState(false);

  const incidentQuery = useQuery({
    queryKey: ["incident", incidentId],
    queryFn: () => api<IncidentDetail>(`/incidents/${incidentId}`),
    enabled: Boolean(incidentId),
  });
  const incident = incidentQuery.data;
  const metricsRange = incident ? `range=custom&start=${encodeURIComponent(incident.window.start)}&end=${encodeURIComponent(incident.window.end)}` : "";

  const metricsQuery = useQuery({
    queryKey: ["incident-metrics", incidentId, incident?.window.start, incident?.window.end],
    queryFn: () => api<IncidentMetrics>(`/projects/${incident!.project_id}/metrics/timeseries?${metricsRange}`),
    enabled: Boolean(incident),
  });

  async function refresh() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["incident", incidentId] }),
      queryClient.invalidateQueries({ queryKey: ["incidents"] }),
      queryClient.invalidateQueries({ queryKey: ["overview"] }),
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
    ]);
  }

  async function act(kind: "acknowledge" | "resolve" | "mute", body?: Record<string, unknown>) {
    if (!incidentId) return;
    setAction(kind);
    try {
      await api(`/incidents/${incidentId}/${kind}`, { method: "POST", body: body ?? {} });
      toast.success(kind === "acknowledge" ? "Incident acknowledged" : kind === "resolve" ? "Incident resolved" : "Alerts muted");
      await refresh();
    } catch (err) {
      toast.error(`Could not ${kind} incident`, errorMessage(err));
    } finally {
      setAction(null);
    }
  }

  async function addNote(event: FormEvent) {
    event.preventDefault();
    if (!incidentId || !note.trim()) return;
    setAction("note");
    try {
      await api(`/incidents/${incidentId}/notes`, { method: "POST", body: { body: note.trim() } });
      setNote("");
      toast.success("Note added");
      await refresh();
    } catch (err) {
      toast.error("Could not add note", errorMessage(err));
    } finally {
      setAction(null);
    }
  }

  async function copyShareLink() {
    const url = `${window.location.origin}/incidents/${incidentId}`;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.info("Share link", url);
    }
  }

  if (incidentQuery.isLoading) {
    return <div className="space-y-4"><Skeleton className="h-8 w-40" /><Skeleton className="h-28 w-full" /><Skeleton className="h-64 w-full" /></div>;
  }
  if (incidentQuery.isError || !incident) {
    return <ErrorState message={incidentQuery.isError ? errorMessage(incidentQuery.error) : "Incident not found"} onRetry={() => void incidentQuery.refetch()} />;
  }
  const series = metricsQuery.data?.series ?? [];
  const isResolved = incident.status === "resolved";

  return (
    <div>
      <Link to="/incidents" className="mb-3 inline-flex items-center gap-1.5 text-xs text-muted hover:text-foreground"><ArrowLeft size={13} /> Back to incidents</Link>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={incident.status} />
            <SeverityBadge severity={incident.severity} />
            {incident.is_group && <Badge tone="primary">Grouped service incident</Badge>}
            {incident.is_muted && <Badge tone="neutral"><VolumeX size={11} /> Muted</Badge>}
          </div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{incident.title}</h1>
          <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-muted">{incident.description || "No description recorded."}</p>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
            <span className="inline-flex items-center gap-1.5"><Clock size={12} /> Started {formatDateTime(incident.started_at)}</span>
            <span>Duration {formatDuration(incident.duration_seconds)}</span>
            {incident.resolved_at && <span>Resolved {formatDateTime(incident.resolved_at)}</span>}
            {incident.muted_until && <span>Muted until {formatDateTime(incident.muted_until)}</span>}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => void copyShareLink()}>{copied ? <Check size={13} className="text-success" /> : <Copy size={13} />}{copied ? "Copied" : "Share link"}</Button>
          {!isResolved && (
            <>
              <Button size="sm" variant="secondary" disabled={incident.status === "acknowledged"} loading={action === "acknowledge"} onClick={() => void act("acknowledge")}><CheckCircle2 size={13} /> Acknowledge</Button>
              <Button size="sm" variant="secondary" loading={action === "mute"} onClick={() => void act("mute", { minutes: 60 })}><BellOff size={13} /> Mute 1h</Button>
              <Button size="sm" variant="primary" loading={action === "resolve"} onClick={() => void act("resolve")}><Check size={13} /> Resolve</Button>
            </>
          )}
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4 xl:col-span-2">
          <Card>
            <CardHeader title="Latency during the incident window" description={`${formatDateTime(incident.window.start)} → ${formatDateTime(incident.window.end)} · ${metricsQuery.data?.resolution ?? "auto"} buckets`} />
            <div className="h-[280px] px-3 pb-4">
              {metricsQuery.isLoading ? <Skeleton className="h-full w-full" /> : series.length === 0 ? <EmptyState title="No latency samples in the incident window" description="The window may be shorter than a rollup bucket, or no checks completed while the incident was open." /> : (
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={series} margin={{ top: 8, right: 12, left: -14, bottom: 0 }}>
                    <defs><linearGradient id="incidentFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#ef4444" stopOpacity={0.25} /><stop offset="100%" stopColor="#ef4444" stopOpacity={0.02} /></linearGradient></defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                    <XAxis dataKey="timestamp" tickFormatter={(value: string) => (new Date(incident.window.end).getTime() - new Date(incident.window.start).getTime() > 172800000 ? formatShortDate(value) : formatTime(value))} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} minTickGap={28} />
                    <YAxis tickFormatter={(value: number) => `${value}ms`} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} width={58} />
                    <ChartTooltip contentStyle={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 10, fontSize: 12 }} labelFormatter={(value) => formatDateTime(String(value))} formatter={(value) => formatMs(Number(value))} />
                    <Area type="monotone" dataKey="p95_ms" name="p95 latency" stroke="#ef4444" strokeWidth={2} fill="url(#incidentFill)" isAnimationActive={false} />
                    <Area type="monotone" dataKey="avg_ms" name="avg latency" stroke="var(--primary)" strokeWidth={1.4} fill="transparent" isAnimationActive={false} />
                  </AreaChart>
                </ResponsiveContainer>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader title="Timeline" description="Detection, notification, acknowledgement, recovery, and notes." />
            <ol className="space-y-0 px-5 pb-5">
              {incident.events.map((event, index) => (
                <li key={event.id} className="relative flex gap-3 pb-5 last:pb-0">
                  {index < incident.events.length - 1 && <span className="absolute left-[5px] top-3 h-full w-px bg-border" aria-hidden="true" />}
                  <span className={`relative mt-1.5 h-[11px] w-[11px] shrink-0 rounded-full ring-4 ring-surface ${EVENT_TONES[event.event_type] || "bg-muted"}`} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold capitalize text-foreground">{event.event_type.replace(/_/g, " ")}</span>
                      <span className="text-[11px] text-muted">{formatDateTime(event.at)} · {timeAgo(event.at)}</span>
                      {event.actor_name && <Badge tone="neutral">{event.actor_name}</Badge>}
                    </div>
                    <p className="mt-1 text-[13px] leading-relaxed text-muted">{event.message}</p>
                  </div>
                </li>
              ))}
            </ol>
          </Card>

          <Card>
            <CardHeader title="Notes" description="Share context with your team while investigating." />
            <div className="space-y-3 px-5 pb-5">
              {incident.notes.length === 0 ? <p className="rounded-lg border border-dashed border-border px-3 py-4 text-xs text-muted">No notes yet. Add investigation context, links, or mitigation steps below.</p> : incident.notes.map((item) => (
                <div key={item.id} className="rounded-xl border border-border bg-background/40 p-3">
                  <div className="flex items-center justify-between gap-2 text-[11px] text-muted"><span className="font-medium text-foreground">{item.author_name}</span><span>{formatDateTime(item.created_at)}</span></div>
                  <p className="mt-1.5 whitespace-pre-wrap text-[13px] leading-relaxed text-foreground">{item.body}</p>
                </div>
              ))}
              <form onSubmit={addNote} className="space-y-2.5 border-t border-border pt-3">
                <Field label="Add a note"><Textarea rows={3} value={note} onChange={(event) => setNote(event.target.value)} placeholder="What did you find? What are you trying next?" /></Field>
                <div className="flex justify-end"><Button type="submit" variant="primary" size="sm" loading={action === "note"} disabled={!note.trim()}><MessageSquarePlus size={13} /> Add note</Button></div>
              </form>
            </div>
          </Card>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader title="Affected endpoints" description={`${incident.endpoint_count} endpoint${incident.endpoint_count === 1 ? "" : "s"} linked to this incident.`} />
            <ul className="divide-y divide-border border-t border-border">
              {incident.endpoints.map((endpoint) => (
                <li key={endpoint.endpoint_id} className="px-5 py-3">
                  <Link to={`/endpoints/${endpoint.endpoint_id}`} className="group flex items-center gap-2">
                    <MethodBadge method={endpoint.method} />
                    <span className="mono min-w-0 flex-1 truncate text-xs text-foreground group-hover:text-primary">{endpoint.path}</span>
                    <Badge tone={endpoint.recovered_at ? "success" : "danger"}>{endpoint.recovered_at ? "Recovered" : "Failing"}</Badge>
                  </Link>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-muted">
                    <span>First failure {formatDateTime(endpoint.first_failure_at)}</span>
                    {endpoint.error_types.length > 0 && endpoint.error_types.map((type) => <Badge key={type} tone="warning">{type}</Badge>)}
                  </div>
                </li>
              ))}
            </ul>
          </Card>
          <Card className="p-4">
            <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">Incident actions</p>
            <dl className="space-y-2.5 text-xs">
              <div className="flex justify-between gap-3"><dt className="text-muted">Status</dt><dd className="font-medium text-foreground">{statusLabel(incident.status)}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-muted">Acknowledged</dt><dd className="font-medium text-foreground">{incident.acknowledged_at ? formatDateTime(incident.acknowledged_at) : "Not yet"}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-muted">Resolved</dt><dd className="font-medium text-foreground">{incident.resolved_at ? formatDateTime(incident.resolved_at) : "Open"}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-muted">Duration</dt><dd className="font-medium tabular text-foreground">{formatDuration(incident.duration_seconds)}</dd></div>
            </dl>
          </Card>
          {incident.is_group && (
            <Card className="border-primary/25 bg-primary/5 p-4 text-xs leading-relaxed text-muted"><span className="mb-1 flex items-center gap-1.5 font-semibold text-foreground"><AlertTriangle size={13} className="text-primary" /> Grouped incident</span>Simultaneous failures across one service are grouped to prevent alert storms. Individual endpoint incidents remain linked to this parent.</Card>
          )}
        </div>
      </div>
    </div>
  );
}
