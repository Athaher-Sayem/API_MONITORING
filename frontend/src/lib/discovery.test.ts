import { describe, expect, it } from "vitest";
import {
  baselineTone,
  canAutoActivate,
  changeLabel,
  defaultSelectedCandidateIds,
  isPendingSelectable,
  needsAuthSetup,
  sourceLabel,
} from "./discovery";
import type { DiscoveryCandidate } from "./types";

function candidate(overrides: Partial<DiscoveryCandidate>): DiscoveryCandidate {
  return {
    id: "cand",
    run_id: "run",
    project_id: "project",
    method: "GET",
    path: "/api/items",
    name: null,
    description: null,
    auth_required: false,
    confidence: "high",
    source_origin: "url_discovery",
    tags: [],
    parameters: [],
    evidence: [],
    baseline: { source: "probe", status_code: 200, soft_404: false },
    change_type: "added",
    existing_endpoint_id: null,
    approval_status: "pending",
    sources: ["openapi", "probe"],
    safe_method: true,
    soft_404: false,
    reviewed_at: null,
    created_at: "2026-12-17T00:00:00Z",
    ...overrides,
  };
}

describe("discovery helpers", () => {
  it("selects only safe, pending additions/changes without soft-404 or missing auth", () => {
    const candidates = [
      candidate({ id: "safe-get" }),
      candidate({ id: "safe-head", method: "HEAD" }),
      candidate({ id: "write", method: "POST", safe_method: false, baseline: null }),
      candidate({ id: "soft", soft_404: true, baseline: { source: "probe", status_code: 200, soft_404: true } }),
      candidate({ id: "auth", auth_required: true, baseline: { source: "probe", status_code: 401, auth_required: true } }),
      candidate({ id: "removed", change_type: "removed" }),
      candidate({ id: "unchanged", change_type: "unchanged", approval_status: "monitored" }),
      candidate({ id: "already-approved", approval_status: "approved" }),
    ];
    expect([...defaultSelectedCandidateIds(candidates, false)]).toEqual(["safe-get", "safe-head"]);
    expect([...defaultSelectedCandidateIds(candidates, true)]).toEqual(["safe-get", "safe-head", "auth"]);
    expect(isPendingSelectable(candidates[2])).toBe(true);
    expect(isPendingSelectable(candidates[6])).toBe(false);
    expect(needsAuthSetup(candidates[4], false)).toBe(true);
    expect(needsAuthSetup(candidates[4], true)).toBe(false);
    expect(canAutoActivate(candidates[2], true)).toBe(false);
  });

  it("labels sources, changes and baseline tones consistently", () => {
    expect(sourceLabel("js_call")).toBe("JS call");
    expect(sourceLabel("openapi")).toBe("OpenAPI");
    expect(changeLabel("added")).toBe("New");
    expect(changeLabel("removed")).toBe("Removed");
    expect(baselineTone(candidate({ baseline: { source: "probe", status_code: 204 } }))).toBe("success");
    expect(baselineTone(candidate({ baseline: { source: "probe", status_code: 401 } }))).toBe("warning");
    expect(baselineTone(candidate({ baseline: { source: "probe", status_code: 404 } }))).toBe("danger");
    expect(baselineTone(candidate({ soft_404: true }))).toBe("warning");
  });
});
