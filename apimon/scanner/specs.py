from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

import yaml

from apimon.scanner.models import EndpointCandidate, SourceFile, SpecParseResult

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


def _norm_path(path: str) -> str:
    path = (path or "").strip()
    if not path:
        return "/"
    if not path.startswith("/"):
        path = "/" + path
    path = re.sub(r"/{2,}", "/", path)
    return path


def _join(prefix: str, path: str) -> str:
    prefix = (prefix or "").strip()
    path = (path or "").strip()
    joined = "/".join(part.strip("/") for part in (prefix, path) if part.strip("/"))
    return "/" + joined if joined else "/"


def _params_from_path(path: str) -> list[dict[str, Any]]:
    params = []
    for match in re.finditer(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::[^}]+)?\}", path):
        params.append({"name": match.group(1), "in": "path", "required": True})
    return params


def _load_yaml_or_json(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        try:
            return yaml.safe_load(text)
        except Exception:
            return None


def _resolve_ref(document: dict[str, Any], ref: str) -> Any:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    current: Any = document
    for part in ref[2:].split("/"):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def parse_openapi(file: SourceFile) -> tuple[list[EndpointCandidate], str | None, str | None]:
    document = _load_yaml_or_json(file.text)
    if not isinstance(document, dict) or not ("openapi" in document or "swagger" in document):
        return [], None, None
    paths = document.get("paths")
    if not isinstance(paths, dict):
        return [], None, None
    base_prefix = ""
    base_url_hint: str | None = None
    if str(document.get("swagger", "")).startswith("2"):
        base_prefix = str(document.get("basePath") or "")
        host = document.get("host")
        if host:
            scheme = (document.get("schemes") or ["https"])[0]
            base_url_hint = f"{scheme}://{host}"
    else:
        servers = document.get("servers") or []
        if servers and isinstance(servers[0], dict) and servers[0].get("url"):
            server_url = str(servers[0]["url"])
            if server_url.startswith(("http://", "https://")):
                parsed = urlsplit(server_url)
                base_url_hint = f"{parsed.scheme}://{parsed.netloc}"
                base_prefix = parsed.path.rstrip("/")
            elif server_url.startswith("/"):
                base_prefix = server_url.rstrip("/")
    global_security = document.get("security")
    candidates: list[EndpointCandidate] = []
    for raw_path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        path_parameters = path_item.get("parameters") or []
        full_path = _norm_path(_join(base_prefix, str(raw_path)))
        for method in HTTP_METHODS:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            parameters: list[dict[str, Any]] = []
            for raw_param in list(path_parameters) + list(operation.get("parameters") or []):
                param = raw_param
                if isinstance(param, dict) and "$ref" in param and document:
                    param = _resolve_ref(document, str(param["$ref"]))
                if not isinstance(param, dict) or not param.get("name"):
                    continue
                raw_schema = param.get("schema")
                param_schema: dict[str, Any] = raw_schema if isinstance(raw_schema, dict) else {}
                entry: dict[str, Any] = {
                    "name": str(param["name"]),
                    "in": str(param.get("in") or "query"),
                    "required": bool(param.get("required", param.get("in") == "path")),
                }
                inferred_type = param_schema.get("type") or param.get("type")
                if inferred_type:
                    entry["type"] = str(inferred_type)
                if param.get("description"):
                    entry["description"] = str(param["description"])
                parameters.append(entry)
            request_body = operation.get("requestBody")
            if isinstance(request_body, dict):
                content = request_body.get("content") or {}
                if isinstance(content, dict):
                    for media_type, media in content.items():
                        media_schema = media.get("schema") if isinstance(media, dict) else None
                        if isinstance(media_schema, dict) and media_schema.get("$ref"):
                            media_schema = _resolve_ref(document, str(media_schema["$ref"]))
                        if isinstance(media_schema, dict) and isinstance(media_schema.get("properties"), dict):
                            required_names = set(media_schema.get("required") or [])
                            for prop_name, prop_schema in media_schema["properties"].items():
                                parameters.append(
                                    {
                                        "name": str(prop_name),
                                        "in": "body",
                                        "required": prop_name in required_names,
                                        "type": str(prop_schema.get("type", "object")) if isinstance(prop_schema, dict) else "object",
                                        "media_type": str(media_type),
                                    }
                                )
                            break
            # OpenAPI 2 body parameter
            for raw_param in operation.get("parameters") or []:
                if isinstance(raw_param, dict) and raw_param.get("in") == "body":
                    body_schema = raw_param.get("schema")
                    if isinstance(body_schema, dict) and isinstance(body_schema.get("properties"), dict):
                        for prop_name, prop_schema in body_schema["properties"].items():
                            parameters.append(
                                {
                                    "name": str(prop_name),
                                    "in": "body",
                                    "required": prop_name in (body_schema.get("required") or []),
                                    "type": str(prop_schema.get("type", "object")) if isinstance(prop_schema, dict) else "object",
                                }
                            )
            if "security" in operation:
                security = operation.get("security")
                auth_required = bool(security)
            elif global_security is not None:
                auth_required = bool(global_security)
            else:
                auth_required = None
            tags = [str(t) for t in operation.get("tags", []) if isinstance(t, str)]
            description = operation.get("description") or operation.get("summary")
            candidates.append(
                EndpointCandidate(
                    method=method.upper(),
                    path=full_path,
                    parameters=parameters,
                    auth_required=auth_required,
                    source_file=file.rel_path,
                    source_line=1,
                    framework="openapi",
                    description=str(description).strip() if description else None,
                    tags=tags,
                    confidence="high",
                    source_origin="spec",
                )
            )
    service_name = None
    info = document.get("info")
    if isinstance(info, dict) and info.get("title"):
        service_name = str(info["title"]).strip()
    return candidates, base_url_hint, service_name


def _postman_path(url: Any) -> tuple[str, list[dict[str, Any]]]:
    if isinstance(url, str):
        raw = url
    elif isinstance(url, dict):
        raw = str(url.get("raw") or "")
        if not raw and isinstance(url.get("path"), list):
            raw = "/" + "/".join(str(p) for p in url["path"])
    else:
        return "/", []
    parsed = urlsplit(raw if "://" in raw else "https://placeholder" + (raw if raw.startswith("/") else "/" + raw))
    path = parsed.path or "/"
    path = re.sub(r"/:([A-Za-z_][A-Za-z0-9_]*)", r"/{\1}", path)
    params = _params_from_path(path)
    if isinstance(url, dict):
        for q in url.get("query") or []:
            if isinstance(q, dict) and q.get("key") and not q.get("disabled"):
                params.append({"name": str(q["key"]), "in": "query", "required": False})
    elif parsed.query:
        for pair in parsed.query.split("&"):
            if pair:
                params.append({"name": pair.split("=", 1)[0], "in": "query", "required": False})
    return path, params


def parse_postman(file: SourceFile) -> list[EndpointCandidate]:
    try:
        document = json.loads(file.text)
    except Exception:
        return []
    if not isinstance(document, dict) or not isinstance(document.get("item"), list):
        return []
    raw_info = document.get("info")
    info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
    if "postman" not in str(info.get("schema", "")).lower() and not file.rel_path.lower().endswith(".postman_collection.json"):
        # Still accept a collection-like shape with items and info.name.
        if "name" not in info or not any("request" in i for group in document["item"] if isinstance(group, dict) for i in (group.get("item") or [group]) if isinstance(i, dict)):
            return []
    candidates: list[EndpointCandidate] = []

    def walk(items: list[Any], folder_tags: list[str]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("item"), list):
                tag = str(item["name"]) if item.get("name") else None
                walk(item["item"], folder_tags + ([tag] if tag else []))
                continue
            request = item.get("request")
            if not isinstance(request, dict):
                continue
            method = str(request.get("method") or "GET").upper()
            if method not in {m.upper() for m in HTTP_METHODS}:
                continue
            path, params = _postman_path(request.get("url"))
            headers = request.get("header") or []
            has_auth_header = any(
                isinstance(h, dict) and str(h.get("key", "")).lower() in {"authorization", "x-api-key"} for h in headers
            )
            auth_required = True if request.get("auth") is not None or has_auth_header else None
            description = request.get("description")
            if isinstance(description, dict):
                description = description.get("content")
            tags = list(folder_tags)
            if item.get("name"):
                tags.append(str(item["name"]))
            candidates.append(
                EndpointCandidate(
                    method=method,
                    path=path,
                    parameters=params,
                    auth_required=auth_required,
                    source_file=file.rel_path,
                    source_line=1,
                    framework="postman",
                    description=str(description).strip() if description else None,
                    tags=tags[:6],
                    confidence="high",
                    source_origin="spec",
                )
            )

    walk(document["item"], [])
    return candidates


def parse_graphql(file: SourceFile) -> list[EndpointCandidate]:
    operations: list[str] = []
    for match in re.finditer(r"type\s+(Query|Mutation|Subscription)\s*\{([^}]*)\}", file.text, flags=re.DOTALL):
        kind, body = match.group(1), match.group(2)
        cleaned = re.sub(r"#.*", "", body)
        for field_match in re.finditer(r"(?:^|\s)([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*:", cleaned):
            operations.append(f"{kind}.{field_match.group(1)}")
    if not operations:
        return []
    return [
        EndpointCandidate(
            method="POST",
            path="/graphql",
            parameters=[{"name": "query", "in": "body", "required": True, "type": "string"}],
            auth_required=None,
            source_file=file.rel_path,
            source_line=1,
            framework="graphql",
            description="GraphQL operations: " + ", ".join(operations[:40]),
            tags=["graphql"],
            confidence="high",
            source_origin="spec",
        )
    ]


def parse_http_file(file: SourceFile) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    last_name: str | None = None
    for line_no, raw_line in enumerate(file.text.splitlines(), start=1):
        line = raw_line.strip()
        if line.startswith("###"):
            last_name = line.lstrip("#").strip() or None
            continue
        match = re.match(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(\S+)", line)
        if not match:
            continue
        method, target = match.group(1), match.group(2)
        parsed = urlsplit(target if "://" in target else "https://placeholder" + (target if target.startswith("/") else "/" + target))
        path = parsed.path or "/"
        params = [{"name": pair.split("=", 1)[0], "in": "query", "required": False} for pair in parsed.query.split("&") if pair]
        candidates.append(
            EndpointCandidate(
                method=method,
                path=path,
                parameters=params,
                source_file=file.rel_path,
                source_line=line_no,
                framework="http",
                description=last_name,
                tags=["http"],
                confidence="high",
                source_origin="spec",
            )
        )
    return candidates


def parse_blueprint(file: SourceFile) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    resource_path: str | None = None
    for line_no, raw_line in enumerate(file.text.splitlines(), start=1):
        line = raw_line.strip()
        resource = re.match(r"^##\s+.*?\[(/[^\]]+)\]\s*$", line)
        if resource:
            resource_path = _norm_path(resource.group(1))
            continue
        method_in_bracket = re.match(r"^###\s+(.*?)\[(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\]\s*$", line)
        if method_in_bracket and resource_path:
            candidates.append(
                EndpointCandidate(
                    method=method_in_bracket.group(2),
                    path=resource_path,
                    parameters=_params_from_path(resource_path),
                    source_file=file.rel_path,
                    source_line=line_no,
                    framework="blueprint",
                    description=method_in_bracket.group(1).strip() or None,
                    tags=["blueprint"],
                    confidence="high",
                    source_origin="spec",
                )
            )
            continue
        direct = re.match(r"^#{2,3}\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/\S+)", line)
        if direct:
            path = _norm_path(direct.group(2))
            candidates.append(
                EndpointCandidate(
                    method=direct.group(1),
                    path=path,
                    parameters=_params_from_path(path),
                    source_file=file.rel_path,
                    source_line=line_no,
                    framework="blueprint",
                    tags=["blueprint"],
                    confidence="high",
                    source_origin="spec",
                )
            )
    return candidates


def parse_specs(files: list[SourceFile]) -> SpecParseResult:
    result = SpecParseResult()
    for file in files:
        lower = file.rel_path.lower()
        ext = "." + lower.rsplit(".", 1)[-1] if "." in lower else ""
        candidates: list[EndpointCandidate] = []
        if ext in {".yaml", ".yml", ".json"} and file.size < 2_000_000:
            openapi_candidates, hint, service_name = parse_openapi(file)
            if openapi_candidates:
                candidates = openapi_candidates
                result.found_spec = True
                if hint and not result.base_url_hint:
                    result.base_url_hint = hint
                if service_name and not result.service_name:
                    result.service_name = service_name
            elif ext == ".json":
                candidates = parse_postman(file)
                if candidates:
                    result.found_spec = True
        elif ext in {".graphql", ".gql"}:
            candidates = parse_graphql(file)
            result.found_spec = result.found_spec or bool(candidates)
        elif ext in {".http", ".rest"}:
            candidates = parse_http_file(file)
            result.found_spec = result.found_spec or bool(candidates)
        elif ext == ".apib":
            candidates = parse_blueprint(file)
            result.found_spec = result.found_spec or bool(candidates)
        if candidates:
            result.candidates.extend(candidates)
    return result
