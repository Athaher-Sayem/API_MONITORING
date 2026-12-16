import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, CheckCircle2, Clock, Mail, Pencil, Plus, RefreshCw, Send, Trash2, Webhook } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { formatDateTime, timeAgo } from "../lib/format";
import type { AlertChannel, AlertDelivery, AlertRule, Endpoint, Hygiene } from "../lib/types";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, Dialog, DialogContent, EmptyState, ErrorState, Field, Input, PageHeader, Select, Skeleton, Switch, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "../components/ui";

const RULE_TYPES = [
  { value: "down", label: "Endpoint is down" },
  { value: "recovered", label: "Endpoint recovered" },
  { value: "latency", label: "Latency above threshold" },
  { value: "error_rate", label: "Error rate above threshold" },
  { value: "status_5xx_spike", label: "5xx spike" },
  { value: "ssl_expiring", label: "TLS certificate expiring" },
  { value: "sdk_no_data", label: "No SDK data received" },
];

const RULE_TYPE_LABEL: Record<string, string> = Object.fromEntries(RULE_TYPES.map((item) => [item.value, item.label]));
const SEVERITY_TONE: Record<string, string> = { critical: "danger", warning: "warning", info: "info" };
const DELIVERY_TONE: Record<string, string> = { sent: "success", pending: "warning", retrying: "warning", failed: "danger" };

interface RuleForm {
  name: string;
  rule_type: string;
  severity: "info" | "warning" | "critical";
  scope_type: "project" | "service" | "group" | "endpoint";
  scope_id: string;
  channel_ids: string[];
  consecutive_failures: number;
  consecutive_successes: number;
  threshold_ms: number;
  threshold_percent: number;
  threshold_count: number;
  window_minutes: number;
  days_before: number;
  cooldown_minutes: number;
  escalate_after_minutes: number;
}

const DEFAULT_RULE: RuleForm = {
  name: "Endpoint is down",
  rule_type: "down",
  severity: "critical",
  scope_type: "project",
  scope_id: "",
  channel_ids: [],
  consecutive_failures: 2,
  consecutive_successes: 2,
  threshold_ms: 1000,
  threshold_percent: 10,
  threshold_count: 3,
  window_minutes: 15,
  days_before: 30,
  cooldown_minutes: 15,
  escalate_after_minutes: 0,
};

interface ChannelForm {
  name: string;
  channel_type: "email" | "webhook";
  host: string;
  port: string;
  username: string;
  password: string;
  tls_mode: string;
  from_address: string;
  to_addresses: string;
  url: string;
  method: string;
  headers: string;
  hmac_secret: string;
  payload_template: string;
  max_attempts: string;
  backoff_seconds: string;
  timeout_s: string;
}

const DEFAULT_CHANNEL: ChannelForm = {
  name: "",
  channel_type: "webhook",
  host: "",
  port: "587",
  username: "",
  password: "",
  tls_mode: "starttls",
  from_address: "",
  to_addresses: "",
  url: "",
  method: "POST",
  headers: "",
  hmac_secret: "",
  payload_template: "",
  max_attempts: "3",
  backoff_seconds: "30",
  timeout_s: "10",
};

function ruleToForm(rule: AlertRule): RuleForm {
  const p = rule.params || {};
  return {
    ...DEFAULT_RULE,
    name: rule.name,
    rule_type: rule.rule_type,
    severity: rule.severity,
    scope_type: rule.scope_type,
    scope_id: rule.scope_id || "",
    channel_ids: rule.channel_ids || [],
    consecutive_failures: Number(p.consecutive_failures ?? p.failure_threshold ?? 2),
    consecutive_successes: Number(p.consecutive_successes ?? p.recovery_threshold ?? 2),
    threshold_ms: Number(p.threshold_ms ?? 1000),
    threshold_percent: Number(p.threshold_percent ?? 10),
    threshold_count: Number(p.threshold_count ?? 3),
    window_minutes: Number(p.window_minutes ?? 15),
    days_before: Number(p.days_before ?? 30),
    cooldown_minutes: Number(p.cooldown_minutes ?? 15),
    escalate_after_minutes: Number(p.escalate_after_minutes ?? 0),
  };
}

function channelToForm(channel: AlertChannel): ChannelForm {
  const c = channel.config || {};
  return {
    ...DEFAULT_CHANNEL,
    name: channel.name,
    channel_type: channel.channel_type,
    host: String(c.host || ""),
    port: String(c.port || 587),
    username: String(c.username || ""),
    tls_mode: String(c.tls_mode || "starttls"),
    from_address: String(c.from_address || ""),
    to_addresses: Array.isArray(c.to_addresses) ? c.to_addresses.join(", ") : "",
    url: String(c.url || ""),
    method: String(c.method || "POST"),
    payload_template: c.payload_template ? String(c.payload_template) : "",
    max_attempts: String(c.max_attempts ?? 3),
    backoff_seconds: String(c.backoff_seconds ?? 30),
    timeout_s: String(c.timeout_s ?? 10),
  };
}

export function AlertsPage() {
  const { project } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState("rules");
  const [ruleOpen, setRuleOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<AlertRule | null>(null);
  const [ruleForm, setRuleForm] = useState<RuleForm>(DEFAULT_RULE);
  const [ruleSaving, setRuleSaving] = useState(false);
  const [channelOpen, setChannelOpen] = useState(false);
  const [editingChannel, setEditingChannel] = useState<AlertChannel | null>(null);
  const [channelForm, setChannelForm] = useState<ChannelForm>(DEFAULT_CHANNEL);
  const [channelSaving, setChannelSaving] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, { success: boolean; message: string }>>({});
  const [historyStatus, setHistoryStatus] = useState("");
  const [hygiene, setHygiene] = useState<Hygiene | null>(null);
  const [savingHygiene, setSavingHygiene] = useState(false);

  const rulesQuery = useQuery({ queryKey: ["alert-rules", project?.id], queryFn: () => api<{ items: AlertRule[] }>(`/projects/${project!.id}/alert-rules`), enabled: Boolean(project) });
  const channelsQuery = useQuery({ queryKey: ["alert-channels", project?.id], queryFn: () => api<{ items: AlertChannel[] }>(`/projects/${project!.id}/alert-channels`), enabled: Boolean(project) });
  const deliveriesQuery = useQuery({
    queryKey: ["alert-deliveries", project?.id, historyStatus],
    queryFn: () => api<{ items: AlertDelivery[]; total: number }>(`/projects/${project!.id}/alert-deliveries?page_size=100${historyStatus ? `&status=${historyStatus}` : ""}`),
    enabled: Boolean(project) && tab === "history",
  });
  const hygieneQuery = useQuery({ queryKey: ["alert-hygiene", project?.id], queryFn: () => api<Hygiene>(`/projects/${project!.id}/alert-hygiene`), enabled: Boolean(project) });
  const endpointsQuery = useQuery({ queryKey: ["endpoints", project?.id, "all"], queryFn: () => api<{ items: Endpoint[] }>(`/projects/${project!.id}/endpoints?page_size=500`), enabled: Boolean(project) });
  const effectiveHygiene = hygiene ?? hygieneQuery.data ?? null;
  const endpoints = endpointsQuery.data?.items ?? [];
  const services = useMemo(() => {
    const map = new Map<string, string>();
    endpoints.forEach((endpoint) => map.set(endpoint.service_id, endpoint.service_name || "Service"));
    return Array.from(map.entries());
  }, [endpoints]);
  const groups = useMemo(() => {
    const map = new Map<string, string>();
    endpoints.forEach((endpoint) => { if (endpoint.group_id) map.set(endpoint.group_id, `${endpoint.group_name || "group"} (${endpoint.service_name || "service"})`); });
    return Array.from(map.entries());
  }, [endpoints]);

  const rules = rulesQuery.data?.items ?? [];
  const channels = channelsQuery.data?.items ?? [];
  const channelName = (id: string) => channels.find((channel) => channel.id === id)?.name || "channel";

  async function refresh(keys: string[]) {
    await Promise.all(keys.map((key) => queryClient.invalidateQueries({ queryKey: [key, project?.id] })));
  }

  function openCreateRule() {
    setEditingRule(null);
    setRuleForm(DEFAULT_RULE);
    setRuleOpen(true);
  }

  function openEditRule(rule: AlertRule) {
    setEditingRule(rule);
    setRuleForm(ruleToForm(rule));
    setRuleOpen(true);
  }

  function changeRuleType(ruleType: string) {
    setRuleForm((form) => ({
      ...form,
      rule_type: ruleType,
      name: RULE_TYPE_LABEL[ruleType] || ruleType,
      severity: ruleType === "recovered" ? "info" : ruleType === "down" ? "critical" : "warning",
      window_minutes: ruleType === "status_5xx_spike" ? 5 : ruleType === "error_rate" ? 15 : form.window_minutes,
    }));
  }

  async function saveRule(event: FormEvent) {
    event.preventDefault();
    if (!project) return;
    const f = ruleForm;
    const params: Record<string, unknown> = { cooldown_minutes: f.cooldown_minutes, escalate_after_minutes: f.escalate_after_minutes };
    if (f.rule_type === "down") { params.consecutive_failures = f.consecutive_failures; params.consecutive_successes = f.consecutive_successes; }
    if (f.rule_type === "recovered") params.consecutive_successes = f.consecutive_successes;
    if (f.rule_type === "latency") params.threshold_ms = f.threshold_ms;
    if (f.rule_type === "error_rate") { params.threshold_percent = f.threshold_percent; params.window_minutes = f.window_minutes; params.min_samples = 3; }
    if (f.rule_type === "status_5xx_spike") { params.threshold_count = f.threshold_count; params.window_minutes = f.window_minutes; }
    if (f.rule_type === "ssl_expiring") params.days_before = f.days_before;
    if (f.rule_type === "sdk_no_data") params.minutes = f.window_minutes;
    if (f.scope_type !== "project" && !f.scope_id) { toast.error("Choose a scope target", "Select which service, group, or endpoint this rule applies to."); return; }
    setRuleSaving(true);
    try {
      const body = {
        name: f.name.trim(),
        rule_type: f.rule_type,
        severity: f.severity,
        scope_type: f.scope_type,
        scope_id: f.scope_type === "project" ? null : f.scope_id,
        params,
        channel_ids: f.channel_ids,
        is_enabled: editingRule ? editingRule.is_enabled : true,
      };
      if (editingRule) await api(`/alert-rules/${editingRule.id}`, { method: "PATCH", body });
      else await api(`/projects/${project.id}/alert-rules`, { method: "POST", body });
      toast.success(editingRule ? "Rule updated" : "Rule created");
      setRuleOpen(false);
      await refresh(["alert-rules"]);
    } catch (err) {
      toast.error("Could not save rule", errorMessage(err));
    } finally {
      setRuleSaving(false);
    }
  }

  async function toggleRule(rule: AlertRule, enabled: boolean) {
    try {
      await api(`/alert-rules/${rule.id}`, { method: "PATCH", body: { is_enabled: enabled } });
      await refresh(["alert-rules"]);
    } catch (err) {
      toast.error("Could not update rule", errorMessage(err));
    }
  }

  async function deleteRule(rule: AlertRule) {
    if (!window.confirm(`Delete rule “${rule.name}”? Existing delivery history is kept.`)) return;
    try {
      await api(`/alert-rules/${rule.id}`, { method: "DELETE" });
      toast.success("Rule deleted");
      await refresh(["alert-rules"]);
    } catch (err) {
      toast.error("Could not delete rule", errorMessage(err));
    }
  }

  function openCreateChannel() {
    setEditingChannel(null);
    setChannelForm(DEFAULT_CHANNEL);
    setChannelOpen(true);
  }

  function openEditChannel(channel: AlertChannel) {
    setEditingChannel(channel);
    setChannelForm(channelToForm(channel));
    setChannelOpen(true);
  }

  async function saveChannel(event: FormEvent) {
    event.preventDefault();
    if (!project) return;
    const f = channelForm;
    let config: Record<string, unknown>;
    if (f.channel_type === "email") {
      config = {
        host: f.host.trim(), port: Number(f.port) || 587, username: f.username.trim(),
        ...(f.password ? { password: f.password } : {}),
        tls_mode: f.tls_mode, from_address: f.from_address.trim(),
        to_addresses: f.to_addresses.split(",").map((item) => item.trim()).filter(Boolean),
      };
    } else {
      let headers: Record<string, string> = {};
      if (f.headers.trim()) {
        try { headers = JSON.parse(f.headers) as Record<string, string>; } catch { toast.error("Headers must be valid JSON", 'Example: {"X-Custom": "value"}'); return; }
      }
      config = {
        url: f.url.trim(), method: f.method, headers,
        ...(f.hmac_secret ? { hmac_secret: f.hmac_secret } : {}),
        payload_template: f.payload_template.trim() || null,
        max_attempts: Number(f.max_attempts) || 3, backoff_seconds: Number(f.backoff_seconds) || 30, timeout_s: Number(f.timeout_s) || 10,
      };
    }
    setChannelSaving(true);
    try {
      const body = { name: f.name.trim(), channel_type: f.channel_type, config };
      if (editingChannel) await api(`/alert-channels/${editingChannel.id}`, { method: "PATCH", body: { name: body.name, config } });
      else await api(`/projects/${project.id}/alert-channels`, { method: "POST", body });
      toast.success(editingChannel ? "Channel updated" : "Channel connected");
      setChannelOpen(false);
      await refresh(["alert-channels"]);
    } catch (err) {
      toast.error("Could not save channel", errorMessage(err));
    } finally {
      setChannelSaving(false);
    }
  }

  async function toggleChannel(channel: AlertChannel, enabled: boolean) {
    try {
      await api(`/alert-channels/${channel.id}`, { method: "PATCH", body: { is_enabled: enabled } });
      await refresh(["alert-channels"]);
    } catch (err) {
      toast.error("Could not update channel", errorMessage(err));
    }
  }

  async function disableChannel(channel: AlertChannel) {
    if (!window.confirm(`Disable “${channel.name}”? Delivery history stays intact.`)) return;
    try {
      await api(`/alert-channels/${channel.id}`, { method: "DELETE" });
      toast.success("Channel disabled");
      await refresh(["alert-channels"]);
    } catch (err) {
      toast.error("Could not disable channel", errorMessage(err));
    }
  }

  async function testChannel(channel: AlertChannel) {
    setTestingId(channel.id);
    try {
      const result = await api<{ success: boolean; response_status: number | null; error: string | null }>(`/alert-channels/${channel.id}/test`, { method: "POST" });
      const message = result.success ? `Test delivered${result.response_status ? ` (HTTP ${result.response_status})` : ""}.` : result.error || "Test delivery failed.";
      setTestResults((current) => ({ ...current, [channel.id]: { success: result.success, message } }));
      if (result.success) toast.success("Test notification sent", message); else toast.error("Test delivery failed", message);
    } catch (err) {
      const message = errorMessage(err);
      setTestResults((current) => ({ ...current, [channel.id]: { success: false, message } }));
      toast.error("Test delivery failed", message);
    } finally {
      setTestingId(null);
    }
  }

  async function retryDelivery(delivery: AlertDelivery) {
    try {
      await api(`/alert-deliveries/${delivery.id}/retry`, { method: "POST" });
      toast.success("Delivery queued for retry");
      await refresh(["alert-deliveries"]);
    } catch (err) {
      toast.error("Could not retry delivery", errorMessage(err));
    }
  }

  async function saveHygiene(event: FormEvent) {
    event.preventDefault();
    if (!project || !effectiveHygiene) return;
    setSavingHygiene(true);
    try {
      const saved = await api<Hygiene>(`/projects/${project.id}/alert-hygiene`, { method: "PUT", body: effectiveHygiene });
      setHygiene(saved);
      toast.success("Alert hygiene saved");
    } catch (err) {
      toast.error("Could not save alert hygiene", errorMessage(err));
    } finally {
      setSavingHygiene(false);
    }
  }

  if (!project) return null;
  const f = ruleForm;
  const scopeOptions = f.scope_type === "service" ? services : f.scope_type === "group" ? groups : f.scope_type === "endpoint" ? endpoints.map((e) => [e.id, `${e.method} ${e.path}`] as [string, string]) : [];

  return (
    <div>
      <PageHeader
        title="Alerts"
        description="Rules decide when to notify you; channels deliver messages with retries and signing; hygiene reduces noise."
        actions={
          tab === "rules" ? <Button size="sm" variant="primary" onClick={openCreateRule}><Plus size={14} /> New rule</Button>
            : tab === "channels" ? <Button size="sm" variant="primary" onClick={openCreateChannel}><Plus size={14} /> Connect channel</Button>
              : undefined
        }
      />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="rules">Rules</TabsTrigger>
          <TabsTrigger value="channels">Channels</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
          <TabsTrigger value="hygiene">Hygiene</TabsTrigger>
        </TabsList>

        <TabsContent value="rules" className="space-y-3">
          {rulesQuery.isLoading ? <div className="space-y-2">{Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="h-20" />)}</div> : rulesQuery.isError ? <ErrorState message={errorMessage(rulesQuery.error)} onRetry={() => void rulesQuery.refetch()} /> : rules.length === 0 ? (
            <Card><EmptyState icon={<BellRing size={18} />} title="No alert rules yet" description="Create a rule so incidents notify your team." action={<Button variant="primary" onClick={openCreateRule}><Plus size={14} /> New rule</Button>} /></Card>
          ) : (
            <div className="grid gap-3 lg:grid-cols-2">
              {rules.map((rule) => (
                <Card key={rule.id} className="p-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2"><Badge tone={SEVERITY_TONE[rule.severity]}>{rule.severity}</Badge><p className="text-sm font-semibold text-foreground">{rule.name}</p></div>
                      <p className="mt-1.5 text-xs leading-relaxed text-muted">{RULE_TYPE_LABEL[rule.rule_type] || rule.rule_type} · scope: {rule.scope_type} · delivers to {rule.channel_ids.length ? rule.channel_ids.map(channelName).join(", ") : "all enabled channels"} · cooldown {String(rule.params.cooldown_minutes ?? 15)}m</p>
                    </div>
                    <Switch checked={rule.is_enabled} onCheckedChange={(checked) => void toggleRule(rule, checked)} label={`Enable ${rule.name}`} />
                  </div>
                  <div className="mt-3 flex items-center gap-1.5 border-t border-border pt-3">
                    <Button size="sm" variant="ghost" onClick={() => openEditRule(rule)}><Pencil size={12} /> Edit</Button>
                    <Button size="sm" variant="ghost" onClick={() => void deleteRule(rule)}><Trash2 size={12} className="text-danger" /> Delete</Button>
                    <Badge tone={rule.is_enabled ? "success" : "neutral"} className="ml-auto">{rule.is_enabled ? "Enabled" : "Disabled"}</Badge>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </TabsContent>

        <TabsContent value="channels" className="space-y-3">
          {channelsQuery.isLoading ? <div className="space-y-2">{Array.from({ length: 2 }).map((_, i) => <Skeleton key={i} className="h-24" />)}</div> : channelsQuery.isError ? <ErrorState message={errorMessage(channelsQuery.error)} onRetry={() => void channelsQuery.refetch()} /> : channels.length === 0 ? (
            <Card><EmptyState icon={<Send size={18} />} title="No alert channels connected" description="Connect SMTP email or a signed webhook so rules can reach your team." action={<Button variant="primary" onClick={openCreateChannel}><Plus size={14} /> Connect channel</Button>} /></Card>
          ) : (
            <div className="grid gap-3 lg:grid-cols-2">
              {channels.map((channel) => {
                const result = testResults[channel.id];
                const config = channel.config || {};
                return (
                  <Card key={channel.id} className="p-4">
                    <div className="flex items-start gap-3">
                      <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border bg-elevated text-primary">{channel.channel_type === "email" ? <Mail size={16} /> : <Webhook size={16} />}</span>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2"><p className="text-sm font-semibold text-foreground">{channel.name}</p><Badge tone="neutral">{channel.channel_type === "email" ? "Email (SMTP)" : "Webhook"}</Badge><Badge tone={channel.is_enabled ? "success" : "neutral"}>{channel.is_enabled ? "Enabled" : "Disabled"}</Badge></div>
                        <p className="mt-1 truncate text-xs text-muted">{channel.channel_type === "email" ? `${String(config.host || "")}:${String(config.port || "")} → ${Array.isArray(config.to_addresses) ? config.to_addresses.join(", ") : ""}` : `${String(config.method || "POST")} ${String(config.url || "")}`}</p>
                        <div className="mt-1.5 flex flex-wrap gap-1.5 text-[11px] text-muted">
                          {channel.channel_type === "email" && <span>Password {config.password_configured ? "stored encrypted" : "not set"}</span>}
                          {channel.channel_type === "webhook" && <span>{config.hmac_configured ? "HMAC signing enabled" : "No HMAC secret"} · {String(config.max_attempts ?? 3)} attempts · {String(config.backoff_seconds ?? 30)}s backoff</span>}
                        </div>
                      </div>
                      <Switch checked={channel.is_enabled} onCheckedChange={(checked) => void toggleChannel(channel, checked)} label={`Enable ${channel.name}`} />
                    </div>
                    {(result || testingId === channel.id) && (
                      <div className={`mt-3 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${result?.success ? "border-success/25 bg-success/10 text-success" : result ? "border-danger/25 bg-danger/10 text-danger" : "border-border bg-background/50 text-muted"}`}>
                        {testingId === channel.id ? <RefreshCw size={13} className="mt-0.5 animate-spin" /> : result?.success ? <CheckCircle2 size={13} className="mt-0.5" /> : <Clock size={13} className="mt-0.5" />}
                        <span>{testingId === channel.id ? "Sending test notification…" : result?.message}</span>
                      </div>
                    )}
                    <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-border pt-3">
                      <Button size="sm" variant="secondary" loading={testingId === channel.id} onClick={() => void testChannel(channel)}><Send size={12} /> Test</Button>
                      <Button size="sm" variant="ghost" onClick={() => openEditChannel(channel)}><Pencil size={12} /> Edit</Button>
                      {channel.is_enabled && <Button size="sm" variant="ghost" onClick={() => void disableChannel(channel)}><Trash2 size={12} className="text-danger" /> Disable</Button>}
                    </div>
                  </Card>
                );
              })}
            </div>
          )}
        </TabsContent>

        <TabsContent value="history">
          <Card className="overflow-hidden">
            <div className="flex flex-wrap items-center gap-2 border-b border-border p-3">
              <Select aria-label="Filter deliveries by status" value={historyStatus} onChange={(event) => setHistoryStatus(event.target.value)} className="h-8 w-auto bg-background/60 text-xs"><option value="">All statuses</option><option value="pending">Pending</option><option value="retrying">Retrying</option><option value="sent">Sent</option><option value="failed">Failed</option></Select>
              <span className="text-xs text-muted">{deliveriesQuery.data?.total ?? 0} deliveries</span>
              <Button size="sm" variant="ghost" className="ml-auto" loading={deliveriesQuery.isFetching} onClick={() => void deliveriesQuery.refetch()}><RefreshCw size={13} /> Refresh</Button>
            </div>
            {deliveriesQuery.isLoading ? <div className="space-y-2 p-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-10" />)}</div> : deliveriesQuery.isError ? <ErrorState message={errorMessage(deliveriesQuery.error)} onRetry={() => void deliveriesQuery.refetch()} /> : (deliveriesQuery.data?.items.length ?? 0) === 0 ? <EmptyState icon={<Send size={18} />} title="No alerts delivered yet" description="When a rule fires, every delivery attempt and retry appears here with status and response codes." /> : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[860px] text-left text-xs">
                  <thead className="border-b border-border bg-elevated/50 text-[11px] uppercase tracking-wider text-muted"><tr><th className="px-4 py-2.5 font-medium">Created</th><th className="px-4 py-2.5 font-medium">Event</th><th className="px-4 py-2.5 font-medium">Channel</th><th className="px-4 py-2.5 font-medium">Severity</th><th className="px-4 py-2.5 font-medium">Status</th><th className="px-4 py-2.5 font-medium">Attempts</th><th className="px-4 py-2.5 font-medium">Last error</th><th className="px-4 py-2.5 font-medium" /></tr></thead>
                  <tbody className="divide-y divide-border">
                    {deliveriesQuery.data!.items.map((delivery) => (
                      <tr key={delivery.id} className="hover:bg-elevated/30">
                        <td className="whitespace-nowrap px-4 py-2.5 text-muted">{formatDateTime(delivery.created_at)}<span className="block text-[10px]">{timeAgo(delivery.created_at)}</span></td>
                        <td className="px-4 py-2.5 capitalize text-foreground">{delivery.event_type.replace(/_/g, " ")}</td>
                        <td className="px-4 py-2.5 text-muted">{delivery.channel_name || "—"}</td>
                        <td className="px-4 py-2.5"><Badge tone={SEVERITY_TONE[delivery.severity] || "neutral"}>{delivery.severity}</Badge></td>
                        <td className="px-4 py-2.5"><Badge tone={DELIVERY_TONE[delivery.status] || "neutral"}>{delivery.status}</Badge>{delivery.response_status && <span className="ml-1.5 text-[10px] text-muted">HTTP {delivery.response_status}</span>}</td>
                        <td className="px-4 py-2.5 tabular text-muted">{delivery.attempts}</td>
                        <td className="max-w-[240px] truncate px-4 py-2.5 text-danger" title={delivery.last_error || ""}>{delivery.last_error || "—"}</td>
                        <td className="px-4 py-2.5 text-right">{delivery.status !== "sent" && <Button size="sm" variant="ghost" onClick={() => void retryDelivery(delivery)}>Retry</Button>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </TabsContent>

        <TabsContent value="hygiene">
          {hygieneQuery.isLoading || !effectiveHygiene ? <Skeleton className="h-64 w-full" /> : (
            <Card className="max-w-3xl p-5">
              <form onSubmit={saveHygiene} className="space-y-5">
                <div>
                  <p className="text-sm font-semibold">Quiet hours</p>
                  <p className="mt-1 text-xs leading-relaxed text-muted">During quiet hours, info and warning notifications are suppressed. Critical alerts still go out.</p>
                </div>
                <label className="flex items-center gap-3 text-sm"><Switch checked={effectiveHygiene.quiet_hours_enabled} onCheckedChange={(checked) => setHygiene({ ...effectiveHygiene, quiet_hours_enabled: checked })} label="Quiet hours enabled" /> Enable quiet hours</label>
                <div className="grid gap-4 sm:grid-cols-3">
                  <Field label="Start (local time)"><Input type="time" value={effectiveHygiene.quiet_hours_start} onChange={(event) => setHygiene({ ...effectiveHygiene, quiet_hours_start: event.target.value })} disabled={!effectiveHygiene.quiet_hours_enabled} /></Field>
                  <Field label="End (local time)"><Input type="time" value={effectiveHygiene.quiet_hours_end} onChange={(event) => setHygiene({ ...effectiveHygiene, quiet_hours_end: event.target.value })} disabled={!effectiveHygiene.quiet_hours_enabled} /></Field>
                  <Field label="Timezone" hint="IANA timezone, e.g. UTC, Europe/London, Asia/Dhaka"><Input value={effectiveHygiene.timezone} onChange={(event) => setHygiene({ ...effectiveHygiene, timezone: event.target.value })} disabled={!effectiveHygiene.quiet_hours_enabled} /></Field>
                </div>
                <div className="grid gap-4 border-t border-border pt-4 sm:grid-cols-2">
                  <Field label="Deduplication cooldown (minutes)" hint="Repeat alerts for the same rule and endpoint are suppressed inside this window."><Input type="number" min={0} value={effectiveHygiene.cooldown_minutes} onChange={(event) => setHygiene({ ...effectiveHygiene, cooldown_minutes: Number(event.target.value) || 0 })} /></Field>
                  <Field label="Escalate if still down after (minutes)" hint="0 disables escalation. Escalation re-notifies once per channel for ongoing critical incidents."><Input type="number" min={0} value={effectiveHygiene.escalate_after_minutes} onChange={(event) => setHygiene({ ...effectiveHygiene, escalate_after_minutes: Number(event.target.value) || 0 })} /></Field>
                </div>
                <div className="flex justify-end border-t border-border pt-4"><Button type="submit" variant="primary" loading={savingHygiene}>Save hygiene settings</Button></div>
              </form>
            </Card>
          )}
        </TabsContent>
      </Tabs>

      {/* Rule builder dialog */}
      <Dialog open={ruleOpen} onOpenChange={setRuleOpen}>
        <DialogContent title={editingRule ? "Edit alert rule" : "New alert rule"} description="Build a notification rule as a sentence. Scope controls which endpoints it watches." wide>
          <form onSubmit={saveRule} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Rule name"><Input value={f.name} onChange={(event) => setRuleForm({ ...f, name: event.target.value })} required /></Field>
              <Field label="Trigger"><Select value={f.rule_type} onChange={(event) => changeRuleType(event.target.value)}>{RULE_TYPES.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}</Select></Field>
            </div>
            <div className="rounded-xl border border-border bg-background/50 p-4">
              <p className="mb-3 text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">Rule sentence</p>
              <div className="flex flex-wrap items-center gap-2 text-[13px] leading-8 text-foreground">
                <span>When</span>
                <Select aria-label="Rule scope type" value={f.scope_type} onChange={(event) => setRuleForm({ ...f, scope_type: event.target.value as RuleForm["scope_type"], scope_id: "" })} className="h-8 w-auto bg-surface text-xs"><option value="project">any endpoint</option><option value="service">a service</option><option value="group">a group</option><option value="endpoint">one endpoint</option></Select>
                {f.scope_type !== "project" && (
                  <Select aria-label="Rule scope target" value={f.scope_id} onChange={(event) => setRuleForm({ ...f, scope_id: event.target.value })} className="h-8 max-w-[220px] bg-surface text-xs"><option value="">choose {f.scope_type}…</option>{scopeOptions.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</Select>
                )}
                {f.rule_type === "down" && <><span>has</span><Input type="number" min={1} value={f.consecutive_failures} onChange={(event) => setRuleForm({ ...f, consecutive_failures: Number(event.target.value) || 1 })} className="h-8 w-16 text-center text-xs" /><span>consecutive failures</span></>}
                {f.rule_type === "recovered" && <><span>recovers after</span><Input type="number" min={1} value={f.consecutive_successes} onChange={(event) => setRuleForm({ ...f, consecutive_successes: Number(event.target.value) || 1 })} className="h-8 w-16 text-center text-xs" /><span>consecutive successes</span></>}
                {f.rule_type === "latency" && <><span>latency exceeds</span><Input type="number" min={1} value={f.threshold_ms} onChange={(event) => setRuleForm({ ...f, threshold_ms: Number(event.target.value) || 1 })} className="h-8 w-24 text-center text-xs" /><span>ms</span></>}
                {f.rule_type === "error_rate" && <><span>error rate exceeds</span><Input type="number" min={1} value={f.threshold_percent} onChange={(event) => setRuleForm({ ...f, threshold_percent: Number(event.target.value) || 1 })} className="h-8 w-20 text-center text-xs" /><span>% over</span><Input type="number" min={1} value={f.window_minutes} onChange={(event) => setRuleForm({ ...f, window_minutes: Number(event.target.value) || 1 })} className="h-8 w-16 text-center text-xs" /><span>minutes</span></>}
                {f.rule_type === "status_5xx_spike" && <><span>has</span><Input type="number" min={1} value={f.threshold_count} onChange={(event) => setRuleForm({ ...f, threshold_count: Number(event.target.value) || 1 })} className="h-8 w-16 text-center text-xs" /><span>5xx responses within</span><Input type="number" min={1} value={f.window_minutes} onChange={(event) => setRuleForm({ ...f, window_minutes: Number(event.target.value) || 1 })} className="h-8 w-16 text-center text-xs" /><span>minutes</span></>}
                {f.rule_type === "ssl_expiring" && <><span>TLS certificate expires within</span><Input type="number" min={1} value={f.days_before} onChange={(event) => setRuleForm({ ...f, days_before: Number(event.target.value) || 1 })} className="h-8 w-20 text-center text-xs" /><span>days</span></>}
                {f.rule_type === "sdk_no_data" && <><span>receives no SDK data for</span><Input type="number" min={1} value={f.window_minutes} onChange={(event) => setRuleForm({ ...f, window_minutes: Number(event.target.value) || 1 })} className="h-8 w-20 text-center text-xs" /><span>minutes</span></>}
                <span>notify</span><span className="rounded-md border border-border bg-surface px-2 text-xs font-medium">{f.channel_ids.length ? f.channel_ids.map(channelName).join(", ") : "all enabled channels"}</span>
                <span>as</span><Select aria-label="Severity" value={f.severity} onChange={(event) => setRuleForm({ ...f, severity: event.target.value as RuleForm["severity"] })} className="h-8 w-auto bg-surface text-xs"><option value="critical">critical</option><option value="warning">warning</option><option value="info">info</option></Select>
                <span>.</span>
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Cooldown (minutes)" hint="Duplicate alerts for this rule are suppressed during cooldown."><Input type="number" min={0} value={f.cooldown_minutes} onChange={(event) => setRuleForm({ ...f, cooldown_minutes: Number(event.target.value) || 0 })} /></Field>
              <Field label="Escalate after (minutes)" hint="For down rules: re-notify once if still ongoing. 0 disables."><Input type="number" min={0} value={f.escalate_after_minutes} onChange={(event) => setRuleForm({ ...f, escalate_after_minutes: Number(event.target.value) || 0 })} /></Field>
            </div>
            <div>
              <p className="mb-2 text-[13px] font-medium text-foreground">Channels</p>
              {channels.length === 0 ? <p className="rounded-lg border border-dashed border-border px-3 py-2.5 text-xs text-muted">No channels connected yet. With none selected, the rule delivers to all enabled channels once you add one.</p> : (
                <div className="flex flex-wrap gap-2">
                  {channels.map((channel) => {
                    const checked = f.channel_ids.includes(channel.id);
                    return (
                      <label key={channel.id} className={`inline-flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs ${checked ? "border-primary/40 bg-primary/10 text-foreground" : "border-border bg-background/50 text-muted"}`}>
                        <input type="checkbox" checked={checked} onChange={() => setRuleForm({ ...f, channel_ids: checked ? f.channel_ids.filter((id) => id !== channel.id) : [...f.channel_ids, channel.id] })} className="h-3.5 w-3.5 accent-[var(--primary)]" />{channel.name}
                      </label>
                    );
                  })}
                  {f.channel_ids.length > 0 && <button type="button" className="text-xs text-muted hover:text-foreground" onClick={() => setRuleForm({ ...f, channel_ids: [] })}>Use all channels</button>}
                </div>
              )}
            </div>
            <div className="flex justify-end gap-2"><Button onClick={() => setRuleOpen(false)}>Cancel</Button><Button type="submit" variant="primary" loading={ruleSaving}>{editingRule ? "Save rule" : "Create rule"}</Button></div>
          </form>
        </DialogContent>
      </Dialog>

      {/* Channel dialog */}
      <Dialog open={channelOpen} onOpenChange={setChannelOpen}>
        <DialogContent title={editingChannel ? "Edit alert channel" : "Connect alert channel"} description="Secrets are encrypted at rest and never returned by the API.">
          <form onSubmit={saveChannel} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Name"><Input value={channelForm.name} onChange={(event) => setChannelForm({ ...channelForm, name: event.target.value })} placeholder="On-call webhook" required /></Field>
              <Field label="Type"><Select value={channelForm.channel_type} onChange={(event) => setChannelForm({ ...channelForm, channel_type: event.target.value as "email" | "webhook" })} disabled={Boolean(editingChannel)}><option value="webhook">Webhook</option><option value="email">Email (SMTP)</option></Select></Field>
            </div>
            {channelForm.channel_type === "email" ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="SMTP host"><Input value={channelForm.host} onChange={(event) => setChannelForm({ ...channelForm, host: event.target.value })} placeholder="smtp.example.com" required /></Field>
                <Field label="Port"><Input type="number" value={channelForm.port} onChange={(event) => setChannelForm({ ...channelForm, port: event.target.value })} required /></Field>
                <Field label="Username"><Input value={channelForm.username} onChange={(event) => setChannelForm({ ...channelForm, username: event.target.value })} /></Field>
                <Field label="Password" hint={editingChannel && Boolean(editingChannel.config.password_configured) ? "A password is stored. Leave blank to keep it." : "Encrypted at rest."}><Input type="password" value={channelForm.password} onChange={(event) => setChannelForm({ ...channelForm, password: event.target.value })} autoComplete="new-password" /></Field>
                <Field label="TLS mode"><Select value={channelForm.tls_mode} onChange={(event) => setChannelForm({ ...channelForm, tls_mode: event.target.value })}><option value="starttls">STARTTLS</option><option value="ssl">SSL/TLS</option><option value="none">None</option></Select></Field>
                <Field label="From address"><Input value={channelForm.from_address} onChange={(event) => setChannelForm({ ...channelForm, from_address: event.target.value })} placeholder="alerts@example.com" required /></Field>
                <Field label="Recipients" hint="Comma-separated" className="sm:col-span-2"><Input value={channelForm.to_addresses} onChange={(event) => setChannelForm({ ...channelForm, to_addresses: event.target.value })} placeholder="oncall@example.com, ops@example.com" required /></Field>
              </div>
            ) : (
              <>
                <div className="grid gap-4 sm:grid-cols-[1fr_110px]">
                  <Field label="Webhook URL"><Input value={channelForm.url} onChange={(event) => setChannelForm({ ...channelForm, url: event.target.value })} placeholder="https://hooks.example.com/apimon" required /></Field>
                  <Field label="Method"><Select value={channelForm.method} onChange={(event) => setChannelForm({ ...channelForm, method: event.target.value })}><option>POST</option><option>PUT</option><option>PATCH</option></Select></Field>
                </div>
                <Field label="Custom headers (JSON)" hint="Header values are stored encrypted and not returned. Leave blank to keep existing headers when editing."><Textarea rows={2} className="mono text-xs" value={channelForm.headers} onChange={(event) => setChannelForm({ ...channelForm, headers: event.target.value })} placeholder='{"X-Team": "platform"}' /></Field>
                <Field label="HMAC signing secret" hint={editingChannel && Boolean(editingChannel.config.hmac_configured) ? "A secret is stored. Leave blank to keep it." : "Sent as X-APIMon-Signature: sha256=HMAC(secret, timestamp + '.' + body)."}><Input type="password" value={channelForm.hmac_secret} onChange={(event) => setChannelForm({ ...channelForm, hmac_secret: event.target.value })} autoComplete="new-password" /></Field>
                <Field label="Custom JSON payload template" hint="Optional. Placeholders like {{event}}, {{summary}}, {{endpoint.path}}, {{status_code}} are replaced; empty sends the full payload."><Textarea rows={3} className="mono text-xs" value={channelForm.payload_template} onChange={(event) => setChannelForm({ ...channelForm, payload_template: event.target.value })} placeholder='{"text":"{{event}}: {{summary}}","endpoint":"{{endpoint.path}}"}' /></Field>
                <div className="grid gap-4 sm:grid-cols-3">
                  <Field label="Max attempts"><Input type="number" min={1} max={10} value={channelForm.max_attempts} onChange={(event) => setChannelForm({ ...channelForm, max_attempts: event.target.value })} /></Field>
                  <Field label="Backoff (seconds)"><Input type="number" min={0.1} step="0.1" value={channelForm.backoff_seconds} onChange={(event) => setChannelForm({ ...channelForm, backoff_seconds: event.target.value })} /></Field>
                  <Field label="Timeout (seconds)"><Input type="number" min={0.5} max={60} step="0.5" value={channelForm.timeout_s} onChange={(event) => setChannelForm({ ...channelForm, timeout_s: event.target.value })} /></Field>
                </div>
              </>
            )}
            <div className="flex justify-end gap-2 border-t border-border pt-4"><Button onClick={() => setChannelOpen(false)}>Cancel</Button><Button type="submit" variant="primary" loading={channelSaving}>{editingChannel ? "Save channel" : "Connect channel"}</Button></div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
