import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Pencil, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { formatDateTime } from "../lib/format";
import type { Endpoint, MaintenanceWindow } from "../lib/types";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, Dialog, DialogContent, EmptyState, ErrorState, Field, Input, MethodBadge, PageHeader, Select, Skeleton, Switch } from "../components/ui";

function toLocalInput(iso: string): string {
  const date = new Date(iso);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function defaultStart(): string {
  return toLocalInput(new Date(Date.now() + 30 * 60_000).toISOString());
}

function defaultEnd(): string {
  return toLocalInput(new Date(Date.now() + 90 * 60_000).toISOString());
}

interface WindowForm {
  name: string;
  starts_at: string;
  ends_at: string;
  recurrence: string;
  timezone: string;
  scope_type: string;
  scope_id: string;
  suppress_alerts: boolean;
}

const EMPTY_FORM: WindowForm = { name: "", starts_at: defaultStart(), ends_at: defaultEnd(), recurrence: "none", timezone: "UTC", scope_type: "project", scope_id: "", suppress_alerts: true };

export function MaintenancePage() {
  const { project } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<MaintenanceWindow | null>(null);
  const [form, setForm] = useState<WindowForm>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);

  const windowsQuery = useQuery({ queryKey: ["maintenance", project?.id], queryFn: () => api<{ items: MaintenanceWindow[] }>(`/projects/${project!.id}/maintenance`), enabled: Boolean(project) });
  const endpointsQuery = useQuery({ queryKey: ["endpoints", project?.id, "all"], queryFn: () => api<{ items: Endpoint[] }>(`/projects/${project!.id}/endpoints?page_size=500`), enabled: Boolean(project) });
  const endpoints = endpointsQuery.data?.items ?? [];
  const services = Array.from(new Map(endpoints.map((e) => [e.service_id, e.service_name || "Service"])).entries());
  const groups = Array.from(new Map(endpoints.filter((e) => e.group_id).map((e) => [e.group_id as string, `${e.group_name || "group"} (${e.service_name || "service"})`])).entries());

  function openCreate() {
    setEditing(null);
    setForm({ ...EMPTY_FORM, starts_at: defaultStart(), ends_at: defaultEnd() });
    setDialogOpen(true);
  }

  function openEdit(window: MaintenanceWindow) {
    setEditing(window);
    setForm({ name: window.name, starts_at: toLocalInput(window.starts_at), ends_at: toLocalInput(window.ends_at), recurrence: window.recurrence, timezone: window.timezone, scope_type: window.scope_type, scope_id: window.scope_id || "", suppress_alerts: window.suppress_alerts });
    setDialogOpen(true);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!project) return;
    const start = new Date(form.starts_at);
    const end = new Date(form.ends_at);
    if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end <= start) {
      toast.error("Invalid window", "End time must be after the start time.");
      return;
    }
    if (form.scope_type !== "project" && !form.scope_id) {
      toast.error("Choose a scope target");
      return;
    }
    setSaving(true);
    try {
      const body = { name: form.name.trim(), starts_at: start.toISOString(), ends_at: end.toISOString(), recurrence: form.recurrence, timezone: form.timezone.trim() || "UTC", scope_type: form.scope_type, scope_id: form.scope_type === "project" ? null : form.scope_id, suppress_alerts: form.suppress_alerts };
      if (editing) await api(`/maintenance/${editing.id}`, { method: "PATCH", body });
      else await api(`/projects/${project.id}/maintenance`, { method: "POST", body });
      toast.success(editing ? "Maintenance window updated" : "Maintenance window scheduled");
      setDialogOpen(false);
      await queryClient.invalidateQueries({ queryKey: ["maintenance", project.id] });
    } catch (err) {
      toast.error("Could not save maintenance window", errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function remove(item: MaintenanceWindow) {
    if (!window.confirm(`Delete maintenance window “${item.name}”?`)) return;
    try {
      await api(`/maintenance/${item.id}`, { method: "DELETE" });
      toast.success("Maintenance window deleted");
      await queryClient.invalidateQueries({ queryKey: ["maintenance", project?.id] });
    } catch (err) {
      toast.error("Could not delete window", errorMessage(err));
    }
  }

  if (!project) return null;
  const windows = windowsQuery.data?.items ?? [];
  const scopeOptions: Array<[string, string]> = form.scope_type === "service" ? services : form.scope_type === "group" ? groups : form.scope_type === "endpoint" ? endpoints.map((e) => [e.id, `${e.method} ${e.path}`]) : [];

  return (
    <div>
      <PageHeader
        title="Maintenance"
        description="Scheduled windows suppress alerts and exclude checks from uptime and incident state while you deploy or migrate."
        actions={<Button size="sm" variant="primary" onClick={openCreate}><Plus size={14} /> Schedule window</Button>}
      />
      {windowsQuery.isLoading ? (
        <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-28" />)}</div>
      ) : windowsQuery.isError ? (
        <ErrorState message={errorMessage(windowsQuery.error)} onRetry={() => void windowsQuery.refetch()} />
      ) : windows.length === 0 ? (
        <Card><EmptyState icon={<CalendarClock size={18} />} title="No maintenance windows scheduled" description="Schedule a window before your next deploy. Affected endpoints are previewed before you save." action={<Button variant="primary" onClick={openCreate}><Plus size={14} /> Schedule window</Button>} /></Card>
      ) : (
        <div className="space-y-3">
          {windows.map((window) => (
            <Card key={window.id} className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-semibold text-foreground">{window.name}</p>
                    {window.is_active && <Badge tone="warning">Active now</Badge>}
                    <Badge tone={window.suppress_alerts ? "info" : "neutral"}>{window.suppress_alerts ? "Alerts suppressed" : "Alerts still delivered"}</Badge>
                    <Badge tone="neutral">Repeats {window.recurrence}</Badge>
                    <Badge tone="neutral">{window.scope_type} scope</Badge>
                  </div>
                  <p className="mt-1.5 text-xs text-muted">{formatDateTime(window.starts_at)} → {formatDateTime(window.ends_at)} · {window.timezone} · {window.affected_count} endpoint{window.affected_count === 1 ? "" : "s"} affected</p>
                </div>
                <div className="flex items-center gap-1.5">
                  <Button size="sm" variant="ghost" onClick={() => openEdit(window)}><Pencil size={13} /> Edit</Button>
                  <Button size="sm" variant="ghost" onClick={() => void remove(window)}><Trash2 size={13} className="text-danger" /> Delete</Button>
                </div>
              </div>
              {window.affected_endpoints.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-1.5 border-t border-border pt-3">
                  {window.affected_endpoints.slice(0, 8).map((endpoint) => (
                    <span key={endpoint.id} className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background/50 px-1.5 py-0.5"><MethodBadge method={endpoint.method} className="min-w-0 px-1 py-0" /><span className="mono text-[11px] text-muted">{endpoint.path}</span></span>
                  ))}
                  {window.affected_count > 8 && <span className="self-center text-[11px] text-muted">+{window.affected_count - 8} more</span>}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent title={editing ? "Edit maintenance window" : "Schedule maintenance window"} description="Checks still run and appear in request history, but are flagged as maintenance and excluded from uptime, incidents, and alerts.">
          <form onSubmit={save} className="space-y-4">
            <Field label="Window name"><Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} placeholder="Release 2.4 deploy" required /></Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Starts (local time)"><Input type="datetime-local" value={form.starts_at} onChange={(event) => setForm({ ...form, starts_at: event.target.value })} required /></Field>
              <Field label="Ends (local time)"><Input type="datetime-local" value={form.ends_at} onChange={(event) => setForm({ ...form, ends_at: event.target.value })} required /></Field>
              <Field label="Recurrence"><Select value={form.recurrence} onChange={(event) => setForm({ ...form, recurrence: event.target.value })}><option value="none">One-off window</option><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></Select></Field>
              <Field label="Timezone" hint="IANA timezone (recurrence is calculated from the stored UTC times)"><Input value={form.timezone} onChange={(event) => setForm({ ...form, timezone: event.target.value })} placeholder="UTC" /></Field>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Scope"><Select value={form.scope_type} onChange={(event) => setForm({ ...form, scope_type: event.target.value, scope_id: "" })}><option value="project">Whole project</option><option value="service">One service</option><option value="group">One group</option><option value="endpoint">One endpoint</option></Select></Field>
              {form.scope_type !== "project" && <Field label="Scope target"><Select value={form.scope_id} onChange={(event) => setForm({ ...form, scope_id: event.target.value })} required><option value="">Choose {form.scope_type}…</option>{scopeOptions.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Select></Field>}
            </div>
            <label className="flex items-center gap-3 text-sm"><Switch checked={form.suppress_alerts} onCheckedChange={(checked) => setForm({ ...form, suppress_alerts: checked })} label="Suppress alerts" /> Suppress alerts during this window</label>
            <div className="flex justify-end gap-2 border-t border-border pt-4"><Button onClick={() => setDialogOpen(false)}>Cancel</Button><Button type="submit" variant="primary" loading={saving}>{editing ? "Save window" : "Schedule window"}</Button></div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
