import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, CheckCircle2, KeyRound, RadioTower, RefreshCw, Send, Timer, TriangleAlert, Waypoints } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from "recharts";
import { api, errorMessage } from "../lib/api";
import { useApp } from "../lib/app-context";
import { formatMs, formatNumber, formatPercent, formatShortDate, formatTime, timeAgo } from "../lib/format";
import type { MetricPoint } from "../lib/types";
import { useToast } from "../components/Toast";
import { Badge, Button, Card, CardHeader, CopyButton, EmptyState, ErrorState, MethodBadge, PageHeader, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui";

interface RealtimeRoute {
  method: string;
  path: string;
  count: number;
  error_rate: number;
  avg_ms: number;
  p95_ms: number;
  endpoint_id: string | null;
}

interface SdkClient {
  id: string;
  name: string;
  language: string;
  framework: string | null;
  sdk_version: string | null;
  sampling_rate: number;
  last_seen_at: string | null;
  connected: boolean;
}

interface RealtimeOverview {
  range: { range: string; start: string; end: string; resolution: string };
  summary: { count: number; rpm: number; error_rate: number; avg_ms: number; p95_ms: number };
  series: MetricPoint[];
  routes: RealtimeRoute[];
  sdk_clients: SdkClient[];
  coverage: { routes_without_checks: RealtimeRoute[]; checks_without_traffic: Array<{ endpoint_id: string; method: string; path: string }> };
  ingest_url: string;
}

function snippetFor(language: "python" | "node" | "php" | "laravel", ingestUrl: string, apiKey: string): string {
  if (language === "python") {
    return `pip install "git+https://github.com/Athaher-Sayem/API_MONITORING.git#subdirectory=sdks/python"\n\nfrom fastapi import FastAPI\nfrom apimon_sdk import APIMonMiddleware\n\napp = FastAPI()\napp.add_middleware(\n    APIMonMiddleware,\n    api_key="${apiKey}",\n    endpoint="${ingestUrl}",\n    app_name="orders-api",\n    sampling_rate=1.0,\n)`;
  }
  if (language === "node") {
    return `git clone https://github.com/Athaher-Sayem/API_MONITORING.git\nnpm install ./API_MONITORING/sdks/node\n\nconst express = require("express");\nconst { apimonMiddleware } = require("@apimon/sdk");\n\nconst app = express();\napp.use(apimonMiddleware({\n  apiKey: "${apiKey}",\n  endpoint: "${ingestUrl}",\n  appName: "orders-api",\n  samplingRate: 1.0,\n}));`;
  }
  if (language === "php") {
    return `require __DIR__ . '/apimon.php';\n\napimon_install([\n    'api_key' => "${apiKey}",\n    'endpoint' => "${ingestUrl}",\n    'app_name' => "my-php-app",\n    'sampling_rate' => 1.0,\n]);`;
  }
  return `git clone https://github.com/Athaher-Sayem/API_MONITORING.git\ncomposer config repositories.apimon path ./API_MONITORING/sdks/php/laravel\ncomposer require "apimon/laravel:*@dev"\n\n// config/apimon.php\nreturn [\n    'api_key' => env('APIMON_API_KEY', '${apiKey}'),\n    'endpoint' => '${ingestUrl}',\n    'app_name' => 'orders-api',\n    'sampling_rate' => 1.0,\n];\n\n// The service provider registers the middleware automatically.`;
}

function isLocalIngestUrl(url: string): boolean {
  try {
    const hostname = new URL(url).hostname.toLowerCase();
    return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1" || hostname === "[::1]" || hostname === "0.0.0.0";
  } catch {
    return false;
  }
}

export function RealTrafficPage() {
  const { project, rangeQuery, timeRange } = useApp();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [language, setLanguage] = useState<"python" | "node" | "php" | "laravel">("python");
  const [apiKey, setApiKey] = useState<string | null>(null);
  const [generatingKey, setGeneratingKey] = useState(false);

  const overviewQuery = useQuery({
    queryKey: ["real-traffic", project?.id, rangeQuery],
    queryFn: () => api<RealtimeOverview>(`/projects/${project!.id}/real-traffic/overview?${rangeQuery}`),
    enabled: Boolean(project),
    retry: false,
  });

  async function generateKey() {
    if (!project) return;
    setGeneratingKey(true);
    try {
      const created = await api<{ raw_key: string; prefix: string }>(`/projects/${project.id}/api-keys`, { method: "POST", body: { name: "SDK quick start key", kind: "sdk", scopes: ["ingest:write"] } });
      setApiKey(created.raw_key);
      toast.success("SDK key created", "Copy it now — raw keys are only shown once.");
      await queryClient.invalidateQueries({ queryKey: ["api-keys", project.id] });
    } catch (err) {
      toast.error("Could not create SDK key", errorMessage(err));
    } finally {
      setGeneratingKey(false);
    }
  }

  if (!project) return null;
  const data = overviewQuery.data;
  const hasTraffic = (data?.summary.count ?? 0) > 0;
  const shownKey = apiKey || "YOUR_PROJECT_API_KEY";
  const ingestUrl = data?.ingest_url || `${window.location.origin}/ingest/v1/batch`;

  return (
    <div>
      <PageHeader
        title="Real Traffic"
        description="Observe live requests captured by the APIMon SDKs inside your applications. Route patterns only — raw URLs are never collected."
        actions={<Button size="sm" variant="secondary" loading={overviewQuery.isFetching} onClick={() => void overviewQuery.refetch()}><RefreshCw size={13} /> Refresh</Button>}
      />

      {overviewQuery.isLoading ? (
        <div className="space-y-4"><div className="grid gap-3 sm:grid-cols-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-24" />)}</div><Skeleton className="h-72 w-full" /></div>
      ) : overviewQuery.isError ? (
        <ErrorState message={errorMessage(overviewQuery.error)} onRetry={() => void overviewQuery.refetch()} />
      ) : !data ? null : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {[
              { label: "Requests", value: formatNumber(data.summary.count), sub: `Last ${timeRange === "custom" ? "custom range" : timeRange}`, icon: Activity },
              { label: "Requests / minute", value: data.summary.rpm.toFixed(1), sub: "Average in range", icon: Send },
              { label: "Error rate", value: formatPercent(data.summary.error_rate, 2), sub: "4xx and 5xx responses", icon: TriangleAlert, warn: data.summary.error_rate > 1 },
              { label: "Avg / p95 latency", value: `${formatMs(data.summary.avg_ms)} / ${formatMs(data.summary.p95_ms)}`, sub: "Observed in your apps", icon: Timer },
            ].map(({ label, value, sub, icon: Icon, warn }) => (
              <Card key={label} className="p-4"><div className="flex items-start justify-between"><div><p className="text-[11px] font-medium uppercase tracking-[0.1em] text-muted">{label}</p><p className={`mt-1.5 text-xl font-semibold tabular tracking-tight ${warn ? "text-warning" : ""}`}>{value}</p></div><span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-elevated text-primary"><Icon size={15} /></span></div><p className="mt-1.5 text-[11px] text-muted">{sub}</p></Card>
            ))}
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <Card className="xl:col-span-2">
              <CardHeader title="Real requests over time" description="Volume captured from SDK batches, bucketed by rollup resolution." />
              <div className="h-[260px] px-3 pb-4">
                {data.series.length === 0 ? <EmptyState icon={<RadioTower size={18} />} title="No real traffic yet" description="Install an SDK in your app using the snippets on this page. Captured requests appear here within seconds." /> : (
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={data.series} margin={{ top: 8, right: 12, left: -18, bottom: 0 }}>
                      <defs><linearGradient id="rtFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="var(--primary)" stopOpacity={0.3} /><stop offset="100%" stopColor="var(--primary)" stopOpacity={0.02} /></linearGradient></defs>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                      <XAxis dataKey="timestamp" tickFormatter={(value: string) => (data.range.resolution === "1d" ? formatShortDate(value) : formatTime(value))} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} minTickGap={24} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "var(--muted)" }} axisLine={false} tickLine={false} width={44} />
                      <ChartTooltip contentStyle={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 10, fontSize: 12 }} labelFormatter={(value) => formatShortDate(String(value)) + " " + formatTime(String(value))} />
                      <Area type="monotone" dataKey="count" name="Requests" stroke="var(--primary)" strokeWidth={2} fill="url(#rtFill)" isAnimationActive={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                )}
              </div>
            </Card>

            <Card>
              <CardHeader title="SDK connection status" description="Apps that recently sent batches to APIMon." />
              <div className="px-5 pb-5">
                {data.sdk_clients.length === 0 ? <EmptyState icon={<RadioTower size={18} />} title="No SDKs connected" description="Add a snippet to your app to see it here." className="py-6" /> : (
                  <ul className="space-y-2.5">
                    {data.sdk_clients.map((client) => (
                      <li key={client.id} className="rounded-xl border border-border bg-background/40 p-3">
                        <div className="flex items-center gap-2"><span className={`inline-block h-2 w-2 rounded-full ${client.connected ? "bg-success" : "bg-muted"}`} /><p className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">{client.name}</p><Badge tone={client.connected ? "success" : "neutral"}>{client.connected ? "Connected" : "Stale"}</Badge></div>
                        <p className="mt-1.5 text-[11px] text-muted">{client.language}{client.framework ? ` · ${client.framework}` : ""}{client.sdk_version ? ` · v${client.sdk_version}` : ""} · sampling {Math.round(client.sampling_rate * 100)}%</p>
                        <p className="mt-0.5 text-[11px] text-muted">Last seen {client.last_seen_at ? timeAgo(client.last_seen_at) : "never"}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </Card>
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <Card className="overflow-hidden xl:col-span-2">
              <CardHeader title="Top routes by real traffic" description="Route patterns captured by SDK middleware, with latency and error leaders." />
              {data.routes.length === 0 ? <EmptyState icon={<Waypoints size={18} />} title="No routes observed yet" description="Once your app sends real-traffic batches, its routes appear here." /> : (
                <div className="overflow-x-auto border-t border-border">
                  <table className="w-full min-w-[620px] text-left text-xs">
                    <thead className="border-b border-border bg-elevated/50 text-[11px] uppercase tracking-wider text-muted"><tr><th className="px-4 py-2.5 font-medium">Route</th><th className="px-4 py-2.5 font-medium">Requests</th><th className="px-4 py-2.5 font-medium">Error rate</th><th className="px-4 py-2.5 font-medium">Avg</th><th className="px-4 py-2.5 font-medium">p95</th><th className="px-4 py-2.5 font-medium">Active check</th></tr></thead>
                    <tbody className="divide-y divide-border">
                      {data.routes.map((route) => (
                        <tr key={`${route.method}-${route.path}`} className="hover:bg-elevated/30">
                          <td className="max-w-[300px] px-4 py-2.5"><div className="flex items-center gap-2"><MethodBadge method={route.method} /><span className="mono truncate text-foreground">{route.path}</span></div></td>
                          <td className="px-4 py-2.5 tabular">{formatNumber(route.count)}</td>
                          <td className={`px-4 py-2.5 tabular ${route.error_rate > 1 ? "text-danger" : "text-muted"}`}>{formatPercent(route.error_rate, 2)}</td>
                          <td className="px-4 py-2.5 tabular">{formatMs(route.avg_ms)}</td>
                          <td className="px-4 py-2.5 tabular">{formatMs(route.p95_ms)}</td>
                          <td className="px-4 py-2.5">{route.endpoint_id ? <Link to={`/endpoints/${route.endpoint_id}`} className="text-primary hover:underline">Covered</Link> : <Badge tone="warning">No active check</Badge>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>

            <Card>
              <CardHeader title="Coverage gaps" description="Routes seen in traffic without an active check, and active checks with no real traffic." />
              <div className="space-y-4 px-5 pb-5">
                <div>
                  <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Real traffic without active check</p>
                  {data.coverage.routes_without_checks.length === 0 ? <p className="text-xs text-muted">None — every route with real traffic has an active check.</p> : (
                    <ul className="space-y-1.5">{data.coverage.routes_without_checks.slice(0, 6).map((route) => <li key={`${route.method}-${route.path}`} className="flex items-center gap-2 text-xs"><MethodBadge method={route.method} /><span className="mono truncate">{route.path}</span><span className="ml-auto tabular text-muted">{formatNumber(route.count)}</span></li>)}</ul>
                  )}
                </div>
                <div className="border-t border-border pt-4">
                  <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Active checks without real traffic</p>
                  {data.coverage.checks_without_traffic.length === 0 ? <p className="text-xs text-muted">None — all active checks have real traffic.</p> : (
                    <ul className="space-y-1.5">{data.coverage.checks_without_traffic.slice(0, 6).map((endpoint) => <li key={endpoint.endpoint_id}><Link to={`/endpoints/${endpoint.endpoint_id}`} className="flex items-center gap-2 text-xs hover:text-primary"><MethodBadge method={endpoint.method} /><span className="mono truncate">{endpoint.path}</span></Link></li>)}</ul>
                  )}
                </div>
              </div>
            </Card>
          </div>

          <Card>
            <CardHeader
              title="Install the SDK in your app"
              description="Non-blocking in-memory queue, batched async delivery, bounded memory, redaction on by default, and silent failure if APIMon is unreachable."
              action={!apiKey ? <Button size="sm" variant="primary" loading={generatingKey} onClick={() => void generateKey()}><KeyRound size={13} /> Generate SDK key</Button> : <Badge tone="success"><CheckCircle2 size={11} /> Key ready</Badge>}
            />
            <div className="px-5 pb-5">
              {!hasTraffic && (
                <div className="mb-4 flex items-start gap-2.5 rounded-lg border border-primary/25 bg-primary/5 px-3 py-2.5 text-xs leading-relaxed text-muted"><RadioTower size={15} className="mt-0.5 shrink-0 text-primary" /><span>Your project is waiting for its first real-traffic batch. Generate a key, add the SDK to <strong className="font-medium text-foreground">your application server</strong> using the snippet below, and requests appear here within seconds. Headers and bodies are never captured unless you explicitly enable them.</span></div>
              )}
              {isLocalIngestUrl(ingestUrl) && (
                <div className="mb-4 flex items-start gap-2.5 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2.5 text-xs leading-relaxed text-warning">
                  <TriangleAlert size={15} className="mt-0.5 shrink-0" />
                  <span>
                    This ingest URL points to <span className="mono">{new URL(ingestUrl).host}</span>. Only apps running on this machine can send traffic to it.
                    If your app is hosted on another server, expose APIMon at a public HTTPS URL, set <span className="mono">APIMON_BASE_URL</span> to it, and restart APIMon so the snippet updates.
                  </span>
                </div>
              )}
              <Tabs value={language} onValueChange={(value) => setLanguage(value as typeof language)}>
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <TabsList><TabsTrigger value="python">Python</TabsTrigger><TabsTrigger value="node">Node.js</TabsTrigger><TabsTrigger value="php">Plain PHP</TabsTrigger><TabsTrigger value="laravel">Laravel</TabsTrigger></TabsList>
                  <div className="flex items-center gap-2">
                    <span className="mono rounded-md border border-border bg-background/60 px-2 py-1 text-[11px] text-muted">{ingestUrl}</span>
                    <CopyButton value={ingestUrl} label="Copy URL" />
                  </div>
                </div>
                {(["python", "node", "php", "laravel"] as const).map((lang) => (
                  <TabsContent key={lang} value={lang}>
                    {lang === "php" && (
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-background/50 px-3 py-2 text-[11px] text-muted">
                        <span>Single file, no Composer required. Copy <span className="mono">apimon.php</span> next to your PHP API script, then add the snippet near the top.</span>
                        <a href="/api/v1/sdks/php/apimon.php" download="apimon.php" className="inline-flex h-7 items-center rounded-lg border border-primary/30 bg-primary/10 px-2.5 text-xs font-medium text-primary hover:bg-primary/15">
                          Download apimon.php
                        </a>
                      </div>
                    )}
                    <div className="relative rounded-xl border border-border bg-background/70">
                      <div className="absolute right-2 top-2"><CopyButton value={snippetFor(lang, ingestUrl, shownKey)} label="Copy snippet" /></div>
                      <pre className="mono overflow-x-auto p-4 pt-11 text-[12px] leading-relaxed text-foreground">{snippetFor(lang, ingestUrl, shownKey)}</pre>
                    </div>
                    {!apiKey && <p className="mt-2 text-[11px] text-muted">The snippet uses a placeholder key. Click “Generate SDK key” to create a real project key (shown once).</p>}
                  </TabsContent>
                ))}
              </Tabs>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
