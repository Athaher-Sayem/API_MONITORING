import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Clock, Loader2, ShieldCheck } from "lucide-react";
import { useEffect } from "react";
import { useParams } from "react-router-dom";

interface PublicStatusDay {
  date: string;
  uptime_percent: number | null;
  status: "operational" | "degraded" | "outage" | "no_data";
}

interface PublicStatusPayload {
  project: { id: string; name: string };
  overall_status: "operational" | "partial_degradation" | "major_outage";
  services: Array<{ id: string; name: string; status: "operational" | "degraded" | "outage"; uptime_percent: number | null; endpoint_count: number; days: PublicStatusDay[] }>;
  incidents: Array<{ id: string; title: string; status: string; severity: string; started_at: string; ended_at: string | null; duration_seconds: number; affected_endpoints: string[] }>;
  generated_at: string;
  branding: { product_name: string; accent: string; accent_2: string; powered_by: boolean; logo_url: string | null; favicon_url: string | null };
}

const BAR_COLORS: Record<string, string> = {
  operational: "bg-emerald-500",
  degraded: "bg-amber-500",
  outage: "bg-rose-500",
  no_data: "bg-slate-400/35",
};

function formatDuration(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(value));
}

export function PublicStatusPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const query = useQuery({
    queryKey: ["public-status", projectId],
    queryFn: async () => {
      const response = await fetch(`/api/v1/public/status/${projectId}`);
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        throw new Error(data?.error?.message || "This status page is unavailable.");
      }
      return (await response.json()) as PublicStatusPayload;
    },
    retry: false,
    refetchInterval: 30_000,
  });

  const data = query.data;
  useEffect(() => {
    if (!data) return;
    document.documentElement.style.setProperty("--primary", data.branding.accent);
    document.documentElement.style.setProperty("--primary-2", data.branding.accent_2);
    document.title = `${data.project.name} · Status`;
    if (data.branding.favicon_url) {
      const link = document.querySelector<HTMLLinkElement>("link[rel='icon']") || document.head.appendChild(document.createElement("link"));
      link.rel = "icon";
      link.href = data.branding.favicon_url;
    }
  }, [data]);

  if (query.isLoading) {
    return <div className="flex min-h-screen items-center justify-center bg-background text-muted"><Loader2 size={20} className="animate-spin" /></div>;
  }
  if (query.isError || !data) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background px-6 text-center">
        <span className="inline-flex h-12 w-12 items-center justify-center rounded-2xl border border-border bg-surface text-muted"><ShieldCheck size={22} /></span>
        <h1 className="text-xl font-semibold tracking-tight">Status page unavailable</h1>
        <p className="max-w-md text-sm text-muted">{query.error instanceof Error ? query.error.message : "The owner has not enabled this status page."}</p>
      </div>
    );
  }

  const tone = data.overall_status === "operational" ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-500" : data.overall_status === "partial_degradation" ? "border-amber-500/30 bg-amber-500/10 text-amber-500" : "border-rose-500/30 bg-rose-500/10 text-rose-500";
  const StatusIcon = data.overall_status === "operational" ? CheckCircle2 : AlertTriangle;
  const title = data.overall_status === "operational" ? "All systems operational" : data.overall_status === "partial_degradation" ? "Partial degradation" : "Major outage";
  const subtitle = data.overall_status === "operational" ? "All monitored services are responding normally." : data.overall_status === "partial_degradation" ? "Some services are experiencing degraded performance." : "One or more services are currently experiencing an outage.";

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border bg-surface/70 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-4xl items-center justify-between px-5">
          <div className="flex items-center gap-2.5">
            {data.branding.logo_url ? <img src={data.branding.logo_url} alt="" className="h-8 max-w-[130px] object-contain" /> : <span className="brand-gradient inline-flex h-8 w-8 items-center justify-center rounded-lg text-white"><ShieldCheck size={16} /></span>}
            <div><p className="text-sm font-semibold tracking-tight">{data.project.name}</p><p className="text-[11px] text-muted">{data.branding.product_name} status page</p></div>
          </div>
          <span className="inline-flex items-center gap-2 text-[11px] text-muted"><span className="live-dot inline-block h-1.5 w-1.5 rounded-full bg-emerald-500 text-emerald-500" /> Updated {new Date(data.generated_at).toLocaleTimeString()}</span>
        </div>
      </header>
      <main className="mx-auto max-w-4xl space-y-6 px-5 py-8 sm:py-10">
        <div className={`flex items-start gap-3 rounded-2xl border p-5 ${tone}`}>
          <StatusIcon size={22} className="mt-0.5 shrink-0" />
          <div><h1 className="text-lg font-semibold">{title}</h1><p className="mt-1 text-sm opacity-85">{subtitle}</p></div>
        </div>

        <div className="space-y-4">
          {data.services.map((service) => (
            <section key={service.id} className="rounded-2xl border border-border bg-surface p-5 shadow-[var(--shadow-card)]">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-[15px] font-semibold">{service.name}</h2><p className="mt-0.5 text-xs text-muted">{service.endpoint_count} monitored endpoint{service.endpoint_count === 1 ? "" : "s"}</p></div>
                <div className="flex items-center gap-3">
                  <span className={`inline-flex items-center gap-1.5 text-xs font-medium ${service.status === "operational" ? "text-emerald-500" : service.status === "degraded" ? "text-amber-500" : "text-rose-500"}`}><span className={`h-2 w-2 rounded-full ${service.status === "operational" ? "bg-emerald-500" : service.status === "degraded" ? "bg-amber-500" : "bg-rose-500"}`} />{service.status === "operational" ? "Operational" : service.status === "degraded" ? "Degraded" : "Outage"}</span>
                  <span className="text-xs tabular text-muted">{service.uptime_percent === null ? "No uptime data" : `${service.uptime_percent.toFixed(2)}% uptime (90d)`}</span>
                </div>
              </div>
              <div className="flex h-11 items-end gap-[3px]">
                {service.days.map((day) => (
                  <span key={day.date} title={`${day.date}: ${day.uptime_percent === null ? "no data" : `${day.uptime_percent.toFixed(2)}% uptime`}`} className={`min-w-[2px] flex-1 rounded-[2px] ${BAR_COLORS[day.status]}`} style={{ height: day.uptime_percent === null ? "38%" : day.status === "operational" ? "100%" : day.status === "degraded" ? "72%" : "45%" }} />
                ))}
              </div>
              <div className="mt-1.5 flex justify-between text-[10px] text-muted"><span>90 days ago</span><span>Today</span></div>
            </section>
          ))}
        </div>

        <section className="rounded-2xl border border-border bg-surface p-5 shadow-[var(--shadow-card)]">
          <h2 className="mb-3 text-[15px] font-semibold">Incident history</h2>
          {data.incidents.length === 0 ? (
            <p className="rounded-xl border border-dashed border-border px-4 py-6 text-center text-sm text-muted">No incidents have been recorded.</p>
          ) : (
            <ul className="divide-y divide-border">
              {data.incidents.map((incident) => (
                <li key={incident.id} className="flex flex-wrap items-start gap-3 py-3.5 first:pt-0 last:pb-0">
                  <span className={`mt-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full ${incident.status === "resolved" ? "bg-emerald-500/10 text-emerald-500" : "bg-rose-500/10 text-rose-500"}`}>{incident.status === "resolved" ? <CheckCircle2 size={13} /> : <AlertTriangle size={13} />}</span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2"><p className="text-sm font-medium">{incident.title}</p><span className={`rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${incident.status === "resolved" ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-500" : "border-rose-500/25 bg-rose-500/10 text-rose-500"}`}>{incident.status === "resolved" ? "Resolved" : incident.status}</span></div>
                    <p className="mt-1 text-xs text-muted">{formatDate(incident.started_at)}{incident.ended_at ? ` → ${formatDate(incident.ended_at)}` : " → ongoing"} · <Clock size={11} className="inline" /> {formatDuration(incident.duration_seconds)}</p>
                    {incident.affected_endpoints.length > 0 && <div className="mt-1.5 flex flex-wrap gap-1.5">{incident.affected_endpoints.map((endpoint) => <span key={endpoint} className="mono rounded border border-border bg-background/50 px-1.5 py-0.5 text-[10px] text-muted">{endpoint}</span>)}</div>}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <footer className="flex flex-wrap items-center justify-between gap-2 pb-6 text-xs text-muted">
          <span>© {new Date().getFullYear()} {data.project.name}</span>
          {data.branding.powered_by && <span>Powered by {data.branding.product_name}</span>}
        </footer>
      </main>
    </div>
  );
}
