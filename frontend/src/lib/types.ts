export interface Project {
  id: string;
  name: string;
  repo_url: string | null;
  repo_provider: string | null;
  default_branch: string | null;
  base_url: string | null;
  auth_type: "none" | "bearer" | "api_key" | "basic";
  auth_configured: boolean;
  github_token_configured: boolean;
  is_demo: boolean;
  endpoint_count: number;
  service_count: number;
  open_incident_count: number;
  webhook_url: string;
  webhook_secret?: string;
  created_at: string;
  updated_at: string;
}

export interface Endpoint {
  id: string;
  project_id: string;
  service_id: string;
  service_name: string | null;
  group_id: string | null;
  group_name: string | null;
  method: string;
  path: string;
  name: string | null;
  description: string | null;
  auth_required: boolean | null;
  source_file: string | null;
  source_line: number | null;
  framework: string | null;
  confidence: "high" | "medium" | "low";
  tags: string[];
  parameters: Array<{ name: string; in?: string; required?: boolean; type?: string }>;
  related_tables: string[];
  source_origin: string;
  is_manual: boolean;
  is_paused: boolean;
  status: string;
  url_override: string | null;
  query_params: Record<string, unknown>;
  body_template: string | null;
  timeout_s: number;
  interval_s: number;
  expected_status: number[];
  assertions: Array<{ type: string; value?: unknown; path?: string }>;
  max_latency_ms: number | null;
  follow_redirects: boolean;
  region_label: string;
  safety_acknowledged: boolean;
  headers_configured: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status_code: number | null;
  last_latency_ms: number | null;
  last_checked_at: string | null;
  consecutive_failures: number;
  consecutive_successes: number;
  created_at: string;
  updated_at: string;
}

export interface MetricPoint {
  timestamp: string;
  count: number;
  success_count: number;
  error_count: number;
  min_ms: number;
  max_ms: number;
  avg_ms: number;
  p50_ms: number;
  p90_ms: number;
  p95_ms: number;
  p99_ms: number;
  status_2xx: number;
  status_3xx: number;
  status_4xx: number;
  status_5xx: number;
  timeout_count: number;
  network_error_count: number;
}

export interface MetricSummary {
  count: number;
  success_count: number;
  error_count: number;
  error_rate: number;
  uptime_percent: number;
  avg_ms: number;
  min_ms: number;
  max_ms: number;
  p50_ms: number;
  p90_ms: number;
  p95_ms: number;
  p99_ms: number;
  status_2xx: number;
  status_3xx: number;
  status_4xx: number;
  status_5xx: number;
  timeout_count: number;
  network_error_count: number;
  apdex: number;
  anomaly?: boolean;
}

export interface EndpointOverviewRow {
  endpoint_id: string;
  method: string;
  path: string;
  name: string | null;
  service_name: string | null;
  is_paused: boolean;
  health: string;
  last_status_code: number | null;
  last_latency_ms: number | null;
  last_checked_at: string | null;
  count: number;
  error_count: number;
  error_rate: number;
  uptime_percent: number;
  avg_ms: number;
  p95_ms: number;
}

export interface ProjectOverview {
  range: { range: string; start: string; end: string; resolution: string };
  resolution: string;
  status: "operational" | "partial_degradation" | "major_outage";
  status_counts: { total: number; healthy: number; degraded: number; down: number; paused: number; unknown: number };
  open_incidents: number;
  summary: MetricSummary;
  previous: MetricSummary;
  deltas: { uptime_percent: number; avg_ms: number | null; p95_ms: number | null; count: number | null; error_rate: number };
  series: MetricPoint[];
  slowest: EndpointOverviewRow[];
  most_failing: EndpointOverviewRow[];
  status_distribution: { "2xx": number; "3xx": number; "4xx": number; "5xx": number; timeout: number; network_error: number };
  endpoints: Array<{
    endpoint_id: string;
    method: string;
    path: string;
    name: string | null;
    service_name: string | null;
    group_id: string | null;
    is_paused: boolean;
    health: string;
    last_status_code: number | null;
    last_latency_ms: number | null;
    last_checked_at: string | null;
    count: number;
    avg_ms: number;
    p95_ms: number;
    uptime_percent: number;
    error_rate: number;
    error_count: number;
  }>;
}

export interface CheckResult {
  id: string;
  endpoint_id: string;
  source: string;
  checked_at: string;
  total_ms: number;
  timings: { dns_ms: number | null; connect_ms: number | null; tls_ms: number | null; ttfb_ms: number | null; transfer_ms: number | null };
  status_code: number | null;
  response_size: number | null;
  error_type: string | null;
  error_message: string | null;
  assertion_failures: string[];
  response_headers: Record<string, string>;
  body_snippet: string | null;
  request_method: string;
  request_path: string | null;
  ssl_expires_at: string | null;
  in_maintenance: boolean;
}

export interface IncidentEndpointRef {
  endpoint_id: string;
  method: string;
  path: string;
  name: string | null;
  service_id: string;
  first_failure_at: string;
  recovered_at: string | null;
  error_types: string[];
}

export interface Incident {
  id: string;
  project_id: string;
  service_id: string | null;
  parent_id: string | null;
  title: string;
  description: string | null;
  status: "ongoing" | "acknowledged" | "resolved";
  severity: "info" | "warning" | "critical";
  is_group: boolean;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
  acknowledged_at: string | null;
  resolved_at: string | null;
  muted_until: string | null;
  is_muted: boolean;
  endpoint_count: number;
  endpoints: IncidentEndpointRef[];
  child_count: number;
}

export interface IncidentDetail extends Incident {
  events: Array<{ id: string; at: string; event_type: string; message: string; actor_name: string | null; data: Record<string, unknown> }>;
  notes: Array<{ id: string; body: string; author_name: string; created_at: string }>;
  window: { start: string; end: string };
}

export interface AlertRule {
  id: string;
  project_id: string;
  name: string;
  rule_type: string;
  severity: "info" | "warning" | "critical";
  scope_type: "project" | "service" | "group" | "endpoint";
  scope_id: string | null;
  params: Record<string, unknown>;
  channel_ids: string[];
  is_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface AlertChannel {
  id: string;
  project_id: string;
  name: string;
  channel_type: "email" | "webhook";
  is_enabled: boolean;
  config: Record<string, unknown>;
  created_at: string;
}

export interface AlertDelivery {
  id: string;
  rule_id: string | null;
  incident_id: string | null;
  endpoint_id: string | null;
  channel_id: string;
  channel_name?: string;
  channel_type?: string;
  event_type: string;
  severity: string;
  status: "pending" | "retrying" | "sent" | "failed";
  attempts: number;
  last_error: string | null;
  response_status: number | null;
  next_attempt_at: string | null;
  sent_at: string | null;
  created_at: string;
}

export interface Hygiene {
  quiet_hours_enabled: boolean;
  quiet_hours_start: string;
  quiet_hours_end: string;
  timezone: string;
  cooldown_minutes: number;
  escalate_after_minutes: number;
}

export interface MaintenanceWindow {
  id: string;
  project_id: string;
  name: string;
  starts_at: string;
  ends_at: string;
  recurrence: "none" | "daily" | "weekly" | "monthly";
  timezone: string;
  scope_type: "project" | "service" | "group" | "endpoint";
  scope_id: string | null;
  suppress_alerts: boolean;
  is_active: boolean;
  affected_count: number;
  affected_endpoints: Array<{ id: string; method: string; path: string; name: string | null; service_id: string }>;
  created_at: string;
}

export interface ScanDiff {
  id: string;
  scan_run_id: string;
  endpoint_id: string | null;
  change_type: "added" | "removed" | "changed";
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  status: "pending" | "approved" | "rejected";
  created_at: string;
  reviewed_at: string | null;
}

export interface ScanRun {
  id: string;
  project_id: string;
  status: string;
  source_ref: string | null;
  branch: string | null;
  started_at: string;
  finished_at: string | null;
  endpoint_count: number;
  files_scanned: number;
  warnings: string[];
  error: string | null;
  stack: string[];
  stats: Record<string, unknown>;
  diffs: ScanDiff[];
}

export type DiscoveryMode = "auto" | "static" | "browser";

export interface DiscoveryScope {
  hosts: string[];
  allow_subdomains: boolean;
  verified: boolean;
  verified_at: string | null;
  verification_method: string | null;
  primary_host: string;
  schedule: { enabled: boolean; interval_hours: number };
}

export interface DiscoveryVerificationInstructions {
  dns_txt: { name: string; value: string };
  html_meta: { tag: string; where: string };
  file: { path: string; content: string };
}

export interface DiscoverySettings extends DiscoveryScope {
  verification_instructions: DiscoveryVerificationInstructions;
  verification_required: boolean;
  needs_scope?: boolean;
  browser_available: boolean;
  auto_verified: boolean;
  verified_now?: boolean;
  method?: string | null;
}

export interface DiscoveryBaseline {
  source?: string;
  status_code?: number | null;
  content_type?: string | null;
  latency_ms?: number | null;
  body_bytes?: number | null;
  expected_status?: number[] | null;
  auth_required?: boolean | null;
  soft_404?: boolean;
  schema?: Record<string, unknown> | null;
  is_json?: boolean;
  error?: string | null;
  note?: string;
  checked_at?: string;
}

export interface DiscoveryEvidence {
  source_type: string;
  source_url?: string;
  snippet?: string;
  line?: number | null;
  status_code?: number | null;
  content_type?: string | null;
  latency_ms?: number | null;
}

export interface DiscoveryCandidate {
  id: string;
  run_id: string;
  project_id: string;
  method: string;
  path: string;
  name: string | null;
  description: string | null;
  auth_required: boolean | null;
  confidence: "high" | "medium" | "low" | string;
  source_origin: string;
  tags: string[];
  parameters: Array<{ name: string; in?: string; required?: boolean; type?: string }>;
  evidence: DiscoveryEvidence[];
  baseline: DiscoveryBaseline | null;
  change_type: "added" | "changed" | "removed" | "unchanged" | string;
  existing_endpoint_id: string | null;
  approval_status: "pending" | "approved" | "rejected" | "monitored" | string;
  sources: string[];
  safe_method: boolean;
  soft_404: boolean;
  reviewed_at: string | null;
  created_at: string;
}

export interface DiscoveryProgress {
  stage: string;
  percent: number;
  message: string;
}

export interface DiscoveryRun {
  id: string;
  project_id: string;
  start_url: string;
  base_url: string | null;
  mode: DiscoveryMode | string;
  trigger?: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled" | string;
  stats: Record<string, unknown>;
  warnings: string[];
  error: string | null;
  discovered_count: number;
  applied_count: number;
  progress: DiscoveryProgress;
  options: Record<string, unknown>;
  scope?: DiscoveryScope;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  candidate_counts?: {
    by_change: Record<string, number>;
    by_approval: Record<string, number>;
    by_confidence: Record<string, number>;
    needs_auth: number;
    soft_404: number;
  };
  candidates?: DiscoveryCandidate[];
}

export interface DiscoveryApplyResponse {
  selected: number;
  added: number;
  updated: number;
  activated: number;
  removed: number;
  needs_auth: number;
  paused: number;
  unchanged: number;
  run: DiscoveryRun;
  items: DiscoveryCandidate[];
}
