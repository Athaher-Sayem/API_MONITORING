from __future__ import annotations

from typing import Any

from apimon.discovery.models import ClusteredEndpoint

SUBSTANTIVE_SOURCES = {"openapi", "browser", "js_call", "form", "link"}


def _sources(candidate: ClusteredEndpoint) -> set[str]:
    return {str(item.get("source_type")) for item in candidate.evidence if isinstance(item, dict)}


def finalize_candidates(
    candidates: list[ClusteredEndpoint],
    baselines: dict[tuple[str, str], dict[str, Any]] | None = None,
    *,
    base_url: str = "",
) -> list[ClusteredEndpoint]:
    """Attach baseline probe evidence and compute final confidence scores."""
    baselines = baselines or {}
    finalized: list[ClusteredEndpoint] = []
    for candidate in candidates:
        baseline = baselines.get((candidate.method, candidate.path))
        if baseline:
            candidate.baseline = baseline
            if baseline.get("auth_required") is True:
                candidate.auth_required = True
            sources_now = _sources(candidate)
            if "probe" not in sources_now and baseline.get("source") == "probe":
                snippet = (
                    f"{candidate.method} {candidate.path} → HTTP {baseline.get('status_code')} "
                    f"{(baseline.get('content_type') or '').strip()}"
                ).strip()
                if baseline.get("soft_404"):
                    snippet += " (soft-404 suspected)"
                if baseline.get("error"):
                    snippet = f"{candidate.method} {candidate.path} → {baseline['error']}"
                candidate.evidence.append(
                    {
                        "source_type": "probe",
                        "source_url": (base_url.rstrip("/") if base_url else "") + candidate.path,
                        "snippet": snippet[:240],
                        "status_code": baseline.get("status_code"),
                        "content_type": baseline.get("content_type"),
                        "latency_ms": baseline.get("latency_ms"),
                    }
                )
        sources = _sources(candidate)
        status = (candidate.baseline or {}).get("status_code")
        soft_404 = bool((candidate.baseline or {}).get("soft_404"))
        probe_success = bool(
            200 <= status < 400 and not soft_404
        ) if isinstance(status, int) and (candidate.baseline or {}).get("source") == "probe" else False
        browser_success = any(
            item.get("source_type") == "browser"
            and isinstance(item.get("status_code"), int)
            and (200 <= int(item["status_code"]) < 400 or int(item["status_code"]) in {401, 403})
            for item in candidate.evidence
            if isinstance(item, dict)
        )
        substantive = sources & SUBSTANTIVE_SOURCES
        if "openapi" in sources:
            candidate.confidence = "high"
        elif "browser" in sources and (browser_success or len(substantive) >= 2):
            candidate.confidence = "high"
        elif (len(substantive - {"js_literal"}) >= 2 and ("js_call" in sources or "browser" in sources)) or (
            "js_call" in sources and probe_success
        ):
            candidate.confidence = "high"
        elif "browser" in sources or "js_call" in sources or "form" in sources or len(substantive) >= 2 or probe_success:
            candidate.confidence = "medium"
        else:
            candidate.confidence = "low"
        if "javascript" in candidate.tags and "js_call" in sources and "js_bundle" not in candidate.tags:
            candidate.tags.append("js_bundle")
        finalized.append(candidate)
    return finalized
