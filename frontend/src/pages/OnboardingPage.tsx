import { useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, ArrowRight, BellRing, CheckCircle2, GitBranch, Globe, Loader2, Mail, PartyPopper, Radar, ShieldCheck, Upload } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import type { Endpoint, Project, ScanRun } from "../lib/types";
import { Logo } from "../components/Logo";
import { ThemeToggle } from "../components/ThemeToggle";
import { Badge, Button, Card, ConfidenceBadge, Field, Input, MethodBadge, Select, StatusBadge } from "../components/ui";

const STEPS = ["Connect repo", "Review endpoints", "Base URL & auth", "Email alerts", "Finish"];
const PROGRESS_MESSAGES = ["Cloning the repository safely…", "Detecting your stack and frameworks…", "Reading API specs and source routes…", "Merging, deduplicating and scoring confidence…"];

function StepIndicator({ step }: { step: number }) {
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-2" aria-label="Onboarding progress">
      {STEPS.map((label, index) => {
        const number = index + 1;
        const done = number < step;
        const active = number === step;
        return (
          <li key={label} className="flex items-center gap-2">
            <span
              className={`inline-flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-semibold ${
                done ? "border-success/30 bg-success/10 text-success" : active ? "brand-gradient border-transparent text-white" : "border-border bg-surface text-muted"
              }`}
            >
              {done ? <CheckCircle2 size={13} /> : number}
            </span>
            <span className={`text-xs font-medium ${active ? "text-foreground" : "text-muted"} ${index > 0 ? "hidden sm:inline" : ""}`}>{label}</span>
            {index < STEPS.length - 1 && <span className="mx-1 hidden h-px w-6 bg-border sm:inline-block" />}
          </li>
        );
      })}
    </ol>
  );
}

function ErrorBanner({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div role="alert" className="flex items-start gap-2.5 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2.5 text-[13px] text-danger">
      <AlertCircle size={16} className="mt-0.5 shrink-0" />
      <span>{message}</span>
    </div>
  );
}

function StepCard({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <div className="rounded-2xl border border-border bg-surface p-6 shadow-[var(--shadow-card)] sm:p-8">
      <div className="mb-6">
        <h2 className="text-xl font-semibold tracking-tight text-foreground">{title}</h2>
        <p className="mt-1.5 text-[13px] leading-relaxed text-muted">{description}</p>
      </div>
      {children}
    </div>
  );
}

export function OnboardingPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { refreshProjects, branding } = useApp();
  const [step, setStep] = useState(1);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Step 1
  const [sourceMode, setSourceMode] = useState<"github" | "zip">("github");
  const [repoUrl, setRepoUrl] = useState("");
  const [branch, setBranch] = useState("");
  const [token, setToken] = useState("");
  const [projectName, setProjectName] = useState("");
  const [zipFile, setZipFile] = useState<File | null>(null);
  const [progressIndex, setProgressIndex] = useState(0);
  const progressTimer = useRef<number | null>(null);

  // Step 2
  const [scan, setScan] = useState<ScanRun | null>(null);
  const [endpoints, setEndpoints] = useState<Endpoint[]>([]);
  const [loadingEndpoints, setLoadingEndpoints] = useState(false);

  // Step 3
  const [baseUrl, setBaseUrl] = useState("");
  const [authType, setAuthType] = useState<"none" | "bearer" | "api_key" | "basic">("none");
  const [bearerToken, setBearerToken] = useState("");
  const [apiKeyValue, setApiKeyValue] = useState("");
  const [apiKeyHeader, setApiKeyHeader] = useState("X-API-Key");
  const [basicUsername, setBasicUsername] = useState("");
  const [basicPassword, setBasicPassword] = useState("");
  const [baseUrlTouched, setBaseUrlTouched] = useState(false);

  // Step 4
  const [emailEnabled, setEmailEnabled] = useState(false);
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("587");
  const [smtpUsername, setSmtpUsername] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [smtpTls, setSmtpTls] = useState("starttls");
  const [emailFrom, setEmailFrom] = useState("");
  const [emailTo, setEmailTo] = useState("");

  useEffect(() => {
    if (!busy) {
      if (progressTimer.current) window.clearInterval(progressTimer.current);
      return;
    }
    setProgressIndex(0);
    progressTimer.current = window.setInterval(() => setProgressIndex((index) => (index + 1) % PROGRESS_MESSAGES.length), 1200);
    return () => {
      if (progressTimer.current) window.clearInterval(progressTimer.current);
    };
  }, [busy]);

  const stackLabel = useMemo(() => scan?.stack?.filter(Boolean).join(", ") || "No framework detected", [scan]);
  const confidence = (scan?.stats?.confidence ?? {}) as Record<string, number>;

  async function connectRepository(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (sourceMode === "github" && !repoUrl.trim()) {
      setError("Enter a GitHub repository URL.");
      return;
    }
    if (sourceMode === "zip" && !zipFile) {
      setError("Choose a ZIP archive to upload.");
      return;
    }
    if (sourceMode === "zip" && !projectName.trim()) {
      setError("Give the project a name so the uploaded archive has a catalog.");
      return;
    }
    setBusy(true);
    try {
      const created = await api<Project>("/projects", {
        method: "POST",
        body: {
          name: projectName.trim() || undefined,
          repo_url: sourceMode === "github" ? repoUrl.trim() : null,
          default_branch: sourceMode === "github" ? branch.trim() || undefined : undefined,
          github_token: sourceMode === "github" ? token || undefined : undefined,
        },
      });
      setProjectId(created.id);
      navigate("/onboarding", { replace: true });
      let result: ScanRun;
      if (sourceMode === "zip" && zipFile) {
        const formData = new FormData();
        formData.append("file", zipFile);
        result = await api<ScanRun>(`/projects/${created.id}/scans/upload`, { method: "POST", rawBody: formData });
      } else {
        result = await api<ScanRun>(`/projects/${created.id}/scans`, {
          method: "POST",
          body: { source_ref: repoUrl.trim(), branch: branch.trim() || undefined, github_token: token || undefined },
        });
      }
      setScan(result);
      if (result.status === "failed") throw new Error(result.error || "Repository scan failed.");
      const hint = (await api<Project & { base_url?: string | null }>(`/projects/${created.id}`)).base_url;
      setBaseUrl(hint || "");
      await refreshProjects();
      setLoadingEndpoints(true);
      try {
        const list = await api<{ items: Endpoint[] }>(`/projects/${created.id}/endpoints?page_size=500&sort=path`);
        setEndpoints(list.items);
      } finally {
        setLoadingEndpoints(false);
      }
      setStep(2);
    } catch (err) {
      setError(errorMessage(err));
      await refreshProjects();
      navigate("/onboarding", { replace: true });
    } finally {
      setBusy(false);
    }
  }

  async function saveBaseUrl(event: FormEvent) {
    event.preventDefault();
    if (!projectId) return;
    setError(null);
    const trimmed = baseUrl.trim();
    if (trimmed && !/^https?:\/\//i.test(trimmed)) {
      setError("Base URL must start with http:// or https://");
      return;
    }
    let authConfig: Record<string, string> | undefined;
    if (authType === "bearer") {
      if (!bearerToken.trim()) {
        setError("Enter the bearer token or choose another auth type.");
        return;
      }
      authConfig = { token: bearerToken.trim() };
    } else if (authType === "api_key") {
      if (!apiKeyValue.trim()) {
        setError("Enter the API key value or choose another auth type.");
        return;
      }
      authConfig = { name: apiKeyHeader.trim() || "X-API-Key", value: apiKeyValue.trim(), in: "header" };
    } else if (authType === "basic") {
      if (!basicUsername.trim() || !basicPassword) {
        setError("Enter both username and password for basic auth.");
        return;
      }
      authConfig = { username: basicUsername.trim(), password: basicPassword };
    }
    setBusy(true);
    try {
      await api(`/projects/${projectId}`, {
        method: "PATCH",
        body: {
          base_url: trimmed || null,
          auth_type: authType,
          ...(authConfig ? { auth_config: authConfig } : {}),
        },
      });
      setStep(4);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveEmail(event: FormEvent) {
    event.preventDefault();
    if (!projectId) return;
    setError(null);
    if (!emailEnabled) {
      setStep(5);
      return;
    }
    const recipients = emailTo.split(",").map((item) => item.trim()).filter(Boolean);
    if (!smtpHost.trim() || !emailFrom.trim() || recipients.length === 0) {
      setError("SMTP host, from address, and at least one recipient are required to connect email alerts.");
      return;
    }
    setBusy(true);
    try {
      await api(`/projects/${projectId}/alert-channels`, {
        method: "POST",
        body: {
          name: "Email alerts",
          channel_type: "email",
          config: {
            host: smtpHost.trim(),
            port: Number(smtpPort) || 587,
            username: smtpUsername.trim(),
            password: smtpPassword,
            tls_mode: smtpTls,
            from_address: emailFrom.trim(),
            to_addresses: recipients,
          },
        },
      });
      await refreshProjects();
      setStep(5);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function finish() {
    await queryClient.invalidateQueries();
    await refreshProjects();
    navigate("/overview", { replace: true });
  }

  async function enableEndpoint(endpoint: Endpoint) {
    if (!projectId) return;
    try {
      const updated = await api<Endpoint>(`/endpoints/${endpoint.id}`, { method: "PATCH", body: { is_paused: false } });
      setEndpoints((items) => items.map((item) => (item.id === endpoint.id ? updated : item)));
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <div className="relative min-h-screen overflow-hidden bg-background">
      <div className="pointer-events-none absolute inset-0 auth-grid" aria-hidden="true" />
      <div className="pointer-events-none absolute -right-40 -top-52 h-[34rem] w-[34rem] soft-glow opacity-50" aria-hidden="true" />
      <div className="relative mx-auto max-w-5xl px-4 py-6 sm:px-6 sm:py-10">
        <header className="mb-8 flex items-center justify-between">
          <Logo productName={branding.product_name} />
          <div className="flex items-center gap-3">
            <span className="hidden text-xs text-muted sm:inline">First-run setup</span>
            <ThemeToggle compact />
          </div>
        </header>
        <div className="mb-6">
          <StepIndicator step={step} />
        </div>
        <div className="mb-4">
          <ErrorBanner message={error} />
        </div>

        {step === 1 && (
          <StepCard title="Connect your API repository" description="APIMon reads your repository statically — it never runs, imports, installs, or builds anything from it.">
            <div className="mb-5 inline-flex rounded-lg border border-border bg-background/60 p-1">
              <button type="button" onClick={() => setSourceMode("github")} className={`inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium ${sourceMode === "github" ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"}`}>
                <GitBranch size={14} /> GitHub repository
              </button>
              <button type="button" onClick={() => setSourceMode("zip")} className={`inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium ${sourceMode === "zip" ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"}`}>
                <Upload size={14} /> Upload ZIP
              </button>
            </div>
            <form onSubmit={connectRepository} className="space-y-4">
              {sourceMode === "github" ? (
                <>
                  <Field label="GitHub repository URL" hint="Public repositories work without a token. Private repositories need a read-only personal access token.">
                    <Input value={repoUrl} onChange={(event) => setRepoUrl(event.target.value)} placeholder="https://github.com/acme/orders-api" autoFocus />
                  </Field>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field label="Branch or tag" hint="Optional — defaults to the repository default branch.">
                      <Input value={branch} onChange={(event) => setBranch(event.target.value)} placeholder="main" />
                    </Field>
                    <Field label="Personal access token" hint="Encrypted at rest and never shown again.">
                      <Input type="password" value={token} onChange={(event) => setToken(event.target.value)} placeholder="ghp_… (optional)" autoComplete="off" />
                    </Field>
                  </div>
                </>
              ) : (
                <Field label="Repository ZIP archive" hint="Maximum 25 MB. Unsafe paths, symlinks, and zip bombs are rejected.">
                  <Input type="file" accept=".zip,application/zip" onChange={(event) => setZipFile(event.target.files?.[0] ?? null)} className="h-auto py-2 file:mr-3 file:rounded-md file:border-0 file:bg-elevated file:px-2.5 file:py-1 file:text-xs file:text-foreground" />
                </Field>
              )}
              <Field label="Project name" hint="Optional for GitHub scans — we derive it from the repository name.">
                <Input value={projectName} onChange={(event) => setProjectName(event.target.value)} placeholder="Orders API" />
              </Field>
              {busy && (
                <div className="rounded-xl border border-primary/25 bg-primary/5 p-4">
                  <div className="flex items-center gap-2.5 text-sm font-medium text-foreground">
                    <Loader2 size={16} className="animate-spin text-primary" />
                    {PROGRESS_MESSAGES[progressIndex]}
                  </div>
                  <div className="mt-3 flex gap-1.5">
                    {PROGRESS_MESSAGES.map((message, index) => (
                      <span key={message} className={`h-1 flex-1 rounded-full transition-colors ${index <= progressIndex ? "bg-primary" : "bg-border"}`} />
                    ))}
                  </div>
                </div>
              )}
              <div className="flex justify-end pt-1">
                <Button type="submit" variant="primary" loading={busy}>
                  {busy ? "Scanning repository…" : "Scan repository"} <ArrowRight size={15} />
                </Button>
              </div>
            </form>
          </StepCard>
        )}

        {step === 2 && scan && (
          <StepCard title="Review your discovered API catalog" description="Every endpoint is editable later. Write methods (POST, PUT, PATCH, DELETE) start paused until you explicitly acknowledge side effects.">
            <div className="mb-5 grid gap-3 sm:grid-cols-4">
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Endpoints</p>
                <p className="mt-1 text-2xl font-semibold tabular">{scan.endpoint_count}</p>
              </div>
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Confidence</p>
                <p className="mt-1.5 text-sm font-medium text-foreground">{confidence.high ?? 0} high · {confidence.medium ?? 0} medium · {confidence.low ?? 0} low</p>
              </div>
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Stack</p>
                <p className="mt-1.5 truncate text-sm font-medium text-foreground" title={stackLabel}>{stackLabel}</p>
              </div>
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Files scanned</p>
                <p className="mt-1 text-2xl font-semibold tabular">{scan.files_scanned}</p>
              </div>
            </div>
            {scan.warnings.length > 0 && (
              <div className="mb-4 rounded-lg border border-warning/25 bg-warning/10 px-3 py-2.5 text-xs text-warning">
                {scan.warnings.slice(0, 3).map((warning) => <p key={warning}>{warning}</p>)}
              </div>
            )}
            <div className="overflow-hidden rounded-xl border border-border">
              <div className="max-h-[360px] overflow-y-auto">
                {loadingEndpoints ? (
                  <div className="flex items-center justify-center py-10 text-muted"><Loader2 size={18} className="animate-spin" /></div>
                ) : endpoints.length === 0 ? (
                  <div className="px-4 py-8 text-center text-sm text-muted">No endpoints were discovered. You can add endpoints manually after setup.</div>
                ) : (
                  <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 bg-elevated text-[11px] uppercase tracking-wider text-muted">
                      <tr>
                        <th className="px-4 py-2.5 font-medium">Endpoint</th>
                        <th className="px-3 py-2.5 font-medium">Group</th>
                        <th className="px-3 py-2.5 font-medium">Confidence</th>
                        <th className="px-3 py-2.5 font-medium">Active checks</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {endpoints.map((endpoint) => (
                        <tr key={endpoint.id} className="bg-surface">
                          <td className="px-4 py-2.5">
                            <div className="flex items-center gap-2">
                              <MethodBadge method={endpoint.method} />
                              <span className="mono truncate text-foreground">{endpoint.path}</span>
                            </div>
                          </td>
                          <td className="px-3 py-2.5 text-muted">{endpoint.group_name || "root"}</td>
                          <td className="px-3 py-2.5"><ConfidenceBadge confidence={endpoint.confidence} /></td>
                          <td className="px-3 py-2.5">
                            {endpoint.is_paused ? (
                              endpoint.method === "GET" || endpoint.method === "HEAD" ? (
                                <Button size="sm" variant="ghost" onClick={() => void enableEndpoint(endpoint)}>Enable</Button>
                              ) : (
                                <Badge tone="warning">Paused (write)</Badge>
                              )
                            ) : (
                              <StatusBadge status={endpoint.status} />
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
            <div className="mt-5 flex justify-between">
              <span className="text-xs text-muted">{endpoints.filter((e) => !e.is_paused).length} of {endpoints.length} endpoints will start monitoring automatically.</span>
              <Button variant="primary" onClick={() => setStep(3)} disabled={loadingEndpoints}>Continue <ArrowRight size={15} /></Button>
            </div>
          </StepCard>
        )}

        {step === 3 && (
          <StepCard title="Point active checks at your running API" description="Enter the base URL where your API is reachable from this APIMon server, plus optional authentication for check requests.">
            <form onSubmit={saveBaseUrl} className="space-y-4">
              <Field label="Base URL" hint={`Example: https://api.acme.com — discovered endpoints are appended to this URL.${baseUrl ? "" : " You can leave this blank and configure it later."}`}>
                <Input value={baseUrl} onChange={(event) => { setBaseUrl(event.target.value); setBaseUrlTouched(true); }} placeholder="https://api.acme.com" autoFocus />
              </Field>
              {!baseUrlTouched && !baseUrl && <p className="text-xs text-muted">No base URL hint was found in the repository.</p>}
              <Field label="Authentication">
                <Select value={authType} onChange={(event) => setAuthType(event.target.value as typeof authType)}>
                  <option value="none">No authentication</option>
                  <option value="bearer">Bearer token</option>
                  <option value="api_key">API key header</option>
                  <option value="basic">Basic auth</option>
                </Select>
              </Field>
              {authType === "bearer" && (
                <Field label="Bearer token"><Input type="password" value={bearerToken} onChange={(event) => setBearerToken(event.target.value)} autoComplete="off" /></Field>
              )}
              {authType === "api_key" && (
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field label="Header name"><Input value={apiKeyHeader} onChange={(event) => setApiKeyHeader(event.target.value)} /></Field>
                  <Field label="API key"><Input type="password" value={apiKeyValue} onChange={(event) => setApiKeyValue(event.target.value)} autoComplete="off" /></Field>
                </div>
              )}
              {authType === "basic" && (
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field label="Username"><Input value={basicUsername} onChange={(event) => setBasicUsername(event.target.value)} autoComplete="off" /></Field>
                  <Field label="Password"><Input type="password" value={basicPassword} onChange={(event) => setBasicPassword(event.target.value)} autoComplete="off" /></Field>
                </div>
              )}
              <div className="flex items-center justify-between pt-1">
                <Button onClick={() => setStep(2)}><ArrowLeft size={15} /> Back</Button>
                <div className="flex gap-2">
                  <Button variant="ghost" onClick={() => setStep(4)}>Skip for now</Button>
                  <Button type="submit" variant="primary" loading={busy}>Save & continue <ArrowRight size={15} /></Button>
                </div>
              </div>
            </form>
          </StepCard>
        )}

        {step === 4 && (
          <StepCard title="Connect email alerts" description="Optional: add SMTP details so APIMon can email you when an endpoint goes down. You can also add webhooks and more channels later in Alerts.">
            <form onSubmit={saveEmail} className="space-y-4">
              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-border bg-background/50 p-3.5">
                <input type="checkbox" checked={emailEnabled} onChange={(event) => setEmailEnabled(event.target.checked)} className="mt-0.5 h-4 w-4 accent-[var(--primary)]" />
                <span>
                  <span className="flex items-center gap-2 text-sm font-medium text-foreground"><Mail size={14} /> Set up email alerts now</span>
                  <span className="mt-0.5 block text-xs leading-relaxed text-muted">Default down and recovery rules will deliver to this channel automatically.</span>
                </span>
              </label>
              {emailEnabled && (
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field label="SMTP host"><Input value={smtpHost} onChange={(event) => setSmtpHost(event.target.value)} placeholder="smtp.example.com" /></Field>
                  <Field label="Port"><Input type="number" value={smtpPort} onChange={(event) => setSmtpPort(event.target.value)} /></Field>
                  <Field label="Username" hint="Optional"><Input value={smtpUsername} onChange={(event) => setSmtpUsername(event.target.value)} autoComplete="off" /></Field>
                  <Field label="Password" hint="Encrypted at rest"><Input type="password" value={smtpPassword} onChange={(event) => setSmtpPassword(event.target.value)} autoComplete="new-password" /></Field>
                  <Field label="TLS mode">
                    <Select value={smtpTls} onChange={(event) => setSmtpTls(event.target.value)}>
                      <option value="starttls">STARTTLS</option>
                      <option value="ssl">SSL/TLS</option>
                      <option value="none">None (local test servers only)</option>
                    </Select>
                  </Field>
                  <Field label="From address"><Input value={emailFrom} onChange={(event) => setEmailFrom(event.target.value)} placeholder="alerts@example.com" /></Field>
                  <Field label="Recipients" hint="Comma-separated email addresses" className="sm:col-span-2"><Input value={emailTo} onChange={(event) => setEmailTo(event.target.value)} placeholder="oncall@example.com, ops@example.com" /></Field>
                </div>
              )}
              <div className="flex items-center justify-between pt-1">
                <Button onClick={() => setStep(3)}><ArrowLeft size={15} /> Back</Button>
                <div className="flex gap-2">
                  {!emailEnabled && <Button variant="ghost" onClick={() => setStep(5)}>Skip for now</Button>}
                  <Button type="submit" variant="primary" loading={busy}>{emailEnabled ? "Save & finish" : "Continue"} <ArrowRight size={15} /></Button>
                </div>
              </div>
            </form>
          </StepCard>
        )}

        {step === 5 && (
          <Card className="p-8 text-center sm:p-12">
            <span className="brand-gradient mx-auto mb-5 inline-flex h-14 w-14 items-center justify-center rounded-2xl text-white shadow-xl shadow-indigo-500/25">
              <PartyPopper size={26} />
            </span>
            <h2 className="text-2xl font-semibold tracking-tight text-foreground">You're all set</h2>
            <p className="mx-auto mt-2 max-w-xl text-sm leading-relaxed text-muted">
              {scan?.endpoint_count ?? endpoints.length} endpoints from your API are in the catalog. Active GET and HEAD endpoints begin checking on the scheduler's next pass, and write endpoints stay paused until you opt in.
            </p>
            <div className="mx-auto mt-6 grid max-w-2xl gap-2 text-left sm:grid-cols-3">
              {[{ icon: Radar, label: "Catalog ready", text: `${scan?.endpoint_count ?? 0} endpoints discovered` }, { icon: ShieldCheck, label: "Safe by default", text: "Write checks paused" }, { icon: BellRing, label: "Alerting", text: emailEnabled ? "Email channel connected" : "Add channels anytime" }].map(({ icon: Icon, label, text }) => (
                <div key={label} className="rounded-xl border border-border bg-background/50 p-3.5">
                  <Icon size={16} className="text-primary" />
                  <p className="mt-2 text-sm font-medium text-foreground">{label}</p>
                  <p className="mt-0.5 text-xs text-muted">{text}</p>
                </div>
              ))}
            </div>
            <Button variant="primary" size="md" className="mt-7" onClick={() => void finish()}>
              <Globe size={15} /> Open the dashboard
            </Button>
          </Card>
        )}

        {step > 1 && step < 5 && projectId && (
          <p className="mt-4 text-center text-xs text-muted">
            Project ID: <span className="mono">{projectId}</span> · Endpoints: {endpoints.length}
          </p>
        )}
      </div>
    </div>
  );
}
