from __future__ import annotations

import re

from apimon.scanner.extractors_common import (
    dedupe_candidates,
    join_route,
    line_number,
    normalize_path,
    path_parameters,
)
from apimon.scanner.models import EndpointCandidate, SourceFile

JS_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")
ROUTE_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


def _next_path_from_filename(rel_path: str) -> tuple[str, list[str]] | None:
    if not rel_path.endswith(JS_EXTENSIONS):
        return None
    normalized = rel_path.replace("\\", "/")
    match = re.match(r"^pages/api/(.+)\.(?:js|jsx|ts|tsx|mjs|cjs)$", normalized)
    if match:
        route = match.group(1)
        if route.endswith("/index"):
            route = route[: -len("/index")]
        elif route == "index":
            route = ""
        path = normalize_path("/api/" + route.replace("[...", "[").replace("]", "]"))
        return path, ["GET"]
    match = re.match(r"^app/api/(.+)/route\.(?:js|jsx|ts|tsx|mjs|cjs)$", normalized)
    return ("/api/" + match.group(1), []) if match else None


def _extract_nextjs(file: SourceFile) -> list[EndpointCandidate]:
    info = _next_path_from_filename(file.rel_path)
    if not info:
        return []
    path, methods = info
    if file.rel_path.replace("\\", "/").find("app/api/") != -1:
        for match in re.finditer(
            r"export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b",
            file.text,
        ):
            if match.group(1) not in methods:
                methods.append(match.group(1))
        if not methods:
            methods = ["GET"]
    line = 1
    return [
        EndpointCandidate(
            method=method,
            path=path,
            parameters=path_parameters(path),
            source_file=file.rel_path,
            source_line=line,
            framework="nextjs",
            tags=["nextjs"],
            confidence="high",
            source_origin="code",
        )
        for method in methods
    ]


def _extract_nestjs(file: SourceFile) -> list[EndpointCandidate]:
    text = file.text
    controller = re.search(r"@Controller\(\s*(?:['\"]([^'\"]*)['\"])?", text)
    if not controller:
        return []
    prefix = controller.group(1) or ""
    controller_name = prefix.strip("/").split("/")[-1] if prefix else "root"
    candidates: list[EndpointCandidate] = []
    body = text[controller.end() :]
    for match in re.finditer(r"@(Get|Post|Put|Patch|Delete|Head|Options)\(\s*(?:['\"]([^'\"]*)['\"])?", body):
        method = match.group(1).upper()
        route_path = join_route(prefix, match.group(2) or "")
        # Skip catch-all decorators that contain regex or wildcards.
        if "*" in route_path or "(" in route_path:
            continue
        candidates.append(
            EndpointCandidate(
                method=method,
                path=route_path,
                parameters=path_parameters(route_path),
                source_file=file.rel_path,
                source_line=line_number(text, controller.end() + match.start()),
                framework="nestjs",
                tags=[controller_name] if controller_name != "root" else [],
                confidence="high",
                source_origin="code",
            )
        )
    return candidates


def _extract_hapi(file: SourceFile) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for match in re.finditer(r"route\s*\(\s*\{(.{0,900}?)\}\s*\)", file.text, flags=re.DOTALL):
        block = match.group(1)
        path_match = re.search(r"path\s*:\s*['\"]([^'\"]+)['\"]", block)
        if not path_match:
            continue
        method_match = re.search(r"method\s*:\s*(?:['\"]([A-Za-z]+)['\"]|\[([^\]]*)\])", block)
        if not method_match:
            continue
        if method_match.group(1):
            methods = [method_match.group(1).upper()]
        else:
            methods = [m.upper() for m in re.findall(r"['\"]([A-Za-z]+)['\"]", method_match.group(2) or "")]
        path = normalize_path(path_match.group(1))
        for method in methods:
            if method.lower() not in ROUTE_METHODS:
                continue
            candidates.append(
                EndpointCandidate(
                    method=method,
                    path=path,
                    parameters=path_parameters(path),
                    source_file=file.rel_path,
                    source_line=line_number(file.text, match.start()),
                    framework="hapi",
                    tags=["hapi"],
                    confidence="medium",
                    source_origin="code",
                )
            )
    return candidates


def _extract_express_like(file: SourceFile, stack: list[str]) -> list[EndpointCandidate]:
    text = file.text
    lower = text.lower()
    if not any(marker in text for marker in (".get(", ".post(", ".put(", ".patch(", ".delete(")) and "router." not in lower:
        # Still allow single-line calls with whitespace/newlines; otherwise skip early.
        if not re.search(r"\.\s*(?:get|post|put|patch|delete)\s*\(", text, flags=re.IGNORECASE):
            return []
    mounts: dict[str, list[str]] = {}
    for mount in re.finditer(
        r"([A-Za-z_$][\w$]*)\s*\.\s*use\s*\(\s*(['\"`])(/[^'\"`]*)\2\s*,\s*([A-Za-z_$][\w$]*)",
        text,
    ):
        mounts.setdefault(mount.group(4), []).append(mount.group(3))
    if "fastify" in lower or any(fw in {"fastify"} for fw in stack) and "fastify" in lower:
        framework = "fastify"
    elif "koa" in lower or ("new Router" in text and "koa" in stack):
        framework = "koa"
    elif "express" in lower or "express" in stack:
        framework = "express"
    else:
        framework = "node"
    candidates: list[EndpointCandidate] = []
    for match in re.finditer(
        r"([A-Za-z_$][\w$]*)\s*\.\s*(get|post|put|patch|delete|head|options)\s*\(\s*(['\"`])(/[^'\"`]*)\3",
        text,
    ):
        variable = match.group(1)
        object_lower = variable.lower()
        if object_lower in {"axios", "http", "https", "request", "client", "api", "supabase", "redis", "cache"}:
            # `api.get('/x')` inside frontend clients is not a server route.
            if not any(marker in lower for marker in ("express", "fastify", "koa", "router")):
                continue
        method = match.group(2).upper()
        route = match.group(4)
        prefixes = mounts.get(variable) or [""]
        for prefix in prefixes:
            path = join_route(prefix, route)
            if "*" in path:
                continue
            candidates.append(
                EndpointCandidate(
                    method=method,
                    path=path,
                    parameters=path_parameters(path),
                    source_file=file.rel_path,
                    source_line=line_number(text, match.start()),
                    framework=framework,
                    tags=[prefix.strip("/").split("/")[-1]] if prefix and prefix.strip("/") else [],
                    confidence="high" if framework == "nextjs" else "medium",
                    source_origin="code",
                )
            )
    return candidates


def extract_node(files: list[SourceFile], stack: list[str]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for file in files:
        normalized = file.rel_path.replace("\\", "/")
        if normalized.startswith(("pages/api/", "app/api/")) and normalized.endswith(JS_EXTENSIONS):
            if "page." not in normalized.rsplit("/", 1)[-1]:
                candidates.extend(_extract_nextjs(file))
            continue
        if not normalized.endswith(JS_EXTENSIONS):
            continue
        if "@Controller(" in file.text:
            candidates.extend(_extract_nestjs(file))
            continue
        if "server.route(" in file.text:
            candidates.extend(_extract_hapi(file))
            continue
        candidates.extend(_extract_express_like(file, stack))
    return dedupe_candidates(candidates)
