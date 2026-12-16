import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, Building2, Download, ExternalLink, LockKeyhole, RefreshCw, ShieldCheck, Trash2, UserPlus, Users } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthProvider";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { formatDateTime, timeAgo } from "../lib/format";
import type { Project } from "../lib/types";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, CardHeader, CopyButton, EmptyState, Field, Input, PageHeader, Select, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui";
import { ApiKeysPanel, BackupPanel, BrandingPanel, LicensePanel } from "./settings/AdvancedSettings";

interface UserItem {
  id: string;
  name: string;
  email: string;
  role: "owner" | "admin" | "viewer";
  is_active: boolean;
  totp_enabled: boolean;
  created_at: string;
  last_login_at: string | null;
}

interface AuditItem {
  id: string;
  user_id: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  ip_address: string | null;
  created_at: string;
}

interface SessionItem {
  id: string;
  current: boolean;
  ip_address: string | null;
  user_agent: string | null;
  created_at: string;
  last_seen_at: string | null;
  expires_at: string;
  revoked: boolean;
}

function GeneralPanel() {
  const { project, refreshProjects, branding } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({
    name: project?.name || "",
    repo_url: project?.repo_url || "",
    base_url: project?.base_url || "",
    default_branch: project?.default_branch || "",
    auth_type: project?.auth_type || "none",
    bearer_token: "",
    api_key_name: "X-API-Key",
    api_key_value: "",
    basic_username: "",
    basic_password: "",
  });
  const [saving, setSaving] = useState(false);
  const [webhookSecret, setWebhookSecret] = useState<string | null>(null);
  const [rotating, setRotating] = useState(false);
  if (!project) return null;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!project) return;
    const trimmedBase = form.base_url.trim();
    if (trimmedBase && !/^https?:\/\//i.test(trimmedBase)) {
      toast.error("Base URL must start with http:// or https://");
      return;
    }
    const body: Record<string, unknown> = {
      name: form.name.trim(),
      repo_url: form.repo_url.trim() || null,
      base_url: trimmedBase || null,
      default_branch: form.default_branch.trim() || null,
    };
    if (form.auth_type !== project.auth_type) {
      if (form.auth_type === "none") body.auth_type = "none";
      else if (form.auth_type === "bearer") { if (!form.bearer_token.trim()) { toast.error("Bearer token is required"); return; } body.auth_type = "bearer"; body.auth_config = { token: form.bearer_token.trim() }; }
      else if (form.auth_type === "api_key") { if (!form.api_key_value.trim()) { toast.error("API key value is required"); return; } body.auth_type = "api_key"; body.auth_config = { name: form.api_key_name.trim() || "X-API-Key", value: form.api_key_value.trim(), in: "header" }; }
      else { if (!form.basic_username.trim() || !form.basic_password) { toast.error("Basic auth requires username and password"); return; } body.auth_type = "basic"; body.auth_config = { username: form.basic_username.trim(), password: form.basic_password }; }
    }
    setSaving(true);
    try {
      await api<Project>(`/projects/${project.id}`, { method: "PATCH", body });
      toast.success("Project settings saved");
      setForm((current) => ({ ...current, bearer_token: "", api_key_value: "", basic_password: "" }));
      await Promise.all([refreshProjects(), queryClient.invalidateQueries({ queryKey: ["projects"] })]);
    } catch (err) {
      toast.error("Could not save settings", errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function rotateWebhook() {
    if (!project) return;
    setRotating(true);
    try {
      const result = await api<{ webhook_secret: string; webhook_url: string }>(`/projects/${project.id}/webhook-secret`, { method: "POST" });
      setWebhookSecret(result.webhook_secret);
      toast.success("Webhook secret rotated", "Update the secret in GitHub immediately.");
      await refreshProjects();
    } catch (err) {
      toast.error("Could not rotate webhook secret", errorMessage(err));
    } finally {
      setRotating(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title={<span className="inline-flex items-center gap-2"><Building2 size={15} className="text-primary" /> Project and repository</span>} description="Changes apply to future scans and checks. Endpoint-specific URL overrides remain unchanged." />
        <form onSubmit={save} className="space-y-4 px-5 pb-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Project name"><Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} required /></Field>
            <Field label="Default branch" hint="Used for manual rescans and GitHub push webhooks."><Input value={form.default_branch} onChange={(event) => setForm({ ...form, default_branch: event.target.value })} placeholder="main" /></Field>
            <Field label="Repository URL" hint="GitHub repository scanned statically (never executed)." className="sm:col-span-2"><Input value={form.repo_url} onChange={(event) => setForm({ ...form, repo_url: event.target.value })} placeholder="https://github.com/acme/orders-api" /></Field>
            <Field label="Base URL" hint="Running API origin used for active checks." className="sm:col-span-2"><Input value={form.base_url} onChange={(event) => setForm({ ...form, base_url: event.target.value })} placeholder="https://api.acme.com" /></Field>
          </div>
          <div className="border-t border-border pt-4">
            <p className="text-sm font-semibold">Authentication for active checks</p>
            <p className="mt-1 text-xs text-muted">Current mode: <span className="font-medium text-foreground">{project.auth_type === "none" ? "No authentication" : project.auth_type === "api_key" ? "API key header" : project.auth_type === "bearer" ? "Bearer token" : "Basic auth"}</span>{project.auth_configured ? " (credentials stored encrypted)" : ""}. Select the same mode to keep existing credentials; choose another mode to replace them.</p>
            <div className="mt-3 grid gap-4 sm:grid-cols-2">
              <Field label="Auth mode"><Select value={form.auth_type} onChange={(event) => setForm({ ...form, auth_type: event.target.value as typeof form.auth_type })}><option value="none">No authentication</option><option value="bearer">Bearer token</option><option value="api_key">API key header</option><option value="basic">Basic auth</option></Select></Field>
              {form.auth_type === "bearer" && form.auth_type !== project.auth_type && <Field label="Bearer token"><Input type="password" value={form.bearer_token} onChange={(event) => setForm({ ...form, bearer_token: event.target.value })} autoComplete="off" /></Field>}
              {form.auth_type === "api_key" && form.auth_type !== project.auth_type && <><Field label="Header name"><Input value={form.api_key_name} onChange={(event) => setForm({ ...form, api_key_name: event.target.value })} /></Field><Field label="API key value"><Input type="password" value={form.api_key_value} onChange={(event) => setForm({ ...form, api_key_value: event.target.value })} autoComplete="off" /></Field></>}
              {form.auth_type === "basic" && form.auth_type !== project.auth_type && <><Field label="Username"><Input value={form.basic_username} onChange={(event) => setForm({ ...form, basic_username: event.target.value })} /></Field><Field label="Password"><Input type="password" value={form.basic_password} onChange={(event) => setForm({ ...form, basic_password: event.target.value })} /></Field></>}
            </div>
          </div>
          <div className="flex justify-end border-t border-border pt-4"><Button type="submit" variant="primary" loading={saving}>Save project settings</Button></div>
        </form>
      </Card>

      <Card>
        <CardHeader title="GitHub push webhook" description="Automatically re-scan the repository on push. Pending changes still require review before they reach the catalog." />
        <div className="space-y-3 px-5 pb-5">
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-background/50 px-3 py-2"><span className="mono min-w-0 flex-1 truncate text-xs">{project.webhook_url}</span><CopyButton value={project.webhook_url} label="Copy URL" /></div>
          {webhookSecret && (
            <div className="rounded-lg border border-success/30 bg-success/10 p-3">
              <p className="text-xs font-medium text-success">New webhook secret (shown once)</p>
              <div className="mt-1.5 flex items-center gap-2"><code className="mono min-w-0 flex-1 break-all rounded-md border border-success/25 bg-background/60 px-2 py-1.5 text-xs">{webhookSecret}</code><CopyButton value={webhookSecret} label="Copy secret" /></div>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted"><span>Events: <span className="mono">push</span> (and <span className="mono">ping</span> for verification) · Content type <span className="mono">application/json</span> · HMAC-SHA256 signature verified on every delivery.</span><Button size="sm" variant="secondary" className="ml-auto" loading={rotating} onClick={() => void rotateWebhook()}><RefreshCw size={13} /> Rotate webhook secret</Button></div>
        </div>
      </Card>

      <Card>
        <CardHeader title="Public status page" description="The status page toggle also lives on this project. Configure it from the status page panel below once enabled, or share its public URL." />
        <div className="flex flex-wrap items-center gap-2 px-5 pb-5 text-xs text-muted"><span>Public URL: <span className="mono">{window.location.origin}/status/{project.id}</span></span><CopyButton value={`${window.location.origin}/status/${project.id}`} label="Copy link" /></div>
      </Card>
      <p className="text-[11px] text-muted">Signed in to {branding.product_name}. Need SMTP or alert channels? <Link to="/alerts" className="text-primary hover:underline">Manage them in Alerts</Link>.</p>
    </div>
  );
}

function TeamPanel() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("viewer");
  const [busy, setBusy] = useState(false);

  const usersQuery = useQuery({ queryKey: ["users"], queryFn: () => api<{ items: UserItem[] }>("/users?page_size=100") });
  const auditQuery = useQuery({ queryKey: ["audit"], queryFn: () => api<{ items: AuditItem[] }>("/audit?page_size=25") });

  async function createUser(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      await api("/users", { method: "POST", body: { name: name.trim(), email: email.trim(), password, role } });
      toast.success("Team member added");
      setName(""); setEmail(""); setPassword(""); setRole("viewer"); setOpen(false);
      await Promise.all([queryClient.invalidateQueries({ queryKey: ["users"] }), queryClient.invalidateQueries({ queryKey: ["audit"] })]);
    } catch (err) {
      toast.error("Could not add team member", errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function updateUser(target: UserItem, values: Record<string, unknown>) {
    try {
      await api(`/users/${target.id}`, { method: "PATCH", body: values });
      await queryClient.invalidateQueries({ queryKey: ["users"] });
      await queryClient.invalidateQueries({ queryKey: ["audit"] });
    } catch (err) {
      toast.error("Could not update user", errorMessage(err));
    }
  }

  async function deactivate(target: UserItem) {
    if (!window.confirm(`Deactivate ${target.name}? Their active sessions are revoked immediately.`)) return;
    try {
      await api(`/users/${target.id}`, { method: "DELETE" });
      toast.success("User deactivated");
      await queryClient.invalidateQueries({ queryKey: ["users"] });
    } catch (err) {
      toast.error("Could not deactivate user", errorMessage(err));
    }
  }

  const users = usersQuery.data?.items ?? [];
  const isAdmin = user?.role === "owner" || user?.role === "admin";
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title={<span className="inline-flex items-center gap-2"><Users size={15} className="text-primary" /> Team and roles</span>} description="Owners manage licenses and owners, admins manage monitoring and alerts, viewers have read-only access." action={isAdmin ? <Button size="sm" variant="primary" onClick={() => setOpen((value) => !value)}><UserPlus size={13} /> Add member</Button> : undefined} />
        <div className="space-y-4 px-5 pb-5">
          {open && (
            <form onSubmit={createUser} className="grid gap-3 rounded-xl border border-border bg-background/50 p-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field label="Full name"><Input value={name} onChange={(event) => setName(event.target.value)} required /></Field>
              <Field label="Email"><Input type="email" value={email} onChange={(event) => setEmail(event.target.value)} required /></Field>
              <Field label="Temporary password" hint="At least 10 characters"><Input type="password" value={password} onChange={(event) => setPassword(event.target.value)} minLength={10} required autoComplete="new-password" /></Field>
              <Field label="Role"><Select value={role} onChange={(event) => setRole(event.target.value)}><option value="viewer">Viewer</option><option value="admin">Admin</option>{user?.role === "owner" && <option value="owner">Owner</option>}</Select></Field>
              <div className="flex justify-end gap-2 sm:col-span-2 lg:col-span-4"><Button size="sm" onClick={() => setOpen(false)}>Cancel</Button><Button size="sm" type="submit" variant="primary" loading={busy}>Create account</Button></div>
            </form>
          )}
          {usersQuery.isLoading ? <Skeleton className="h-32 w-full" /> : users.length === 0 ? <EmptyState title="No users found" /> : (
            <div className="overflow-x-auto rounded-xl border border-border">
              <table className="w-full min-w-[720px] text-left text-xs">
                <thead className="border-b border-border bg-elevated/50 text-[11px] uppercase tracking-wider text-muted"><tr><th className="px-4 py-2.5 font-medium">Member</th><th className="px-4 py-2.5 font-medium">Role</th><th className="px-4 py-2.5 font-medium">Last login</th><th className="px-4 py-2.5 font-medium">Status</th><th className="px-4 py-2.5 font-medium" /></tr></thead>
                <tbody className="divide-y divide-border">
                  {users.map((item) => (
                    <tr key={item.id}>
                      <td className="px-4 py-2.5"><p className="font-medium text-foreground">{item.name}{item.id === user?.id && <span className="ml-1.5 text-[10px] text-muted">(you)</span>}</p><p className="text-[11px] text-muted">{item.email}</p></td>
                      <td className="px-4 py-2.5">{isAdmin && item.id !== user?.id ? <Select aria-label={`Role for ${item.name}`} value={item.role} onChange={(event) => void updateUser(item, { role: event.target.value })} className="h-7 w-auto bg-background/60 text-xs"><option value="viewer">Viewer</option><option value="admin">Admin</option>{user?.role === "owner" && <option value="owner">Owner</option>}</Select> : <Badge tone={item.role === "owner" ? "primary" : item.role === "admin" ? "info" : "neutral"}>{item.role}</Badge>}</td>
                      <td className="px-4 py-2.5 text-muted">{item.last_login_at ? timeAgo(item.last_login_at) : "Never"}</td>
                      <td className="px-4 py-2.5"><div className="flex items-center gap-2"><Badge tone={item.is_active ? "success" : "neutral"}>{item.is_active ? "Active" : "Disabled"}</Badge>{item.totp_enabled && <Badge tone="info">2FA</Badge>}</div></td>
                      <td className="px-4 py-2.5 text-right">{isAdmin && item.id !== user?.id && <div className="inline-flex gap-1"><Button size="sm" variant="ghost" onClick={() => void updateUser(item, { is_active: !item.is_active })}>{item.is_active ? "Disable" : "Enable"}</Button>{item.is_active && <Button size="sm" variant="ghost" onClick={() => void deactivate(item)}><Trash2 size={12} className="text-danger" /></Button>}</div>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>
      <Card>
        <CardHeader title="Recent audit log" description="Sensitive actions are recorded with actor, IP, and timestamp." />
        <div className="overflow-x-auto px-5 pb-5">
          {auditQuery.isLoading ? <Skeleton className="h-32 w-full" /> : (auditQuery.data?.items.length ?? 0) === 0 ? <p className="text-xs text-muted">No audit events visible.</p> : (
            <table className="w-full min-w-[560px] text-left text-xs"><thead className="border-b border-border text-[11px] uppercase tracking-wider text-muted"><tr><th className="py-2 pr-4 font-medium">Action</th><th className="py-2 pr-4 font-medium">Entity</th><th className="py-2 pr-4 font-medium">IP</th><th className="py-2 font-medium">When</th></tr></thead><tbody className="divide-y divide-border">{auditQuery.data!.items.map((item) => <tr key={item.id}><td className="mono py-2 pr-4 text-foreground">{item.action}</td><td className="py-2 pr-4 text-muted">{item.entity_type || "—"}{item.entity_id ? ` · ${item.entity_id.slice(0, 8)}` : ""}</td><td className="mono py-2 pr-4 text-muted">{item.ip_address || "—"}</td><td className="whitespace-nowrap py-2 text-muted">{formatDateTime(item.created_at)}</td></tr>)}</tbody></table>
          )}
        </div>
      </Card>
    </div>
  );
}

function SecurityPanel() {
  const { user, refresh, logout } = useAuth();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [changing, setChanging] = useState(false);
  const [totpSetup, setTotpSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [totpBusy, setTotpBusy] = useState(false);
  const [disablePassword, setDisablePassword] = useState("");

  const sessionsQuery = useQuery({ queryKey: ["auth-sessions"], queryFn: () => api<{ items: SessionItem[] }>("/auth/sessions") });

  async function changePassword(event: FormEvent) {
    event.preventDefault();
    if (newPassword !== confirmPassword) { toast.error("Passwords do not match"); return; }
    setChanging(true);
    try {
      await api("/auth/change-password", { method: "POST", body: { current_password: currentPassword, new_password: newPassword } });
      toast.success("Password updated", "Other sessions were signed out.");
      setCurrentPassword(""); setNewPassword(""); setConfirmPassword("");
      await queryClient.invalidateQueries({ queryKey: ["auth-sessions"] });
    } catch (err) {
      toast.error("Could not change password", errorMessage(err));
    } finally {
      setChanging(false);
    }
  }

  async function revokeSession(session: SessionItem) {
    try {
      await api(`/auth/sessions/${session.id}`, { method: "DELETE" });
      toast.success("Session revoked");
      await queryClient.invalidateQueries({ queryKey: ["auth-sessions"] });
    } catch (err) {
      toast.error("Could not revoke session", errorMessage(err));
    }
  }

  async function startTotp() {
    setTotpBusy(true);
    try {
      const result = await api<{ secret: string; otpauth_uri: string }>("/auth/totp/setup", { method: "POST" });
      setTotpSetup(result);
    } catch (err) {
      toast.error("Could not start 2FA setup", errorMessage(err));
    } finally {
      setTotpBusy(false);
    }
  }

  async function enableTotp(event: FormEvent) {
    event.preventDefault();
    setTotpBusy(true);
    try {
      await api("/auth/totp/enable", { method: "POST", body: { code: totpCode.trim() } });
      toast.success("Two-factor authentication enabled");
      setTotpSetup(null); setTotpCode("");
      await refresh();
    } catch (err) {
      toast.error("Could not enable 2FA", errorMessage(err));
    } finally {
      setTotpBusy(false);
    }
  }

  async function disableTotp(event: FormEvent) {
    event.preventDefault();
    setTotpBusy(true);
    try {
      await api("/auth/totp/disable", { method: "POST", body: { password: disablePassword } });
      toast.success("Two-factor authentication disabled");
      setDisablePassword("");
      await refresh();
    } catch (err) {
      toast.error("Could not disable 2FA", errorMessage(err));
    } finally {
      setTotpBusy(false);
    }
  }

  if (!user) return null;
  const sessions = sessionsQuery.data?.items ?? [];
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Card>
        <CardHeader title={<span className="inline-flex items-center gap-2"><LockKeyhole size={15} className="text-primary" /> Change password</span>} description="Changing your password signs out every other active session." />
        <form onSubmit={changePassword} className="space-y-4 px-5 pb-5">
          <Field label="Current password"><Input type="password" value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} required autoComplete="current-password" /></Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="New password"><Input type="password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} required minLength={10} autoComplete="new-password" /></Field>
            <Field label="Confirm new password"><Input type="password" value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} required minLength={10} autoComplete="new-password" /></Field>
          </div>
          <div className="flex justify-end"><Button type="submit" variant="primary" loading={changing}>Update password</Button></div>
        </form>
      </Card>

      <Card>
        <CardHeader title="Two-factor authentication (TOTP)" description="Protect your account with an authenticator app." action={<Badge tone={user.totp_enabled ? "success" : "neutral"}>{user.totp_enabled ? "Enabled" : "Not enabled"}</Badge>} />
        <div className="space-y-4 px-5 pb-5">
          {user.totp_enabled ? (
            <form onSubmit={disableTotp} className="space-y-3">
              <p className="text-xs leading-relaxed text-muted">Two-factor authentication is active for {user.email}. Enter your password to disable it.</p>
              <Field label="Confirm your password"><Input type="password" value={disablePassword} onChange={(event) => setDisablePassword(event.target.value)} required autoComplete="current-password" /></Field>
              <div className="flex justify-end"><Button type="submit" variant="danger" loading={totpBusy}>Disable 2FA</Button></div>
            </form>
          ) : totpSetup ? (
            <form onSubmit={enableTotp} className="space-y-3">
              <p className="text-xs leading-relaxed text-muted">Add this secret to your authenticator app (Google Authenticator, 1Password, Authy) and enter the 6-digit code to finish.</p>
              <div className="rounded-lg border border-border bg-background/50 p-3"><p className="text-[10px] uppercase tracking-wider text-muted">Secret</p><code className="mono mt-1 block break-all text-xs">{totpSetup.secret}</code></div>
              <Field label="6-digit verification code"><Input value={totpCode} onChange={(event) => setTotpCode(event.target.value)} inputMode="numeric" maxLength={8} placeholder="123456" required /></Field>
              <div className="flex justify-end gap-2"><Button onClick={() => setTotpSetup(null)}>Cancel</Button><Button type="submit" variant="primary" loading={totpBusy}>Enable 2FA</Button></div>
            </form>
          ) : (
            <div className="space-y-3"><p className="text-xs leading-relaxed text-muted">Add a time-based one-time password as a second factor at sign-in. It works fully offline.</p><Button variant="primary" loading={totpBusy} onClick={() => void startTotp()}><ShieldCheck size={14} /> Set up 2FA</Button></div>
          )}
        </div>
      </Card>

      <Card className="xl:col-span-2">
        <CardHeader title="Active sessions" description="Revoke any session you do not recognize. Signing out of your current session returns you to the login page." />
        <div className="overflow-x-auto px-5 pb-5">
          {sessionsQuery.isLoading ? <Skeleton className="h-24 w-full" /> : (
            <table className="w-full min-w-[680px] text-left text-xs">
              <thead className="border-b border-border text-[11px] uppercase tracking-wider text-muted"><tr><th className="py-2 pr-4 font-medium">Device / IP</th><th className="py-2 pr-4 font-medium">Created</th><th className="py-2 pr-4 font-medium">Last seen</th><th className="py-2 pr-4 font-medium">Expires</th><th className="py-2 font-medium" /></tr></thead>
              <tbody className="divide-y divide-border">
                {sessions.filter((s) => !s.revoked).map((session) => (
                  <tr key={session.id}><td className="max-w-[300px] py-2.5 pr-4"><p className="truncate text-foreground">{session.user_agent || "Unknown client"}</p><p className="mono text-[11px] text-muted">{session.ip_address || "unknown IP"} {session.current && <Badge tone="success" className="ml-1">Current</Badge>}</p></td><td className="py-2.5 pr-4 text-muted">{formatDateTime(session.created_at)}</td><td className="py-2.5 pr-4 text-muted">{session.last_seen_at ? timeAgo(session.last_seen_at) : "—"}</td><td className="py-2.5 pr-4 text-muted">{formatDateTime(session.expires_at)}</td><td className="py-2.5 text-right">{session.current ? <Button size="sm" variant="ghost" onClick={() => void logout()}>Sign out</Button> : <Button size="sm" variant="ghost" onClick={() => void revokeSession(session)}>Revoke</Button>}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </Card>
    </div>
  );
}

function AboutPanel() {
  const { branding } = useApp();
  const { user } = useAuth();
  return (
    <Card className="p-6">
      <div className="flex flex-wrap items-start gap-4">
        <span className="brand-gradient inline-flex h-12 w-12 items-center justify-center rounded-2xl text-white shadow-lg shadow-indigo-500/20"><ShieldCheck size={22} /></span>
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold tracking-tight">{branding.product_name}</h2>
          <p className="mt-1 text-sm text-muted">{branding.tagline}</p>
          <div className="mt-4 grid gap-3 text-xs sm:grid-cols-3">
            {[["Version", "1.0.0"], ["Deployment", "Self-hosted"], ["Signed in as", `${user?.name || ""} · ${user?.role || ""}`]].map(([label, value]) => <div key={label} className="rounded-lg border border-border bg-background/50 p-3"><p className="text-[10px] uppercase tracking-wider text-muted">{label}</p><p className="mt-1 font-medium text-foreground">{value}</p></div>)}
          </div>
          <div className="mt-4 flex flex-wrap gap-2"><a href="/api/docs" target="_blank" rel="noreferrer" className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-elevated px-2.5 text-xs font-medium hover:border-border-strong"><ExternalLink size={13} /> API documentation</a><Link to="/reports" className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-elevated px-2.5 text-xs font-medium hover:border-border-strong"><Download size={13} /> Reports & exports</Link></div>
        </div>
      </div>
    </Card>
  );
}

function NotificationsPanel() {
  return (
    <Card className="p-6">
      <div className="flex items-start gap-4"><span className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-border bg-elevated text-primary"><BellRing size={18} /></span><div><h2 className="text-base font-semibold">Notifications, SMTP, webhooks and quiet hours</h2><p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted">Alert channels (SMTP email and signed webhooks), test buttons, delivery history, quiet hours, cooldowns, and escalation are managed together on the Alerts page.</p><Link to="/alerts" className="mt-4 inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-elevated px-3.5 text-sm font-medium hover:border-border-strong">Open Alerts <ExternalLink size={13} /></Link></div></div>
    </Card>
  );
}

export function SettingsPage() {
  const [tab, setTab] = useState("general");
  const { project } = useApp();
  if (!project) return null;
  return (
    <div>
      <PageHeader title="Settings" description={`Workspace configuration for ${project.name}.`} />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="general">General</TabsTrigger>
          <TabsTrigger value="team">Team</TabsTrigger>
          <TabsTrigger value="security">Security</TabsTrigger>
          <TabsTrigger value="api-keys">API keys</TabsTrigger>
          <TabsTrigger value="notifications">Notifications</TabsTrigger>
          <TabsTrigger value="branding">Branding</TabsTrigger>
          <TabsTrigger value="license">License</TabsTrigger>
          <TabsTrigger value="backup">Backup</TabsTrigger>
          <TabsTrigger value="about">About</TabsTrigger>
        </TabsList>
        <TabsContent value="general"><GeneralPanel key={project.id} /></TabsContent>
        <TabsContent value="team"><TeamPanel /></TabsContent>
        <TabsContent value="security"><SecurityPanel /></TabsContent>
        <TabsContent value="api-keys"><ApiKeysPanel /></TabsContent>
        <TabsContent value="notifications"><NotificationsPanel /></TabsContent>
        <TabsContent value="branding"><BrandingPanel /></TabsContent>
        <TabsContent value="license"><LicensePanel /></TabsContent>
        <TabsContent value="backup"><BackupPanel /></TabsContent>
        <TabsContent value="about"><AboutPanel /></TabsContent>
      </Tabs>
    </div>
  );
}
