import { useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  BellRing,
  CheckCircle2,
  GitBranch,
  Globe,
  Loader2,
  Mail,
  PartyPopper,
  Radar,
  ShieldCheck,
  Upload,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import {
  baselineTone,
  canAutoActivate,
  changeLabel,
  changeTone,
  defaultSelectedCandidateIds,
  isPendingSelectable,
  needsAuthSetup,
  sourceLabel,
  sourceTone,
} from "../lib/discovery";
import type {
  DiscoveryApplyResponse,
  DiscoveryCandidate,
  DiscoveryRun,
  DiscoverySettings,
  Endpoint,
  Project,
  ScanRun,
} from "../lib/types";
import { Logo } from "../components/Logo";
import { ThemeToggle } from "../components/ThemeToggle";
import { Badge, Button, Card, ConfidenceBadge, CopyButton, Field, Input, MethodBadge, Select, StatusBadge } from "../components/ui";

const STEPS = ["Website URL", "Review APIs", "Base URL & auth", "Email alerts", "Finish"];
const REPO_PROGRESS_MESSAGES = [
  "Cloning the repository safely…",
  "Detecting your stack and frameworks…",
  "Reading API specs and source routes…",
  "Merging, deduplicating and scoring confidence…",
];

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

function normalizeSiteUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  const local = /^(localhost|127\.0\.0\.1|\[::1\])(?::|\/|$)/i.test(trimmed);
  return `${local ? "http" : "https"}://${trimmed}`;
}

function projectNameFromUrl(raw: string): string {
  try {
    const host = new URL(raw).hostname.replace(/^www\./, "");
    return `${host || "Website"} API`;
  } catch {
    return "Website API";
  }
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
  const [sourceMode, setSourceMode] = useState<"url" | "github" | "zip">("url");
  const [siteUrl, setSiteUrl] = useState("");
  const [repoUrl, setRepoUrl] = useState("");
  const [branch, setBranch] = useState("");
  const [token, setToken] = useState("");
  const [projectName, setProjectName] = useState("");
  const [zipFile, setZipFile] = useState<File | null>(null);
  const [progressIndex, setProgressIndex] = useState(0);
  const progressTimer = useRef<number | null>(null);

  // URL discovery flow
  const [discoveryRun, setDiscoveryRun] = useState<DiscoveryRun | null>(null);
  const [discoverySettings, setDiscoverySettings] = useState<DiscoverySettings | null>(null);
  const [discoveryProgress, setDiscoveryProgress] = useState({ message: "Starting discovery", percent: 3 });
  const [discoverySelected, setDiscoverySelected] = useState<Set<string>>(new Set());
  const [discoveryBusy, setDiscoveryBusy] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [expandedCandidateId, setExpandedCandidateId] = useState<string | null>(null);
  const mountedRef = useRef(true);

  // Repository scan flow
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
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!busy || sourceMode === "url") {
      if (progressTimer.current) window.clearInterval(progressTimer.current);
      return;
    }
    setProgressIndex(0);
    progressTimer.current = window.setInterval(() => setProgressIndex((index) => (index + 1) % REPO_PROGRESS_MESSAGES.length), 1200);
    return () => {
      if (progressTimer.current) window.clearInterval(progressTimer.current);
    };
  }, [busy, sourceMode]);

  const stackLabel = useMemo(() => scan?.stack?.filter(Boolean).join(", ") || "No framework detected", [scan]);
  const confidence = (scan?.stats?.confidence ?? {}) as Record<string, number>;
  const authConfigured = authType !== "none";
  const isUrlFlow = sourceMode === "url" && discoveryRun !== null;
  const discoveryCandidates = discoveryRun?.candidates ?? [];
  const scopeVerified = Boolean(discoverySettings?.verified);

  async function loadEndpoints(id: string) {
    setLoadingEndpoints(true);
    try {
      const list = await api<{ items: Endpoint[] }>(`/projects/${id}/endpoints?page_size=500&sort=path`);
      if (mountedRef.current) setEndpoints(list.items);
    } finally {
      if (mountedRef.current) setLoadingEndpoints(false);
    }
  }

  async function waitForDiscovery(runId: string): Promise<DiscoveryRun> {
    for (;;) {
      const run = await api<DiscoveryRun>(`/discovery/runs/${runId}`);
      if (mountedRef.current) {
        setDiscoveryRun(run);
        setDiscoveryProgress({
          message: run.progress?.message || "Discovering APIs",
          percent: run.progress?.percent ?? 50,
        });
      }
      if (["completed", "failed", "cancelled"].includes(run.status)) return run;
      await new Promise((resolve) => window.setTimeout(resolve, 1100));
    }
  }

  async function connectUrl(event: FormEvent) {
    event.preventDefault();
    setError(null);
    const normalized = normalizeSiteUrl(siteUrl);
    if (!normalized) {
      setError("Enter the website URL you want APIMon to discover.");
      return;
    }
    try {
      const parsed = new URL(normalized);
      if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) throw new Error("bad url");
    } catch {
      setError("Website URL must be a valid http(s) address, for example https://your-site.com.");
      return;
    }
    setBusy(true);
    setDiscoveryRun(null);
    setDiscoverySettings(null);
    setDiscoverySelected(new Set());
    setDiscoveryProgress({ message: "Creating your project…", percent: 3 });
    try {
      const created = await api<Project>("/projects", {
        method: "POST",
        body: {
          name: projectName.trim() || projectNameFromUrl(normalized),
          base_url: normalized.replace(/\/$/, ""),
        },
      });
      setProjectId(created.id);
      setBaseUrl(normalized.replace(/\/$/, ""));
      navigate("/onboarding", { replace: true });
      const run = await api<DiscoveryRun>(`/projects/${created.id}/discovery/url`, {
        method: "POST",
        body: { url: normalized, mode: "auto" },
      });
      setDiscoveryRun(run);
      setDiscoveryProgress({
        message: run.progress?.message || "Starting discovery",
        percent: run.progress?.percent ?? 4,
      });
      const settings = await api<DiscoverySettings>(`/projects/${created.id}/discovery/settings`);
      if (mountedRef.current) setDiscoverySettings(settings);
      const finalRun = await waitForDiscovery(run.id);
      const latestSettings = await api<DiscoverySettings>(`/projects/${created.id}/discovery/settings`);
      if (mountedRef.current) setDiscoverySettings(latestSettings);
      await refreshProjects();
      if (finalRun.status !== "completed") {
        throw new Error(finalRun.error || "Discovery did not complete. Check the website URL and try again.");
      }
      setDiscoverySelected(defaultSelectedCandidateIds(finalRun.candidates ?? [], false));
      await loadEndpoints(created.id);
      setStep(2);
    } catch (err) {
      setError(errorMessage(err));
      await refreshProjects();
      navigate("/onboarding", { replace: true });
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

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
    setDiscoveryRun(null);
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
      await loadEndpoints(created.id);
      setStep(2);
    } catch (err) {
      setError(errorMessage(err));
      await refreshProjects();
      navigate("/onboarding", { replace: true });
    } finally {
      setBusy(false);
    }
  }

  async function verifyOnboardingDomain() {
    if (!projectId) return;
    setError(null);
    setVerifying(true);
    try {
      const result = await api<DiscoverySettings>(`/projects/${projectId}/discovery/verify-domain`, { method: "POST" });
      setDiscoverySettings(result);
      if (!result.verified) {
        setError("Verification marker not found yet. Add the meta tag or verification file, then try again.");
        return;
      }
      await rescanFromOnboarding();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setVerifying(false);
    }
  }

  async function rescanFromOnboarding() {
    if (!projectId || !discoveryRun) return;
    setError(null);
    setBusy(true);
    try {
      const run = await api<DiscoveryRun>(`/projects/${projectId}/discovery/url`, {
        method: "POST",
        body: { url: discoveryRun.start_url, mode: "auto" },
      });
      setDiscoveryRun(run);
      const finalRun = await waitForDiscovery(run.id);
      const latestSettings = await api<DiscoverySettings>(`/projects/${projectId}/discovery/settings`);
      if (mountedRef.current) setDiscoverySettings(latestSettings);
      if (finalRun.status !== "completed") throw new Error(finalRun.error || "Discovery did not complete.");
      setDiscoverySelected(defaultSelectedCandidateIds(finalRun.candidates ?? [], authConfigured));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }

  async function applyDiscoveryAndContinue() {
    if (!projectId || !discoveryRun) return;
    setError(null);
    if (discoverySelected.size === 0) {
      setStep(3);
      return;
    }
    setDiscoveryBusy(true);
    try {
      const result = await api<DiscoveryApplyResponse>(`/discovery/runs/${discoveryRun.id}/apply`, {
        method: "POST",
        body: { candidate_ids: Array.from(discoverySelected), activate: true },
      });
      if (result.needs_auth > 0) {
        setError(null);
      }
      await refreshProjects();
      await loadEndpoints(projectId);
      const refreshed = await api<DiscoveryRun>(`/discovery/runs/${discoveryRun.id}`);
      if (mountedRef.current) setDiscoveryRun(refreshed);
      setStep(3);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      if (mountedRef.current) setDiscoveryBusy(false);
    }
  }

  function toggleDiscoveryCandidate(id: string) {
    setDiscoverySelected((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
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

  const finalEndpointCount = endpoints.length || scan?.endpoint_count || discoveryCandidates.filter((item) => item.approval_status === "approved" && item.change_type !== "removed").length;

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
          <StepCard
            title="Find and monitor your APIs"
            description="Paste a website URL and APIMon discovers your public API surface, lets you review it with evidence and confidence, and starts monitoring in one click. Prefer source code? Scan a GitHub repository or upload a ZIP instead."
          >
            <div className="mb-5 inline-flex flex-wrap rounded-lg border border-border bg-background/60 p-1">
              <button type="button" onClick={() => setSourceMode("url")} className={`inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium ${sourceMode === "url" ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"}`}>
                <Globe size={14} /> Website URL
              </button>
              <button type="button" onClick={() => setSourceMode("github")} className={`inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium ${sourceMode === "github" ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"}`}>
                <GitBranch size={14} /> GitHub repository
              </button>
              <button type="button" onClick={() => setSourceMode("zip")} className={`inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium ${sourceMode === "zip" ? "bg-surface text-foreground shadow-sm" : "text-muted hover:text-foreground"}`}>
                <Upload size={14} /> Upload ZIP
              </button>
            </div>

            {sourceMode === "url" ? (
              <form onSubmit={connectUrl} className="space-y-4">
                <Field label="Website URL" hint="APIMon reads OpenAPI/Swagger specs, sitemap/robots, page links and forms, and JavaScript bundles statically. After domain verification it can also render pages in a sandboxed browser and run safe GET/HEAD baseline probes.">
                  <div className="relative">
                    <Globe size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
                    <Input value={siteUrl} onChange={(event) => setSiteUrl(event.target.value)} placeholder="https://your-site.com" autoFocus className="pl-9" />
                  </div>
                </Field>
                <Field label="Project name" hint="Optional — derived from the domain when left blank.">
                  <Input value={projectName} onChange={(event) => setProjectName(event.target.value)} placeholder="Acme Storefront" />
                </Field>
                {busy && (
                  <div className="rounded-xl border border-primary/25 bg-primary/5 p-4">
                    <div className="flex items-center justify-between gap-2.5 text-sm font-medium text-foreground">
                      <span className="flex items-center gap-2.5">
                        <Loader2 size={16} className="animate-spin text-primary" />
                        {discoveryProgress.message}
                      </span>
                      <span className="tabular text-xs text-muted">{discoveryProgress.percent}%</span>
                    </div>
                    <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-border">
                      <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${Math.max(4, discoveryProgress.percent)}%` }} />
                    </div>
                    <p className="mt-2.5 text-[11px] text-muted">Scanning pages, specs and JavaScript bundles. Safe GET/HEAD baselines and browser capture run automatically when allowed.</p>
                  </div>
                )}
                <div className="flex justify-end pt-1">
                  <Button type="submit" variant="primary" loading={busy}>
                    {busy ? "Discovering APIs…" : "Discover APIs"} <Radar size={15} />
                  </Button>
                </div>
              </form>
            ) : (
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
                      {REPO_PROGRESS_MESSAGES[progressIndex]}
                    </div>
                    <div className="mt-3 flex gap-1.5">
                      {REPO_PROGRESS_MESSAGES.map((message, index) => (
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
            )}
          </StepCard>
        )}

        {step === 2 && isUrlFlow && discoveryRun && (
          <StepCard
            title="Review discovered APIs"
            description="Select the endpoints APIMon should monitor. Safe GET/HEAD endpoints start checking automatically; write methods stay paused until explicitly acknowledged. You can refine everything later in Discovery and Endpoints."
          >
            <div className="mb-5 rounded-xl border border-border bg-background/50 p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <Globe size={14} className="shrink-0 text-primary" />
                  <span className="mono truncate text-xs text-foreground">{discoveryRun.start_url}</span>
                  {discoverySettings?.verified ? (
                    <Badge tone="success"><ShieldCheck size={12} /> Domain verified</Badge>
                  ) : (
                    <Badge tone="warning">Verification needed</Badge>
                  )}
                </div>
                {discoverySettings?.verified && (
                  <Button size="sm" variant="ghost" loading={busy} onClick={() => void rescanFromOnboarding()}>
                    <Radar size={13} /> Run full scan again
                  </Button>
                )}
              </div>
              {!scopeVerified && discoverySettings?.verification_instructions && (
                <div className="mt-3 rounded-lg border border-warning/30 bg-warning/10 p-3">
                  <p className="text-xs font-medium text-foreground">Verify domain ownership to unlock monitoring and baseline probes</p>
                  <p className="mt-1 text-[11px] leading-relaxed text-muted">
                    Add this meta tag to your homepage <span className="mono">&lt;head&gt;</span>, or serve the verification file at <span className="mono">{discoverySettings.verification_instructions.file.path}</span>. Then verify — you can re-scan right away for browser capture and safe GET/HEAD baselines.
                  </p>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <code className="mono max-w-full flex-1 overflow-x-auto rounded-md border border-border bg-surface px-2 py-1.5 text-[11px] text-foreground">{discoverySettings.verification_instructions.html_meta.tag}</code>
                    <CopyButton value={discoverySettings.verification_instructions.html_meta.tag} label="Copy tag" />
                    <Button size="sm" variant="primary" loading={verifying} onClick={() => void verifyOnboardingDomain()}>
                      <ShieldCheck size={13} /> Verify domain
                    </Button>
                  </div>
                </div>
              )}
            </div>

            <div className="mb-4 grid gap-3 sm:grid-cols-4">
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Endpoints found</p>
                <p className="mt-1 text-2xl font-semibold tabular">{discoveryRun.discovered_count}</p>
              </div>
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Confidence</p>
                <p className="mt-1.5 text-sm font-medium text-foreground">
                  {discoveryRun.candidate_counts?.by_confidence.high ?? 0} high · {discoveryRun.candidate_counts?.by_confidence.medium ?? 0} medium · {discoveryRun.candidate_counts?.by_confidence.low ?? 0} low
                </p>
              </div>
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">New endpoints</p>
                <p className="mt-1.5 text-sm font-medium text-foreground">{discoveryRun.candidate_counts?.by_change.added ?? 0} new · {discoveryRun.candidate_counts?.by_change.changed ?? 0} changed</p>
              </div>
              <div className="rounded-xl border border-border bg-background/50 p-3.5">
                <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Needs auth</p>
                <p className="mt-1.5 text-sm font-medium text-foreground">{discoveryRun.candidate_counts?.needs_auth ?? 0} endpoints</p>
              </div>
            </div>

            {busy && (
              <div className="mb-4 flex items-center gap-2.5 rounded-xl border border-primary/25 bg-primary/5 px-4 py-3 text-sm font-medium text-foreground">
                <Loader2 size={16} className="animate-spin text-primary" />
                {discoveryProgress.message} <span className="tabular text-xs font-normal text-muted">({discoveryProgress.percent}%)</span>
              </div>
            )}
            {discoveryRun.warnings.length > 0 && (
              <div className="mb-4 rounded-lg border border-warning/25 bg-warning/10 px-3 py-2.5 text-xs text-warning">
                {discoveryRun.warnings.slice(0, 3).map((warning) => <p key={warning}>{warning}</p>)}
              </div>
            )}

            <div className="overflow-hidden rounded-xl border border-border">
              <div className="max-h-[380px] overflow-auto">
                {discoveryCandidates.length === 0 ? (
                  <div className="px-4 py-8 text-center text-sm text-muted">No public API endpoints were found. You can continue and add endpoints manually, or go back and try a different URL.</div>
                ) : (
                  <table className="w-full min-w-[720px] text-left text-xs">
                    <thead className="sticky top-0 bg-elevated text-[11px] uppercase tracking-wider text-muted">
                      <tr>
                        <th className="w-9 px-3 py-2.5" />
                        <th className="px-3 py-2.5 font-medium">Endpoint</th>
                        <th className="px-3 py-2.5 font-medium">Evidence</th>
                        <th className="px-3 py-2.5 font-medium">Confidence</th>
                        <th className="px-3 py-2.5 font-medium">Baseline</th>
                        <th className="px-3 py-2.5 font-medium">Change</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {discoveryCandidates.map((candidate) => (
                        <DiscoveryCandidateRow
                          key={candidate.id}
                          candidate={candidate}
                          selected={discoverySelected.has(candidate.id)}
                          authConfigured={authConfigured}
                          expanded={expandedCandidateId === candidate.id}
                          onToggle={() => toggleDiscoveryCandidate(candidate.id)}
                          onExpand={() => setExpandedCandidateId(expandedCandidateId === candidate.id ? null : candidate.id)}
                        />
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>

            <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
              <span className="text-xs text-muted">
                {discoverySelected.size} selected · safe GET/HEAD checks activate automatically, write methods stay paused.
                {!scopeVerified && " Verify domain ownership to enable activation."}
              </span>
              <div className="flex flex-wrap gap-2">
                <Button onClick={() => setStep(1)}><ArrowLeft size={15} /> Back</Button>
                <Button variant="ghost" onClick={() => setStep(3)}>Skip for now</Button>
                {discoverySelected.size === 0 ? (
                  <Button variant="primary" onClick={() => setStep(3)}>Continue <ArrowRight size={15} /></Button>
                ) : (
                  <Button variant="primary" loading={discoveryBusy} disabled={!scopeVerified} onClick={() => void applyDiscoveryAndContinue()}>
                    Monitor {discoverySelected.size} &amp; continue <ArrowRight size={15} />
                  </Button>
                )}
              </div>
            </div>
          </StepCard>
        )}

        {step === 2 && !isUrlFlow && scan && (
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
              {!baseUrlTouched && !baseUrl && <p className="text-xs text-muted">No base URL hint was found.</p>}
              <Field label="Authentication" hint="Endpoints that returned 401/403 during discovery stay paused until credentials are configured here and checks are resumed.">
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
                  <Button type="submit" variant="primary" loading={busy}>Save &amp; continue <ArrowRight size={15} /></Button>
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
              {finalEndpointCount} endpoints are in the catalog. Active GET and HEAD endpoints begin checking on the scheduler's next pass, and write endpoints or endpoints that need auth stay paused until you opt in.
            </p>
            <div className="mx-auto mt-6 grid max-w-2xl gap-2 text-left sm:grid-cols-3">
              {[
                { icon: Radar, label: "Catalog ready", text: `${finalEndpointCount} endpoints discovered` },
                { icon: ShieldCheck, label: "Safe by default", text: "Write checks paused" },
                { icon: BellRing, label: "Alerting", text: emailEnabled ? "Email channel connected" : "Add channels anytime" },
              ].map(({ icon: Icon, label, text }) => (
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
            Project ID: <span className="mono">{projectId}</span> · Endpoints: {finalEndpointCount}
          </p>
        )}
      </div>
    </div>
  );
}

function DiscoveryCandidateRow({
  candidate,
  selected,
  authConfigured,
  expanded,
  onToggle,
  onExpand,
}: {
  candidate: DiscoveryCandidate;
  selected: boolean;
  authConfigured: boolean;
  expanded: boolean;
  onToggle: () => void;
  onExpand: () => void;
}) {
  const selectable = isPendingSelectable(candidate);
  const authMissing = needsAuthSetup(candidate, authConfigured);
  const baseline = candidate.baseline;
  const autoActivates = canAutoActivate(candidate, authConfigured);
  return (
    <>
      <tr className={selected ? "bg-primary/[0.04]" : "bg-surface"}>
        <td className="px-3 py-2.5 align-top">
          {selectable ? (
            <input
              type="checkbox"
              checked={selected}
              onChange={onToggle}
              aria-label={`Select ${candidate.method} ${candidate.path}`}
              className="mt-0.5 h-3.5 w-3.5 accent-[var(--primary)]"
            />
          ) : (
            <span className="mt-1 block h-1.5 w-1.5 rounded-full bg-border-strong" aria-hidden="true" />
          )}
        </td>
        <td className="px-3 py-2.5 align-top">
          <div className="flex flex-wrap items-center gap-2">
            <MethodBadge method={candidate.method} />
            <span className="mono break-all text-[12px] text-foreground">{candidate.path}</span>
          </div>
          {candidate.description && <p className="mt-1 text-[11px] text-muted">{candidate.description}</p>}
          <div className="mt-1.5 flex flex-wrap items-center gap-1">
            {candidate.approval_status === "pending" && authMissing && <Badge tone="warning">Needs auth</Badge>}
            {candidate.approval_status === "pending" && !candidate.safe_method && <Badge tone="neutral">Write · paused</Badge>}
            {candidate.approval_status === "pending" && candidate.safe_method && autoActivates && <Badge tone="success">Will activate</Badge>}
            {candidate.soft_404 && <Badge tone="warning">Soft-404</Badge>}
          </div>
        </td>
        <td className="px-3 py-2.5 align-top">
          <div className="flex max-w-[180px] flex-wrap gap-1">
            {candidate.sources.map((source) => (
              <Badge key={source} tone={sourceTone(source)}>{sourceLabel(source)}</Badge>
            ))}
          </div>
          <button type="button" onClick={onExpand} className="mt-1 text-[11px] text-muted hover:text-foreground" aria-expanded={expanded}>
            {expanded ? "Hide evidence" : "Evidence"}
          </button>
        </td>
        <td className="px-3 py-2.5 align-top"><ConfidenceBadge confidence={candidate.confidence} /></td>
        <td className="px-3 py-2.5 align-top">
          {baseline && baseline.status_code ? (
            <Badge tone={baselineTone(candidate)}>HTTP {baseline.status_code}</Badge>
          ) : baseline?.error ? (
            <span className="text-[11px] text-danger">{baseline.error}</span>
          ) : (
            <span className="text-[11px] text-muted">Not probed</span>
          )}
        </td>
        <td className="px-3 py-2.5 align-top"><Badge tone={changeTone(candidate.change_type)}>{changeLabel(candidate.change_type)}</Badge></td>
      </tr>
      {expanded && (
        <tr className="bg-background/40">
          <td />
          <td colSpan={5} className="px-3 py-2.5">
            <ul className="space-y-1.5">
              {candidate.evidence.map((entry, index) => (
                <li key={`${entry.source_type}-${index}`} className="rounded-lg border border-border bg-surface p-2 text-[11px]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone={sourceTone(entry.source_type)}>{sourceLabel(entry.source_type)}</Badge>
                    {typeof entry.status_code === "number" && <span className="mono text-[10px] text-muted">HTTP {entry.status_code}</span>}
                    {entry.line && <span className="text-[10px] text-muted">line {entry.line}</span>}
                  </div>
                  {entry.snippet && <pre className="mono mt-1 whitespace-pre-wrap break-all text-[10px] text-foreground">{entry.snippet}</pre>}
                  {entry.source_url && <p className="mono mt-1 truncate text-[10px] text-muted">{entry.source_url}</p>}
                </li>
              ))}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
}
