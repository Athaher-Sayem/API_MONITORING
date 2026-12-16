import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Copy, Download, KeyRound, Palette, ShieldCheck, Trash2, Upload } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { api, errorMessage } from "../../lib/api";
import { useApp } from "../../lib/app-context";
import { formatDateTime, timeAgo } from "../../lib/format";
import { useToast } from "../../components/Toast";
import { Badge, Button, Card, CardHeader, CopyButton, EmptyState, Field, Input, Select, Skeleton, Switch } from "../../components/ui";

// --------------------------------------------------------------------------- API keys

interface ApiKeyItem {
  id: string;
  name: string;
  prefix: string;
  kind: string;
  scopes: string[];
  is_active: boolean;
  last_used_at: string | null;
  created_at: string;
}

export function ApiKeysPanel() {
  const { project } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"sdk" | "public_api">("sdk");
  const [rawKey, setRawKey] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const keysQuery = useQuery({
    queryKey: ["api-keys", project?.id],
    queryFn: () => api<{ items: ApiKeyItem[] }>(`/projects/${project!.id}/api-keys`),
    enabled: Boolean(project),
  });

  async function createKey(event: FormEvent) {
    event.preventDefault();
    if (!project || !name.trim()) return;
    setCreating(true);
    try {
      const created = await api<ApiKeyItem & { raw_key: string }>(`/projects/${project.id}/api-keys`, {
        method: "POST",
        body: { name: name.trim(), kind, scopes: kind === "sdk" ? ["ingest:write"] : ["api:read"] },
      });
      setRawKey(created.raw_key);
      setName("");
      await queryClient.invalidateQueries({ queryKey: ["api-keys", project.id] });
      toast.success("API key created", "Copy the raw key now — it will not be shown again.");
    } catch (err) {
      toast.error("Could not create API key", errorMessage(err));
    } finally {
      setCreating(false);
    }
  }

  async function revokeKey(key: ApiKeyItem) {
    if (!project || !window.confirm(`Revoke API key “${key.name}”? Applications using it will stop ingesting.`)) return;
    try {
      await api(`/api-keys/${key.id}`, { method: "DELETE" });
      toast.success("API key revoked");
      await queryClient.invalidateQueries({ queryKey: ["api-keys", project.id] });
    } catch (err) {
      toast.error("Could not revoke key", errorMessage(err));
    }
  }

  if (!project) return null;
  const keys = keysQuery.data?.items ?? [];

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Project API keys" description="SDK keys authenticate real-traffic batches. Public API keys authenticate read-only API clients. Raw keys are shown once; only a hash and prefix are stored." />
        <div className="space-y-4 px-5 pb-5">
          {rawKey && (
            <div className="rounded-xl border border-success/30 bg-success/10 p-3.5">
              <div className="flex flex-wrap items-center gap-2"><CheckCircle2 size={15} className="text-success" /><p className="text-sm font-medium text-success">New key created — copy it now</p><CopyButton value={rawKey} label="Copy key" className="ml-auto" /></div>
              <pre className="mono mt-2 overflow-x-auto rounded-lg border border-success/25 bg-background/60 px-3 py-2 text-xs text-foreground">{rawKey}</pre>
              <button type="button" className="mt-2 text-[11px] text-muted hover:text-foreground" onClick={() => setRawKey(null)}>Dismiss</button>
            </div>
          )}
          <form onSubmit={createKey} className="grid gap-3 sm:grid-cols-[1fr_170px_auto] sm:items-end">
            <Field label="Key name"><Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Checkout service production" required /></Field>
            <Field label="Purpose"><Select value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}><option value="sdk">SDK ingest</option><option value="public_api">Public API (read)</option></Select></Field>
            <Button type="submit" variant="primary" loading={creating}><KeyRound size={14} /> Create key</Button>
          </form>
          {keysQuery.isLoading ? <Skeleton className="h-24 w-full" /> : keys.length === 0 ? <EmptyState icon={<KeyRound size={18} />} title="No API keys yet" description="Create an SDK key to connect your apps to real-traffic monitoring." className="py-6" /> : (
            <div className="overflow-x-auto rounded-xl border border-border">
              <table className="w-full min-w-[620px] text-left text-xs">
                <thead className="border-b border-border bg-elevated/50 text-[11px] uppercase tracking-wider text-muted"><tr><th className="px-4 py-2.5 font-medium">Name</th><th className="px-4 py-2.5 font-medium">Prefix</th><th className="px-4 py-2.5 font-medium">Kind</th><th className="px-4 py-2.5 font-medium">Last used</th><th className="px-4 py-2.5 font-medium">Status</th><th className="px-4 py-2.5 font-medium" /></tr></thead>
                <tbody className="divide-y divide-border">
                  {keys.map((key) => (
                    <tr key={key.id}><td className="px-4 py-2.5 font-medium text-foreground">{key.name}</td><td className="mono px-4 py-2.5 text-muted">{key.prefix}…</td><td className="px-4 py-2.5"><Badge tone={key.kind === "sdk" ? "info" : "neutral"}>{key.kind === "sdk" ? "SDK ingest" : "Public API"}</Badge></td><td className="px-4 py-2.5 text-muted">{key.last_used_at ? `${timeAgo(key.last_used_at)} (${formatDateTime(key.last_used_at)})` : "Never"}</td><td className="px-4 py-2.5"><Badge tone={key.is_active ? "success" : "neutral"}>{key.is_active ? "Active" : "Revoked"}</Badge></td><td className="px-4 py-2.5 text-right">{key.is_active && <Button size="sm" variant="ghost" onClick={() => void revokeKey(key)}><Trash2 size={12} className="text-danger" /> Revoke</Button>}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}

// --------------------------------------------------------------------------- Branding

interface BrandingSettings {
  product_name: string;
  accent: string;
  accent_2: string;
  logo_url: string | null;
  favicon_url: string | null;
  remove_powered_by: boolean;
  white_label_allowed: boolean;
}

export function BrandingPanel() {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState<BrandingSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const query = useQuery({ queryKey: ["branding-settings"], queryFn: () => api<BrandingSettings>("/settings/branding") });

  useEffect(() => {
    if (query.data) setForm(query.data);
  }, [query.data]);

  async function refreshBranding() {
    await Promise.all([queryClient.invalidateQueries({ queryKey: ["branding-settings"] }), queryClient.invalidateQueries({ queryKey: ["branding"] })]);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form) return;
    setSaving(true);
    try {
      await api("/settings/branding", { method: "PUT", body: { product_name: form.product_name, accent: form.accent, accent_2: form.accent_2, remove_powered_by: form.remove_powered_by } });
      toast.success("Branding saved", "Changes apply immediately across the dashboard, emails, reports, and status page.");
      await refreshBranding();
    } catch (err) {
      toast.error("Could not save branding", errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function uploadAsset(kind: "logo" | "favicon", file: File | null) {
    if (!file) return;
    setUploading(kind);
    try {
      const formData = new FormData();
      formData.append("file", file);
      await api(`/settings/branding/${kind}`, { method: "POST", rawBody: formData });
      toast.success(kind === "logo" ? "Logo uploaded" : "Favicon uploaded");
      await refreshBranding();
    } catch (err) {
      toast.error("Upload failed", errorMessage(err));
    } finally {
      setUploading(null);
    }
  }

  if (query.isLoading || !form) return <Skeleton className="h-80 w-full" />;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title={<span className="inline-flex items-center gap-2"><Palette size={15} className="text-primary" /> Branding and white-label</span>} description="Customize the product name, accent colors, logo, and favicon. White-label controls require a Pro or Business license." />
        <form onSubmit={save} className="space-y-5 px-5 pb-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Product name"><Input value={form.product_name} onChange={(event) => setForm({ ...form, product_name: event.target.value })} maxLength={60} /></Field>
            <div className="flex items-end">
              <label className={`flex items-center gap-3 text-sm ${!form.white_label_allowed ? "opacity-60" : ""}`}>
                <Switch checked={form.remove_powered_by} disabled={!form.white_label_allowed} onCheckedChange={(checked) => setForm({ ...form, remove_powered_by: checked })} label="Remove Powered by badge" />
                Remove “Powered by” badge {!form.white_label_allowed && <Badge tone="neutral">Pro+</Badge>}
              </label>
            </div>
            <Field label="Primary accent"><div className="flex gap-2"><input type="color" aria-label="Primary accent color" value={form.accent} onChange={(event) => setForm({ ...form, accent: event.target.value })} className="h-9 w-12 cursor-pointer rounded-lg border border-border bg-background/60 p-1" /><Input value={form.accent} onChange={(event) => setForm({ ...form, accent: event.target.value })} /></div></Field>
            <Field label="Secondary accent (gradient)"><div className="flex gap-2"><input type="color" aria-label="Secondary accent color" value={form.accent_2} onChange={(event) => setForm({ ...form, accent_2: event.target.value })} className="h-9 w-12 cursor-pointer rounded-lg border border-border bg-background/60 p-1" /><Input value={form.accent_2} onChange={(event) => setForm({ ...form, accent_2: event.target.value })} /></div></Field>
          </div>
          <div className="rounded-xl border border-border bg-background/50 p-4">
            <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Live preview</p>
            <div className="flex items-center gap-3">
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl text-white shadow-lg" style={{ background: `linear-gradient(135deg, ${form.accent}, ${form.accent_2})` }}><ShieldCheck size={18} /></span>
              <div><p className="text-base font-semibold tracking-tight">{form.product_name || "APIMon"}</p><p className="text-xs text-muted">Uptime & performance dashboard</p></div>
              {!form.remove_powered_by && <span className="ml-auto text-[11px] text-muted">Powered by APIMon</span>}
            </div>
          </div>
          <div className="grid gap-4 border-t border-border pt-4 sm:grid-cols-2">
            <Field label="Logo" hint="PNG, JPEG, WebP or SVG up to 512 KB. Shown in the sidebar and emails.">
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex h-9 cursor-pointer items-center gap-2 rounded-lg border border-border bg-elevated px-3 text-xs font-medium hover:border-border-strong"><Upload size={13} /> {uploading === "logo" ? "Uploading…" : form.logo_url ? "Replace logo" : "Upload logo"}<input type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml" className="hidden" onChange={(event) => void uploadAsset("logo", event.target.files?.[0] ?? null)} /></label>
                {form.logo_url && <img src={form.logo_url} alt="Current logo" className="h-9 max-w-[120px] rounded-md border border-border bg-background/50 object-contain p-1" />}
              </div>
            </Field>
            <Field label="Favicon" hint="PNG, ICO, or SVG up to 256 KB.">
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex h-9 cursor-pointer items-center gap-2 rounded-lg border border-border bg-elevated px-3 text-xs font-medium hover:border-border-strong"><Upload size={13} /> {uploading === "favicon" ? "Uploading…" : form.favicon_url ? "Replace favicon" : "Upload favicon"}<input type="file" accept="image/png,image/x-icon,image/svg+xml" className="hidden" onChange={(event) => void uploadAsset("favicon", event.target.files?.[0] ?? null)} /></label>
                {form.favicon_url && <img src={form.favicon_url} alt="Current favicon" className="h-9 w-9 rounded-md border border-border bg-background/50 object-contain p-1" />}
              </div>
            </Field>
          </div>
          <div className="flex justify-end border-t border-border pt-4"><Button type="submit" variant="primary" loading={saving}>Save branding</Button></div>
        </form>
      </Card>
    </div>
  );
}

// --------------------------------------------------------------------------- License

interface LicenseStatus {
  status: "trial" | "active" | "expired" | "invalid";
  plan: string;
  customer_name: string | null;
  trial_days_remaining: number | null;
  issued_at: string | null;
  support_expires_at: string | null;
  limits: { max_projects: number | null; max_endpoints: number | null; max_sdk_apps: number | null };
  usage: { projects: number; endpoints: number; sdk_apps: number };
  features: Record<string, boolean>;
  public_key_configured: boolean;
}

function limitLabel(value: number | null): string {
  return value === null || value < 0 ? "Unlimited" : String(value);
}

export function LicensePanel() {
  const { refreshProjects } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [keyText, setKeyText] = useState("");
  const [installing, setInstalling] = useState(false);
  const query = useQuery({ queryKey: ["license-status"], queryFn: () => api<LicenseStatus>("/license/status") });

  async function install(event: FormEvent) {
    event.preventDefault();
    if (!keyText.trim()) return;
    setInstalling(true);
    try {
      await api("/license/install", { method: "POST", body: { key: keyText.trim() } });
      setKeyText("");
      toast.success("License installed", "Your plan limits and features are updated.");
      await Promise.all([queryClient.invalidateQueries({ queryKey: ["license-status"] }), queryClient.invalidateQueries({ queryKey: ["branding"] }), refreshProjects()]);
    } catch (err) {
      toast.error("License could not be installed", errorMessage(err));
    } finally {
      setInstalling(false);
    }
  }

  if (query.isLoading || !query.data) return <Skeleton className="h-80 w-full" />;
  const status = query.data;
  const statusTone = status.status === "active" ? "success" : status.status === "trial" ? "warning" : "danger";
  const featureLabels: Record<string, string> = { white_label: "White-label branding", api_access: "Public API access", sso: "Single sign-on (SSO)", priority_support: "Priority support" };

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="License" description="Offline-verified Ed25519 license. Limits never delete data or stop monitoring existing endpoints." action={<Badge tone={statusTone}>{status.status}</Badge>} />
        <div className="space-y-5 px-5 pb-5">
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-border bg-background/50 p-3.5"><p className="text-[10px] uppercase tracking-wider text-muted">Plan</p><p className="mt-1 text-lg font-semibold capitalize">{status.plan}</p>{status.customer_name && <p className="text-xs text-muted">{status.customer_name}</p>}</div>
            <div className="rounded-xl border border-border bg-background/50 p-3.5"><p className="text-[10px] uppercase tracking-wider text-muted">Status</p><p className="mt-1 text-lg font-semibold capitalize">{status.status}</p><p className="text-xs text-muted">{status.status === "trial" ? `${status.trial_days_remaining ?? 0} trial day(s) remaining` : status.support_expires_at ? `Support/updates until ${formatDateTime(status.support_expires_at)}` : "Perpetual license"}</p></div>
            <div className="rounded-xl border border-border bg-background/50 p-3.5"><p className="text-[10px] uppercase tracking-wider text-muted">Verification</p><p className="mt-1 text-sm font-semibold">{status.public_key_configured ? "Public key embedded" : "Trial mode"}</p><p className="text-xs text-muted">Checked fully offline</p></div>
          </div>
          <div className="grid gap-4 sm:grid-cols-3">
            {([
              ["Projects", status.usage.projects, status.limits.max_projects],
              ["Endpoints", status.usage.endpoints, status.limits.max_endpoints],
              ["SDK-connected apps", status.usage.sdk_apps, status.limits.max_sdk_apps],
            ] as Array<[string, number, number | null]>).map(([label, used, limit]) => {
              const pct = limit === null || limit < 0 ? 0 : Math.min(100, (used / Math.max(1, limit)) * 100);
              return (
                <div key={label}>
                  <div className="mb-1.5 flex items-center justify-between text-xs"><span className="text-muted">{label}</span><span className="font-medium tabular">{used} / {limitLabel(limit)}</span></div>
                  <div className="h-2 overflow-hidden rounded-full bg-elevated"><div className={`h-full rounded-full ${pct >= 90 ? "bg-danger" : pct >= 70 ? "bg-warning" : "bg-primary"}`} style={{ width: `${limit === null || limit < 0 ? 4 : Math.max(2, pct)}%` }} /></div>
                </div>
              );
            })}
          </div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(featureLabels).map(([feature, label]) => (
              <Badge key={feature} tone={status.features[feature] ? "success" : "neutral"}>{status.features[feature] ? "✓" : "—"} {label}</Badge>
            ))}
          </div>
          <form onSubmit={install} className="space-y-3 border-t border-border pt-4">
            <Field label="Install a license key" hint="Paste the signed key string you received with your purchase. Verification happens on this server without any network call.">
              <textarea rows={4} value={keyText} onChange={(event) => setKeyText(event.target.value)} placeholder="eyJhbGciOiJFZERTQSIs…" className="mono w-full rounded-lg border border-border bg-background/60 p-3 text-xs text-foreground outline-none focus:border-primary" />
            </Field>
            <div className="flex justify-end"><Button type="submit" variant="primary" loading={installing} disabled={!keyText.trim()}>Install license</Button></div>
          </form>
        </div>
      </Card>
    </div>
  );
}

// --------------------------------------------------------------------------- Backup

export function BackupPanel() {
  const { project } = useApp();
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Backup and export" description="Download a consistent backup of your SQLite database or export data from reports." />
        <div className="space-y-4 px-5 pb-5">
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-background/50 p-4">
            <Download size={18} className="text-primary" />
            <div className="min-w-0 flex-1"><p className="text-sm font-medium">Database backup (SQLite)</p><p className="mt-0.5 text-xs leading-relaxed text-muted">Produces a safe online copy of the database using SQLite’s backup API. On PostgreSQL deployments, use <span className="mono">pg_dump</span> instead. Store backups securely — they contain encrypted secrets and monitoring history.</p></div>
            <a href="/api/v1/system/backup" className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-elevated px-3.5 text-sm font-medium text-foreground hover:border-border-strong"><Download size={14} /> Download backup</a>
          </div>
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-background/50 p-4">
            <Copy size={18} className="text-primary" />
            <div className="min-w-0 flex-1"><p className="text-sm font-medium">Export reports</p><p className="mt-0.5 text-xs leading-relaxed text-muted">Export endpoint uptime and SLA performance as CSV or PDF from the Reports page.</p></div>
            <a href="/reports" className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-elevated px-3.5 text-sm font-medium text-foreground hover:border-border-strong">Open reports</a>
          </div>
          {project && <p className="text-[11px] text-muted">CLI equivalents: <span className="mono">apimon backup --data-dir &lt;dir&gt;</span> and <span className="mono">apimon export --project {project.name}</span>.</p>}
        </div>
      </Card>
    </div>
  );
}
