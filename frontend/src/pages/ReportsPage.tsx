import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, FileText, Mail, RefreshCw, ShieldCheck, TriangleAlert } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { formatMs, formatNumber, formatPercent } from "../lib/format";
import type { MetricPoint, MetricSummary } from "../lib/types";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, Input, MethodBadge, PageHeader, Select, Skeleton, Switch } from "../components/ui";

interface ReportRow {
  endpoint_id: string;
  method: string;
  path: string;
  service_name: string | null;
  count: number;
  uptime_percent: number | null;
  avg_ms: number;
  p95_ms: number;
  p99_ms: number;
  error_rate: number;
  apdex: number;
  no_data: boolean;
  sla_met: boolean | null;
}

interface ReportResponse {
  generated_at: string;
  product_name: string;
  project: { id: string; name: string };
  range: { start: string; end: string; resolution: string };
  sla_target: number;
  summary: MetricSummary;
  series: MetricPoint[];
  rows: ReportRow[];
}

interface ReportSchedule {
  id: string | null;
  frequency: "daily" | "weekly" | "monthly";
  recipients: string[];
  is_enabled: boolean;
  last_sent_at: string | null;
}

export function ReportsPage() {
  const { project } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [period, setPeriod] = useState("30d");
  const [schedule, setSchedule] = useState<ReportSchedule>({ id: null, frequency: "weekly", recipients: [], is_enabled: false, last_sent_at: null });
  const [recipientsText, setRecipientsText] = useState("");
  const [savingSchedule, setSavingSchedule] = useState(false);

  const reportQuery = useQuery({ queryKey: ["report", project?.id, period], queryFn: () => api<ReportResponse>(`/projects/${project!.id}/reports/summary?range=${period}`), enabled: Boolean(project) });
  const scheduleQuery = useQuery({ queryKey: ["report-schedule", project?.id], queryFn: () => api<ReportSchedule>(`/projects/${project!.id}/report-schedule`), enabled: Boolean(project) });

  useEffect(() => {
    if (!scheduleQuery.data) return;
    setSchedule(scheduleQuery.data);
    setRecipientsText(scheduleQuery.data.recipients.join(", "));
  }, [scheduleQuery.data]);

  async function saveSchedule(event: FormEvent) {
    event.preventDefault();
    if (!project) return;
    setSavingSchedule(true);
    try {
      const saved = await api<ReportSchedule>(`/projects/${project.id}/report-schedule`, {
        method: "PUT",
        body: { frequency: schedule.frequency, recipients: recipientsText.split(",").map((item) => item.trim()).filter(Boolean), is_enabled: schedule.is_enabled },
      });
      setSchedule(saved);
      await queryClient.invalidateQueries({ queryKey: ["report-schedule", project.id] });
      toast.success("Report schedule saved");
    } catch (err) {
      toast.error("Could not save report schedule", errorMessage(err));
    } finally {
      setSavingSchedule(false);
    }
  }

  if (!project) return null;
  const report = reportQuery.data;
  const breaches = report?.rows.filter((row) => row.sla_met === false).length ?? 0;

  return (
    <div>
      <PageHeader
        title="Reports"
        description="Uptime, performance, SLA compliance, and exportable reports for stakeholders."
        actions={
          <>
            <Select aria-label="Report period" value={period} onChange={(event) => setPeriod(event.target.value)} className="h-8 w-auto bg-surface text-xs"><option value="7d">Last 7 days</option><option value="30d">Last 30 days</option></Select>
            <Button size="sm" variant="secondary" loading={reportQuery.isFetching} onClick={() => void reportQuery.refetch()}><RefreshCw size={13} /> Refresh</Button>
          </>
        }
      />

      {reportQuery.isLoading ? (
        <div className="space-y-4"><div className="grid gap-3 sm:grid-cols-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-24" />)}</div><Skeleton className="h-64 w-full" /></div>
      ) : reportQuery.isError || !report ? (
        <ErrorState message={errorMessage(reportQuery.error)} onRetry={() => void reportQuery.refetch()} />
      ) : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {[
              { label: "Overall uptime", value: formatPercent(report.summary.uptime_percent), sub: `${formatNumber(report.summary.count)} requests` },
              { label: "Avg / p95 latency", value: `${formatMs(report.summary.avg_ms)} / ${formatMs(report.summary.p95_ms)}`, sub: `Apdex ${report.summary.apdex}` },
              { label: "Error rate", value: formatPercent(report.summary.error_rate, 3), sub: `${report.summary.error_count} failed checks` },
              { label: "SLA compliance", value: `${report.rows.filter((r) => r.sla_met).length}/${report.rows.filter((r) => !r.no_data).length}`, sub: `${breaches} breach${breaches === 1 ? "" : "es"} vs ${report.sla_target}% target` },
            ].map((card) => (
              <Card key={card.label} className="p-4"><p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted">{card.label}</p><p className="mt-1.5 text-xl font-semibold tabular tracking-tight">{card.value}</p><p className="mt-1 text-[11px] text-muted">{card.sub}</p></Card>
            ))}
          </div>

          {breaches > 0 && (
            <div className="flex items-start gap-2.5 rounded-xl border border-danger/25 bg-danger/10 px-4 py-3 text-xs text-danger"><TriangleAlert size={15} className="mt-0.5 shrink-0" /><span><strong>{breaches} endpoint{breaches === 1 ? "" : "s"}</strong> fell below the {report.sla_target}% SLA target during this period. Review the rows marked “Breach” below.</span></div>
          )}

          <Card className="overflow-hidden">
            <CardHeader
              title="Endpoint SLA and performance"
              description={`${report.range.start.slice(0, 10)} → ${report.range.end.slice(0, 10)} · ${report.range.resolution} rollups · SLA target ${report.sla_target}% · generated ${report.generated_at}`}
              action={
                <div className="flex flex-wrap gap-2">
                  <a href={`/api/v1/projects/${project.id}/reports/export.csv?range=${period}`} className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-elevated px-2.5 text-xs font-medium hover:border-border-strong"><Download size={13} /> CSV</a>
                  <a href={`/api/v1/projects/${project.id}/reports/export.pdf?range=${period}`} className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-elevated px-2.5 text-xs font-medium hover:border-border-strong"><FileText size={13} /> PDF</a>
                </div>
              }
            />
            {report.rows.length === 0 ? <EmptyState icon={<FileText size={18} />} title="No endpoints to report" description="Add endpoints and let checks run to build SLA reporting." /> : (
              <div className="overflow-x-auto border-t border-border">
                <table className="w-full min-w-[900px] text-left text-xs">
                  <thead className="border-b border-border bg-elevated/50 text-[11px] uppercase tracking-wider text-muted">
                    <tr><th className="px-4 py-2.5 font-medium">Endpoint</th><th className="px-4 py-2.5 font-medium">Requests</th><th className="px-4 py-2.5 font-medium">Uptime</th><th className="px-4 py-2.5 font-medium">Avg</th><th className="px-4 py-2.5 font-medium">p95</th><th className="px-4 py-2.5 font-medium">Error rate</th><th className="px-4 py-2.5 font-medium">Apdex</th><th className="px-4 py-2.5 font-medium">SLA</th></tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {report.rows.map((row) => (
                      <tr key={row.endpoint_id} className="hover:bg-elevated/30">
                        <td className="max-w-[340px] px-4 py-2.5"><Link to={`/endpoints/${row.endpoint_id}`} className="flex items-center gap-2"><MethodBadge method={row.method} /><span className="mono truncate text-foreground hover:text-primary">{row.path}</span></Link></td>
                        <td className="px-4 py-2.5 tabular text-muted">{formatNumber(row.count)}</td>
                        <td className="px-4 py-2.5 tabular font-medium">{row.no_data ? <span className="text-muted">No data</span> : formatPercent(row.uptime_percent)}</td>
                        <td className="px-4 py-2.5 tabular">{row.no_data ? "—" : formatMs(row.avg_ms)}</td>
                        <td className="px-4 py-2.5 tabular">{row.no_data ? "—" : formatMs(row.p95_ms)}</td>
                        <td className="px-4 py-2.5 tabular">{row.no_data ? "—" : formatPercent(row.error_rate, 2)}</td>
                        <td className="px-4 py-2.5 tabular">{row.no_data ? "—" : row.apdex.toFixed(3)}</td>
                        <td className="px-4 py-2.5">{row.sla_met === null ? <Badge tone="neutral">No data</Badge> : row.sla_met ? <Badge tone="success"><CheckCircle2 size={11} /> Pass</Badge> : <Badge tone="danger"><TriangleAlert size={11} /> Breach</Badge>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Card className="max-w-3xl">
            <CardHeader title={<span className="inline-flex items-center gap-2"><Mail size={14} className="text-primary" /> Scheduled email report</span>} description="Choose how often the digest should be emailed. Digests are sent through the first enabled email channel in Alerts, using the recipients below; the first one sends after one full period." />
            <form onSubmit={saveSchedule} className="space-y-4 px-5 pb-5">
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Frequency"><Select value={schedule.frequency} onChange={(event) => setSchedule({ ...schedule, frequency: event.target.value as ReportSchedule["frequency"] })}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></Select></Field>
                <Field label="Recipients" hint="Comma-separated email addresses"><Input value={recipientsText} onChange={(event) => setRecipientsText(event.target.value)} placeholder="cto@example.com, ops@example.com" /></Field>
              </div>
              <label className="flex items-center gap-3 text-sm"><Switch checked={schedule.is_enabled} onCheckedChange={(checked) => setSchedule({ ...schedule, is_enabled: checked })} label="Enable scheduled report" /> Enable scheduled report</label>
              <div className="flex items-center justify-between gap-3 border-t border-border pt-4">
                <p className="flex items-center gap-1.5 text-[11px] text-muted"><ShieldCheck size={13} /> Sent via your enabled SMTP email channel after each period.</p>
                <Button type="submit" variant="primary" size="sm" loading={savingSchedule}>Save schedule</Button>
              </div>
            </form>
          </Card>
        </div>
      )}
    </div>
  );
}
