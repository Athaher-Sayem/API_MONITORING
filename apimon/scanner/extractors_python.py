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

PY_EXTENSIONS = (".py",)


def _python_kwarg_string(args: str, name: str) -> str:
    match = re.search(rf"\b{name}\s*=\s*['\"]([^'\"]*)['\"]", args)
    return match.group(1) if match else ""


def _python_kwarg_list(args: str, name: str) -> list[str]:
    match = re.search(rf"\b{name}\s*=\s*\[([^\]]*)\]", args)
    if not match:
        return []
    return re.findall(r"['\"]([^'\"]+)['\"]", match.group(1))


def _function_window(text: str, start: int) -> tuple[str, str | None]:
    window = text[start : start + 1600]
    next_decorator = re.search(r"\n\s*@", window)
    if next_decorator:
        window = window[: next_decorator.start()]
    doc_match = re.search(r"(?:async\s+)?def\s+\w+\s*\([^)]*\)[^:]*:\s*(?:['\"]{3})([^'\"]+)", window, flags=re.DOTALL)
    return window, (doc_match.group(1).strip() if doc_match else None)


def _extract_fastapi(file: SourceFile) -> list[EndpointCandidate]:
    text = file.text
    router_prefix: dict[str, str] = {}
    router_tags: dict[str, list[str]] = {}
    for match in re.finditer(r"([A-Za-z_]\w*)\s*=\s*APIRouter\((.*?)\)", text, flags=re.DOTALL):
        variable, args = match.group(1), match.group(2)
        router_prefix[variable] = _python_kwarg_string(args, "prefix")
        router_tags[variable] = _python_kwarg_list(args, "tags")
    includes: dict[str, list[str]] = {}
    for match in re.finditer(r"include_router\(\s*([A-Za-z_]\w*)\s*,([^)]*)\)", text, flags=re.DOTALL):
        includes.setdefault(match.group(1), []).append(_python_kwarg_string(match.group(2), "prefix"))
    candidates: list[EndpointCandidate] = []
    decorator_re = re.compile(
        r"@\s*([A-Za-z_]\w*)\s*\.\s*(get|post|put|patch|delete|head|options)\s*\(\s*(['\"])(.*?)\3([^)]*)\)",
        flags=re.DOTALL,
    )
    for match in decorator_re.finditer(text):
        variable = match.group(1)
        method = match.group(2).upper()
        route = match.group(4)
        decorator_args = match.group(5)
        own_prefix = router_prefix.get(variable, "")
        if variable in includes:
            prefixes = [join_route(include_prefix, own_prefix) for include_prefix in includes[variable]]
        else:
            prefixes = [own_prefix]
        window, doc = _function_window(text, match.end())
        has_auth = bool(
            re.search(
                r"(?:Depends|Security)\(\s*(?:get_current_user|get_current_active_user|current_user|require_auth|oauth2_scheme|verify_token|auth\w*)\b",
                window,
            )
        ) or bool(re.search(r"\bcurrent_user\b", window))
        tags = list(router_tags.get(variable, [])) + _python_kwarg_list(decorator_args, "tags")
        for prefix in prefixes:
            path = join_route(prefix, route)
            candidates.append(
                EndpointCandidate(
                    method=method,
                    path=path,
                    parameters=path_parameters(path),
                    auth_required=True if has_auth else None,
                    source_file=file.rel_path,
                    source_line=line_number(text, match.start()),
                    framework="fastapi",
                    description=doc,
                    tags=tags,
                    confidence="high" if variable != "app" else "medium",
                    source_origin="code",
                )
            )
    return candidates


def _extract_flask(file: SourceFile) -> list[EndpointCandidate]:
    text = file.text
    if "Flask(" not in text and "Blueprint(" not in text:
        return []
    blueprint_prefix: dict[str, str] = {}
    for match in re.finditer(r"([A-Za-z_]\w*)\s*=\s*Blueprint\((.*?)\)", text, flags=re.DOTALL):
        blueprint_prefix[match.group(1)] = _python_kwarg_string(match.group(2), "url_prefix")
    registered: dict[str, str] = {}
    for match in re.finditer(r"register_blueprint\(\s*([A-Za-z_]\w*)([^)]*)\)", text, flags=re.DOTALL):
        reg_prefix = _python_kwarg_string(match.group(2), "url_prefix")
        own_prefix = blueprint_prefix.get(match.group(1), "")
        registered[match.group(1)] = join_route(reg_prefix, own_prefix) if reg_prefix else own_prefix
    candidates: list[EndpointCandidate] = []
    decorator_re = re.compile(
        r"@\s*([A-Za-z_]\w*)\s*\.\s*(route|get|post|put|patch|delete)\s*\(\s*(['\"])(.*?)\3([^)]*)\)",
        flags=re.DOTALL,
    )
    for match in decorator_re.finditer(text):
        variable = match.group(1)
        kind = match.group(2)
        route = match.group(4)
        args = match.group(5)
        if kind == "route":
            methods = _python_kwarg_list(args, "methods") or ["GET"]
        else:
            methods = [kind.upper()]
        prefix = registered.get(variable, blueprint_prefix.get(variable, ""))
        path = join_route(prefix, route)
        if variable == "app" or variable in blueprint_prefix or variable in registered:
            window, doc = _function_window(text, match.end())
            for method in methods:
                candidates.append(
                    EndpointCandidate(
                        method=method.upper(),
                        path=path,
                        parameters=path_parameters(path),
                        source_file=file.rel_path,
                        source_line=line_number(text, match.start()),
                        framework="flask",
                        description=doc,
                        tags=[variable] if variable not in {"app", "bp"} else [],
                        confidence="medium",
                        source_origin="code",
                    )
                )
    return candidates


def _extract_starlette(file: SourceFile) -> list[EndpointCandidate]:
    text = file.text
    if "Route(" not in text:
        return []
    candidates: list[EndpointCandidate] = []
    for route_call in re.finditer(r"Route\(", text):
        open_index = route_call.end() - 1
        depth = 0
        close_index = len(text) - 1
        for index in range(open_index, len(text)):
            if text[index] == "(":
                depth += 1
            elif text[index] == ")":
                depth -= 1
                if depth == 0:
                    close_index = index
                    break
        inside = text[open_index + 1 : close_index]
        path_match = re.match(r"\s*['\"]([^'\"]+)['\"]", inside)
        if not path_match:
            continue
        methods_match = re.search(r"methods\s*=\s*\[([^\]]*)\]", inside)
        methods = re.findall(r"['\"]([A-Za-z]+)['\"]", methods_match.group(1)) if methods_match else ["GET"]
        path = normalize_path(path_match.group(1))
        for method in methods:
            candidates.append(
                EndpointCandidate(
                    method=method.upper(),
                    path=path,
                    parameters=path_parameters(path),
                    source_file=file.rel_path,
                    source_line=line_number(text, route_call.start()),
                    framework="starlette",
                    tags=["starlette"],
                    confidence="medium",
                    source_origin="code",
                )
            )
    return candidates


def _extract_django(file: SourceFile, stack: list[str]) -> list[EndpointCandidate]:
    text = file.text
    name = file.rel_path.rsplit("/", 1)[-1]
    if name != "urls.py" and "urlpatterns" not in text and "router.register" not in text:
        return []
    is_drf = bool(re.search(r"rest_framework|DefaultRouter|SimpleRouter|router\.register", text)) or "drf" in stack
    framework = "drf" if is_drf else "django"
    candidates: list[EndpointCandidate] = []
    router_vars = set(re.findall(r"([A-Za-z_]\w*)\s*=\s*(?:DefaultRouter|SimpleRouter)\(", text))
    router_prefixes: dict[str, list[str]] = {}
    for match in re.finditer(r"path\(\s*['\"]([^'\"]*)['\"]\s*,\s*include\(\s*([A-Za-z_]\w*)\.urls", text):
        router_prefixes.setdefault(match.group(2), []).append(match.group(1))
    prefixes_for_routers: list[str] = []
    for variable in router_vars:
        prefixes_for_routers.extend(router_prefixes.get(variable, [""]))
    if not prefixes_for_routers:
        prefixes_for_routers = [""]
    for match in re.finditer(r"register\(\s*r?['\"]([^'\"]+)['\"]", text):
        resource = match.group(1).strip("/")
        line = line_number(text, match.start())
        for prefix in dict.fromkeys(prefixes_for_routers):
            list_path = join_route(prefix, resource + "/")
            detail_path = join_route(prefix, resource + "/{id}/")
            for method in ("GET", "POST"):
                candidates.append(
                    EndpointCandidate(
                        method=method,
                        path=list_path,
                        parameters=path_parameters(list_path),
                        source_file=file.rel_path,
                        source_line=line,
                        framework=framework,
                        tags=[resource],
                        confidence="medium",
                        source_origin="code",
                    )
                )
            for method in ("GET", "PUT", "PATCH", "DELETE"):
                candidates.append(
                    EndpointCandidate(
                        method=method,
                        path=detail_path,
                        parameters=path_parameters(detail_path),
                        source_file=file.rel_path,
                        source_line=line,
                        framework=framework,
                        tags=[resource],
                        confidence="medium",
                        source_origin="code",
                    )
                )
    for match in re.finditer(
        r"(?:path|re_path)\(\s*r?['\"]([^'\"]*)['\"]\s*,\s*(?!include\()([A-Za-z_][\w\.]*)\s*[,)]",
        text,
    ):
        target = match.group(2)
        if target.startswith("include") or target.endswith(".urls"):
            continue
        path = normalize_path(match.group(1))
        candidates.append(
            EndpointCandidate(
                method="GET",
                path=path,
                parameters=path_parameters(path),
                source_file=file.rel_path,
                source_line=line_number(text, match.start()),
                framework=framework,
                tags=[name.replace(".py", "")],
                confidence="medium" if framework == "drf" else "low",
                source_origin="code",
            )
        )
    return candidates


def extract_python(files: list[SourceFile], stack: list[str]) -> list[EndpointCandidate]:
    candidates: list[EndpointCandidate] = []
    for file in files:
        normalized = file.rel_path.replace("\\", "/")
        if not normalized.endswith(PY_EXTENSIONS):
            continue
        text = file.text
        if "APIRouter(" in text or "FastAPI(" in text:
            candidates.extend(_extract_fastapi(file))
            continue
        if "Flask(" in text or "Blueprint(" in text:
            candidates.extend(_extract_flask(file))
            continue
        if "Route(" in text and "starlette" in text.lower():
            candidates.extend(_extract_starlette(file))
            continue
        if normalized.rsplit("/", 1)[-1] == "urls.py" or "router.register" in text:
            candidates.extend(_extract_django(file, stack))
    return dedupe_candidates(candidates)
