export function cn(...inputs: Array<string | false | null | undefined>): string {
  return inputs.filter(Boolean).join(" ");
}

export function formatDateTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

export function formatShortDate(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(date);
}

export function formatTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" }).format(date);
}

export function timeAgo(value?: string | null): string {
  if (!value) return "never";
  const date = new Date(value);
  const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  if (ms >= 100) return `${Math.round(ms)} ms`;
  return `${ms.toFixed(1)} ms`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  if (seconds < 60) return `${Math.floor(seconds)}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${Math.floor(seconds % 60)}s`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat().format(value);
}

export function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "—";
  return `${value.toFixed(digits)}%`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function truncate(value: string, max = 60): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

export function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    healthy: "Healthy",
    operational: "Operational",
    degraded: "Degraded",
    partial_degradation: "Partial degradation",
    down: "Down",
    major_outage: "Major outage",
    outage: "Outage",
    paused: "Paused",
    unknown: "No data",
    ongoing: "Ongoing",
    acknowledged: "Acknowledged",
    resolved: "Resolved",
  };
  return labels[status] || status.replace(/_/g, " ");
}

export function endpointLabel(path: string, method?: string): string {
  return method ? `${method.toUpperCase()} ${path}` : path;
}

export function healthTone(status: string): "success" | "warning" | "danger" | "neutral" | "info" {
  if (["healthy", "operational", "resolved"].includes(status)) return "success";
  if (["degraded", "partial_degradation", "acknowledged"].includes(status)) return "warning";
  if (["down", "major_outage", "outage", "ongoing"].includes(status)) return "danger";
  return "neutral";
}

export function methodTone(method: string): string {
  switch (method.toUpperCase()) {
    case "GET":
      return "border-sky-500/25 bg-sky-500/10 text-sky-600 dark:text-sky-400";
    case "POST":
      return "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400";
    case "PUT":
      return "border-amber-500/25 bg-amber-500/10 text-amber-600 dark:text-amber-400";
    case "PATCH":
      return "border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-400";
    case "DELETE":
      return "border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-400";
    case "HEAD":
      return "border-cyan-500/25 bg-cyan-500/10 text-cyan-600 dark:text-cyan-400";
    default:
      return "border-border bg-elevated text-muted";
  }
}

export function statusCodeTone(code: number | null | undefined): string {
  if (code === null || code === undefined) return "text-muted";
  if (code >= 500) return "text-rose-500";
  if (code >= 400) return "text-amber-500";
  if (code >= 300) return "text-sky-500";
  return "text-emerald-500";
}
