from __future__ import annotations

import re
from dataclasses import replace

from apimon.scanner import extractors_node, extractors_other, extractors_python
from apimon.scanner.detection import detect_stack, extract_context
from apimon.scanner.extractors_common import normalize_path, path_parameters
from apimon.scanner.llm import LLMConfig, llm_extract
from apimon.scanner.models import EndpointCandidate, ScanResult, SourceFile, SourceLimits
from apimon.scanner.sources import acquire_source, iter_source_files
from apimon.scanner.specs import parse_specs

CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
RANK_CONFIDENCE = {v: k for k, v in CONFIDENCE_RANK.items()}
ORIGIN_ORDER = {"spec": 0, "code": 1, "generic": 2, "llm": 3}
CODE_EXTENSIONS = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".php", ".java", ".kt", ".go", ".rb", ".cs", ".rs")


def _generic_fallback(files: list[SourceFile]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    pattern = re.compile(
        r"\.\s*(get|post|put|patch|delete)\s*\(\s*['\"](/(?!static/|assets/|public/|favicon)[^'\"\s]{1,200})['\"]",
        flags=re.IGNORECASE,
    )
    for file in files:
        if not file.rel_path.lower().endswith(CODE_EXTENSIONS):
            continue
        lower = file.text.lower()
        if not any(marker in lower for marker in ("route", "router", "endpoint", "server", "urlpatterns")):
            continue
        for match in pattern.finditer(file.text):
            path = normalize_path(match.group(2))
            if "." in path.rsplit("/", 1)[-1] and "{" not in path:
                continue
            candidates.append(
                EndpointCandidate(
                    method=match.group(1).upper(),
                    path=path,
                    parameters=path_parameters(path),
                    source_file=file.rel_path,
                    source_line=file.text.count("\n", 0, match.start()) + 1,
                    framework="generic",
                    tags=["generic"],
                    confidence="low",
                    source_origin="generic",
                )
            )
    return candidates


def merge_candidates(candidates: list[EndpointCandidate]) -> list[EndpointCandidate]:
    grouped: dict[tuple[str, str], list[EndpointCandidate]] = {}
    for candidate in candidates:
        method = candidate.method.upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
            continue
        path = normalize_path(candidate.path)
        key = (method, path)
        grouped.setdefault(key, []).append(replace(candidate, method=method, path=path))
    merged: list[EndpointCandidate] = []
    for (method, path), group in grouped.items():
        origins: set[str] = set()
        for item in group:
            origins.update(part for part in item.source_origin.split("+") if part)
        ordered_origins = sorted(origins, key=lambda o: ORIGIN_ORDER.get(o, 9))
        has_spec = "spec" in origins
        has_code = bool({"code", "generic"} & origins)
        best_rank = max(CONFIDENCE_RANK.get(item.confidence, 1) for item in group)
        if has_spec and has_code:
            confidence = "high"
        elif has_spec:
            confidence = "high"
        else:
            confidence = RANK_CONFIDENCE[best_rank]
        code_items = [i for i in group if i.source_origin in {"code", "generic"}]
        primary_source = code_items[0] if code_items else group[0]
        parameters: list[dict] = []
        seen_params: set[tuple[str, str]] = set()
        for item in group:
            for param in item.parameters:
                key_p = (str(param.get("name")), str(param.get("in", "query")))
                if key_p[0] and key_p not in seen_params:
                    seen_params.add(key_p)
                    parameters.append(param)
        for param in path_parameters(path):
            key_p = (param["name"], "path")
            if key_p not in seen_params:
                seen_params.add(key_p)
                parameters.append(param)
        tags: list[str] = []
        for item in group:
            for tag in item.tags:
                if tag and tag not in tags:
                    tags.append(tag)
        auth_values = [item.auth_required for item in group if item.auth_required is not None]
        auth_required = True if any(auth_values) else (False if auth_values else None)
        description = next((item.description for item in group if item.description), None)
        merged.append(
            EndpointCandidate(
                method=method,
                path=path,
                parameters=parameters,
                auth_required=auth_required,
                source_file=primary_source.source_file or group[0].source_file,
                source_line=primary_source.source_line or group[0].source_line,
                framework=primary_source.framework if primary_source.framework != "generic" else group[0].framework,
                description=description,
                tags=tags,
                confidence=confidence,
                related_tables=[],
                source_origin="+".join(ordered_origins),
                service_name=next((i.service_name for i in group if i.service_name), None),
                group_name=None,
            )
        )
    method_order = {"GET": 0, "POST": 1, "PUT": 2, "PATCH": 3, "DELETE": 4, "HEAD": 5, "OPTIONS": 6}
    merged.sort(key=lambda c: (c.path, method_order.get(c.method, 9), c.method))
    return merged


def derive_group_name(candidate: EndpointCandidate) -> str:
    for tag in candidate.tags:
        cleaned = tag.strip().lower()
        if cleaned and cleaned not in {"http", "graphql", "llm", "generic", "nextjs", "hapi", "slim", "symfony", "aspnet", "axum", "actix", "spring", "flask", "laravel", "fastapi", "nestjs", "express", "go", "net/http", "django", "drf", "starlette"}:
            return cleaned[:80]
    segments = [s for s in candidate.path.split("/") if s and not s.startswith("{")]
    meaningful = [s for s in segments if s.lower() not in {"api", "rest", "graphql", "v1", "v2", "v3", "v4"} and not re.fullmatch(r"v\d+", s.lower())]
    if meaningful:
        return meaningful[0][:80]
    return "root"


def assign_related_tables(candidate: EndpointCandidate, tables: list[str]) -> list[str]:
    tokens = []
    for segment in candidate.path.split("/"):
        segment = segment.strip()
        if not segment or segment.startswith("{"):
            continue
        token = re.sub(r"[^a-zA-Z0-9_]", "", segment).lower()
        if token:
            tokens.append(token)
    matches: list[str] = []
    for table in tables:
        table_lower = table.lower()
        singular = table_lower[:-1] if table_lower.endswith("s") and not table_lower.endswith("ss") else table_lower
        for token in tokens:
            token_singular = token[:-1] if token.endswith("s") and not token.endswith("ss") else token
            if token == table_lower or token_singular == singular:
                if table_lower not in matches:
                    matches.append(table_lower)
                break
    return matches


def scan_repository(
    source_ref: str,
    *,
    github_token: str | None = None,
    branch: str | None = None,
    limits: SourceLimits | None = None,
    llm_config: LLMConfig | None = None,
) -> ScanResult:
    limits = limits or SourceLimits()
    with acquire_source(source_ref, github_token=github_token, branch=branch, limits=limits) as root:
        files = list(iter_source_files(root, limits))
        stack_info = detect_stack(files)
        context = extract_context(files)
        spec_result = parse_specs(files)

        code_candidates: list[EndpointCandidate] = []
        code_candidates.extend(extractors_node.extract_node(files, stack_info.stack))
        code_candidates.extend(extractors_python.extract_python(files, stack_info.stack))
        code_candidates.extend(extractors_other.extract_other(files, stack_info.stack))

        covered_files = {c.source_file for c in code_candidates if c.source_file}
        unmatched_code_files = [
            f
            for f in files
            if f.rel_path.lower().endswith(CODE_EXTENSIONS) and f.rel_path not in covered_files
        ]
        generic_candidates = _generic_fallback(unmatched_code_files)

        warnings: list[str] = list(spec_result.warnings)
        llm_candidates: list[EndpointCandidate] = []
        if llm_config is not None:
            llm_files = unmatched_code_files or ([f for f in files if f.rel_path.lower().endswith(CODE_EXTENSIONS)] if not (spec_result.candidates or code_candidates) else [])
            if llm_files:
                llm_result = llm_extract(llm_files, llm_config)
                llm_candidates = llm_result.candidates
                warnings.extend(llm_result.warnings)

        merged = merge_candidates(spec_result.candidates + code_candidates + generic_candidates + llm_candidates)
        for candidate in merged:
            candidate.related_tables = assign_related_tables(candidate, context.tables)
            candidate.group_name = derive_group_name(candidate)
        spec_frameworks = {c.framework for c in spec_result.candidates}
        stack = list(dict.fromkeys(stack_info.stack + sorted(spec_frameworks)))
        result = ScanResult(
            endpoints=merged,
            stack=stack,
            languages=stack_info.languages,
            manifests=stack_info.manifests,
            base_url_hint=spec_result.base_url_hint or context.base_url_hint,
            health_paths=context.health_paths,
            related_tables=context.tables,
            warnings=warnings,
            files_scanned=len(files),
            files_skipped=0,
            service_name=spec_result.service_name,
        )
        result.stats = {
            "spec_found": spec_result.found_spec,
            "confidence": {
                level: sum(1 for c in merged if c.confidence == level) for level in ("high", "medium", "low")
            },
            "methods": {},
            "frameworks": sorted({c.framework for c in merged if c.framework}),
        }
        for candidate in merged:
            result.stats["methods"][candidate.method] = result.stats["methods"].get(candidate.method, 0) + 1
        return result
