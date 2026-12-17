import type { DiscoveryCandidate } from "./types";

const SOURCE_LABELS: Record<string, string> = {
  openapi: "OpenAPI",
  browser: "Browser",
  js_call: "JS call",
  js_literal: "JS literal",
  link: "Page link",
  form: "HTML form",
  probe: "Probe",
  catalog: "Catalog",
};

export function sourceLabel(source: string): string {
  return SOURCE_LABELS[source] || source.replace(/_/g, " ");
}

export function sourceTone(source: string): "success" | "warning" | "danger" | "info" | "neutral" | "primary" {
  switch (source) {
    case "openapi":
      return "info";
    case "browser":
      return "primary";
    case "probe":
      return "success";
    default:
      return "neutral";
  }
}

export function changeLabel(change: string): string {
  switch (change) {
    case "added":
      return "New";
    case "changed":
      return "Changed";
    case "removed":
      return "Removed";
    case "unchanged":
      return "In catalog";
    default:
      return change;
  }
}

export function changeTone(change: string): "success" | "warning" | "danger" | "info" | "neutral" | "primary" {
  switch (change) {
    case "added":
      return "success";
    case "changed":
      return "warning";
    case "removed":
      return "danger";
    case "unchanged":
      return "neutral";
    default:
      return "neutral";
  }
}

export function approvalLabel(status: string): string | null {
  switch (status) {
    case "approved":
      return "Approved";
    case "rejected":
      return "Ignored";
    case "monitored":
      return "Monitored";
    default:
      return null;
  }
}

export function isPendingSelectable(candidate: DiscoveryCandidate): boolean {
  return candidate.approval_status === "pending" && candidate.change_type !== "unchanged";
}

export function needsAuthSetup(candidate: DiscoveryCandidate, projectAuthConfigured: boolean): boolean {
  return Boolean(candidate.auth_required) && !projectAuthConfigured;
}

export function canAutoActivate(candidate: DiscoveryCandidate, projectAuthConfigured: boolean): boolean {
  if (!candidate.safe_method || candidate.soft_404) return false;
  if (candidate.baseline?.soft_404) return false;
  return !needsAuthSetup(candidate, projectAuthConfigured);
}

/**
 * Default selection for the review table: new or changed GET/HEAD endpoints that are not
 * suspected soft-404 fallbacks and do not need missing credentials. Write methods and
 * removals are never selected by default, but remain selectable in the UI.
 */
export function defaultSelectedCandidateIds(candidates: DiscoveryCandidate[], projectAuthConfigured: boolean): Set<string> {
  const selected = new Set<string>();
  for (const candidate of candidates) {
    if (candidate.approval_status !== "pending") continue;
    if (candidate.change_type !== "added" && candidate.change_type !== "changed") continue;
    if (canAutoActivate(candidate, projectAuthConfigured)) selected.add(candidate.id);
  }
  return selected;
}

export function baselineTone(candidate: DiscoveryCandidate): "success" | "warning" | "danger" | "info" | "neutral" {
  if (candidate.soft_404) return "warning";
  const status = candidate.baseline?.status_code;
  if (typeof status !== "number") return "neutral";
  if (status >= 200 && status < 400) return "success";
  if (status === 401 || status === 403) return "warning";
  if (status >= 400) return "danger";
  return "neutral";
}
